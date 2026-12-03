"""Conditional cylindrical HAP spherical harmonics, tested against the certified MD solution."""
import ast
import json
import numpy as np
from GSASII import GSASIIlattice as lat, GSASIIscriptable as G
from decisions import endpoint
from paired_lebail import kernel
from xrd_texture_recovery import hap


def should_try(mode,gap,warning,has_md=True):
    return mode=="layered" and has_md and not warning and gap>4.


def continuous_min(laue,coeff,order):
    """Bound the continuous minimum over all crystallite directions at the specimen pole.

    At fixed azimuth or colatitude an order-L real spherical harmonic is a trigonometric
    polynomial of degree <= L. Bernstein's second-derivative inequality bounds the error
    of bilinear interpolation by L² ||P||∞ (hθ²+hφ²)/8, also bounding ||P||∞ by grid values.
    """
    lat.ptx.pyqlmninit()
    for step in (2.,1.,.5,.25):
        theta,beta=np.meshgrid(np.arange(0.,180.+step/2,step),np.arange(0.,360.,step),indexing="ij")
        theta,beta=theta.ravel(),beta.ravel()
        density=np.ones_like(theta)
        for name,c in coeff.items():
            L,N=ast.literal_eval(name[1:])
            k=lat.GetKcl(L,N,laue,theta,beta)
            sample=lat.GetKsl(L,0,"0",0.,0.)[0][0]
            density+=c*lat.Lnorm(L)*k*sample
        n=int(np.argmin(density))
        eps=order**2*np.deg2rad(step)**2/4
        error=float(eps*np.max(abs(density))/(1-eps))+1e-10
        low=float(density[n])-error
        if density[n]<=0 or low>0 or step==.25:
            return dict(sample_min=float(density[n]),lower_bound=low,angle_deg=[float(theta[n]),float(beta[n])],
                        interpolation_bound=error,spacing_deg=step)


def offaxis(g,chosen=None):
    # Areas of the native calculated primary-phase reflection profiles, including the doublet.
    h=g.histogram(0)
    p=g.phase(0)
    A,u,_,w,_,_=kernel(g)
    widths=np.gradient(np.asarray(h.getdata("x")))
    integrals=np.asarray(A.T@(widths*(w>0)))*u
    values={}
    offset=0
    for ph in g.phases():
        rr=h.reflections()[ph.name]["RefList"]
        if ph.name in (p.name,p.name+"_random"):
            for r,area in zip(rr,integrals[offset:offset+len(rr)]):
                if (r[0] or r[1]) and r[5]>=h.data["Limits"][1][0] and r[5]<=h.data["Limits"][1][1]:
                    key=" ".join(str(int(v)) for v in r[:3])
                    values[key]=values.get(key,0.)+float(area)
        offset+=len(rr)
    keys=chosen if chosen is not None else sorted(values,key=values.get,reverse=True)[:5]
    return {key:values.get(key,0.) for key in keys}


def compare(run,checkpoint,md,metrics,certify):
    from fit import digest
    base_area=offaxis(G.G2Project(str(md)))
    qualified=[]
    candidates=[]
    for order in (2,4):
        name=f"SH{order}"
        def edit(g):
            p=g.phase(0)
            keys=lat.GenSHCoeff(p.data["General"]["SGData"]["SGLaue"],"0",order,False)
            if not keys:
                raise ValueError("该晶体对称性下无此阶非平凡 SH 系数")
            hap(p,g.histogram(0))["Pref.Ori."][:6]=["SH",1.,True,[0,0,1],order,dict.fromkeys(keys,0.)]
        result=run.trial(checkpoint,name,"G8","圆柱对称 HAP 球谐",edit)
        path=run.work/(name+".gpx")
        row=next(r for r in reversed(run.trace.rows) if r["candidate_name"]==name)
        item=dict(candidate=name,start_sha256=digest(checkpoint),reference_rwp=metrics["rwp"],areas=None,
                  continuous_density=None,repeat=None)
        candidates.append(item)
        # Never derive a profile or pole density from an unsolved cloned checkpoint.
        if row["Rwp"] is not None and row.get("metric_source","native project")=="native project":
            probe=G.G2Project(str(path))
            po=hap(probe.phase(0),probe.histogram(0))["Pref.Ori."]
            if po[0]=="SH" and po[5]:
                area=offaxis(probe,base_area)
                item["areas"]={k:dict(md=base_area[k],candidate=area[k],delta=area[k]-base_area[k]) for k in area}
                item["continuous_density"]=continuous_min(probe.phase(0).data["General"]["SGData"]["SGLaue"],po[5],order)
                item["coefficients"]=dict(po[5])
        if result:
            met,native=certify(run,path,name)
            item["repeat"]=native
            floor=item["continuous_density"]
            gain=metrics["rwp"]-met["rwp"]
            status="rejected"
            if floor is None or floor["lower_bound"]<=0:
                reason="连续角域极密度未通过正值门禁"
                gate=("P_min 连续下界",floor[ "lower_bound"] if floor else None,">0")
            elif not native["passed"]:
                reason="原生复算未通过"
                gate=("原生复算 |ΔRwp| (pp)",native.get("delta_rwp_pp",native.get("reason")),"<0.05，满秩且无触界")
            elif gain<.5:
                reason="相对最佳 MD 的全谱改善不足"
                gate=("相对 MD 改善 (pp)",gain,">=0.50")
            else:
                second=G.G2Project(str(run.work/("native_repeat_"+name+".gpx")))
                ph=second.phase(0)
                repeat_min=continuous_min(ph.data["General"]["SGData"]["SGLaue"],hap(ph,second.histogram(0))["Pref.Ori."][5],order)
                item["repeat_density"]=repeat_min
                if repeat_min["lower_bound"]<=0:
                    reason="复算后极密度正值门禁失败"
                    gate=("复算 P_min 连续下界",repeat_min["lower_bound"],">0")
                else:
                    qualified.append((path,met,native))
                    status,reason="baseline","通过全部准入门禁，比较合格候选"
                    gate=("相对 MD 改善 (pp)",gain,">=0.50")
            run.trace.change(name,status,reason,*gate)
        row["nonbasal_areas_counts_deg"]=item["areas"]
        row["continuous_density"]=item["continuous_density"]
        if item["continuous_density"]:
            pole=item["continuous_density"]
            row["reason_cn"]+=f"；极密度采样最小值 {pole['sample_min']:.5f}，连续下界 {pole['lower_bound']:.5f}（要求 >0）"
        if row["Rwp"] is not None:
            row["reason_cn"]+=f"；相对最佳 MD 改善 {metrics['rwp']-row['Rwp']:+.3f} pp（要求 ≥0.50）"
        if not result:
            row["reason_cn"]+="；前置门禁未通过，未进入晋级复算"
        run.trace.flush()
    best=min(qualified,key=lambda q:q[1]["rwp"]) if qualified else None
    for path,met,_ in qualified:
        win=path==best[0]
        run.trace.change(path.stem,"accepted" if win else "rejected","晋级终版" if win else "另一合格球谐模型残差更低",
                         "Rwp (%)",met["rwp"],best[1]["rwp"])
    (run.dest/"sh_comparison.json").write_text(json.dumps(candidates,ensure_ascii=False,indent=2),encoding="utf8")
    return best
