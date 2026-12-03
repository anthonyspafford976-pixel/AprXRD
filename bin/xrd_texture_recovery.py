"""Native oriented/random texture trial for a matched single-phase MD checkpoint."""
from contextlib import redirect_stderr, redirect_stdout
from copy import deepcopy
import json
import math
from pathlib import Path
import random
import shutil
import sys

import numpy as np

from xrd_microabsorption import update_section
try:
    from decisions import Decisions, endpoint, failure_gate
except ModuleNotFoundError:
    from xrd_practical.decisions import Decisions, endpoint, failure_gate


def fixed_r_grid(r0):
    if not math.isfinite(r0) or r0 <= 0:
        raise ValueError("MD r must be positive")
    grid = {round(min(.95, max(.10, r0*m)), 6) for m in (.45, .65, .85, 1., 1.15)}
    if min(grid) <= .20:
        nearest = min(grid, key=lambda v: (abs(v-.15), v))
        if len(grid) == 5:
            grid.remove(nearest)
        grid.add(.15)
    return sorted(grid)


class TrialFailure(ValueError):
    def __init__(self, kind, detail):
        super().__init__(detail)
        self.kind = kind


def hap(phase, hist):
    return phase.data["Histograms"][hist.name]


def setup_pair(g, r, free, r0):
    h, a = g.histogram(0), g.phase(0)
    cv = g.data["Covariance"]["data"]
    original_vars = list(cv["varyList"])
    # Dependents of existing atom constraints must also move with the random copy.
    atom_deps = [v for v in cv.get("depSigDict", {})
                 if v.partition("::")[2].split(":")[0] in
                 ("dAx","dAy","dAz","AUiso","AU11","AU22","AU33","AU12","AU13","AU23","Afrac")]
    b = g.add_phase(phasename=a.name+"_random", spacegroup=a.data["General"]["SGData"]["SpGrp"],
                    histograms=[h])
    name, pid, rid = b.name, b.id, b.data["ranId"]
    b.data.update(deepcopy(a.data))
    b.data.update(pId=pid, ranId=rid)
    b.data["General"]["Name"] = name
    for atom in b.data["Atoms"]:
        atom[-1] = random.randrange(sys.maxsize)
    ha, hb = hap(a, h), hap(b, h)
    sample_scale = h.data["Sample Parameters"]["Scale"]
    primary_scale = ha["Scale"][0]
    base_scale = primary_scale * sample_scale[0]
    for other in g.phases():
        if other.name not in (a.name, b.name):
            hap(other, h)["Scale"][0] /= primary_scale
    # Match the oriented basal amplitude at the new r before the native joint fit.
    oriented = min(.85, max(.02, (r/r0)**3))
    ha["Scale"] = [oriented, True]
    hb["Scale"] = [1.-oriented, True]
    sample_scale[:] = [base_scale, True]
    ha["Pref.Ori."][:3] = ["MD", r, free]
    hb["Pref.Ori."][:3] = ["MD", 1., False]
    g.index_ids()
    for var in sorted(set(original_vars + atom_deps)):
        prefix, sep, rest = var.partition(":")
        if prefix != str(a.id) or rest in (f"{h.id}:MD", f"{h.id}:Scale"):
            continue
        g.add_EquivConstr([var, f"{b.id}:{rest}"], reloadIdx=False, override=True)
    g.add_EqnConstr(1., [f"{p.id}:{h.id}:Scale" for p in (a,b)],reloadIdx=False,override=True)
    md_var=f"{a.id}:{h.id}:MD"
    if free and g.get_Controls("parmMin",md_var) is None:
        g.set_Controls("parmMin",1e-8,md_var)
    g.save()


def native_metrics(g):
    c = g.data["Covariance"]["data"]
    v, s, rv = c["varyList"], np.asarray(c["sig"]), c["Rvals"]
    k = len(v)
    if rv.get("SVD0") or not k or len(s)!=k or np.any(s<=0) or not np.isfinite(s).all():
        raise TrialFailure("rank", f"k={k}, SVD0={rv.get('SVD0')}, invalid s.u.={sum(~(s>0))}")
    corr = np.asarray(c["covMatrix"])/np.outer(s,s)
    if not np.isfinite(c["variables"]).all() or not np.isfinite(corr).all():
        raise TrialFailure("rank","non-finite variables or covariance")
    rank = int(np.linalg.matrix_rank(corr)) if np.isfinite(corr).all() else 0
    if rank != k:
        raise TrialFailure("rank", f"rank={rank}/{k}")
    frozen = [str(x) for x in g.get_Frozen()]
    for var,value in zip(v,c["variables"]):
        lo, hi = (g.get_Controls(t,var) for t in ("parmMin","parmMax"))
        if (lo is not None and value<=lo+1e-8) or (hi is not None and value>=hi-1e-8):
            frozen.append(var)
    if frozen:
        texture = any(x.endswith((":MD",":Scale")) or "::constr" in x for x in frozen)
        names=list(dict.fromkeys(frozen))
        exc=TrialFailure("texture-bound" if texture else "other-bound","活动参数触界："+", ".join(names))
        exc.parameter=names
        values={key:entry[0] for key,entry in c.get("depSigDict",{}).items()}
        values.update(zip(v,c["variables"]))
        exc.value={name:float(values[name]) if name in values else c.get("parmDict",{}).get(name) for name in names}
        exc.threshold={name:[g.get_Controls(t,name) for t in ("parmMin","parmMax")] for name in names}
        for name in names:
            phase_id,hist_id,term,*extra=name.split(":")
            saved=None
            if phase_id.isdigit() and hist_id.isdigit():
                hp=hap(g.phase(int(phase_id)),g.histogram(int(hist_id)))
                if term.startswith(("Mustrain;","Size;")):
                    key,axis=term.split(";")
                    if axis in ("i","a"):
                        saved=hp[key][1][int(axis=="a")]
                elif term=="Scale":
                    saved=hp["Scale"][0]
                elif term=="MD":
                    saved=hp["Pref.Ori."][1]
            elif phase_id.isdigit() and term=="AUiso" and extra:
                saved=g.phase(int(phase_id)).data["Atoms"][int(extra[0])][10]
            if saved is not None:
                exc.value[name]={"求解值":exc.value[name],"写入工程":float(saved)}
        raise exc
    if not rv.get("converged"):
        raise TrialFailure("convergence","native converged=False")
    h=g.histogram(0)
    x,y,w,yc=(np.asarray(h.getdata(n)) for n in ("x","yobs","yweight","ycalc"))
    lo,hi=h.data["Limits"][1]
    use=(x>=lo)&(x<=hi)&(w>0)
    for low,high in h.data["Limits"][2:]:
        use &= (x<low)|(x>high)
    ss=np.sum(w[use]*(y[use]-yc[use])**2)
    rwp=100*np.sqrt(ss/np.sum(w[use]*y[use]**2))
    rp=100*np.sum(abs(y[use]-yc[use]))/np.sum(abs(y[use]))
    gof=np.sqrt(ss/(use.sum()-k))
    if not np.allclose([rwp,rp,gof],[h.residuals['wR'],h.residuals['R'],rv['GOF']],rtol=2e-5):
        raise TrialFailure("metrics","native/full-pattern metrics differ")
    return dict(rwp=float(rwp),rp=float(rp),gof=float(gof),k=k,rank=rank,
                rexp=float(rwp/gof),variables=[str(i) for i in v])


def check_pair(g, fixed, k_expected):
    h=g.histogram(0)
    a=g.phase(0)
    b=g.phase(a.name+"_random")
    ha,hb=hap(a,h),hap(b,h)
    r,active=ha["Pref.Ori."][1:3]
    f=hb["Scale"][0]
    if not (1e-8<f<1-1e-8 and r>0):
        raise TrialFailure("texture-bound",f"r={r}, f={f}")
    if fixed is not None and (active or abs(r-fixed)>1e-9):
        raise TrialFailure("flags","MD r was not fixed")
    if (not ha["Scale"][1] or not hb["Scale"][1] or not h.data["Sample Parameters"]["Scale"][1]
        or hb["Pref.Ori."][1:3]!=[1.,False] or abs(ha["Scale"][0]+f-1)>1e-7):
        raise TrialFailure("flags","invalid complementary fractions, random MD or histogram scale")
    metrics=native_metrics(g)
    if metrics["k"]!=k_expected or active!=(f"{a.id}:{h.id}:MD" in metrics["variables"]):
        raise TrialFailure("rank",f"active independent variables {metrics['k']}, expected {k_expected}")
    # Confirm all fixed and varied phase coordinates and profile terms after native I/O.
    np.testing.assert_allclose(a.data["General"]["Cell"][1:7],b.data["General"]["Cell"][1:7],atol=1e-7)
    for x,y in zip(a.data["Atoms"],b.data["Atoms"],strict=True):
        np.testing.assert_allclose(x[3:7]+x[10:17],y[3:7]+y[10:17],atol=1e-7)
    for key in ("Size","Mustrain","HStrain"):
        for x,y in zip(ha[key],hb[key],strict=True):
            if isinstance(x,str):
                if x!=y:raise TrialFailure("ties",key)
            else:np.testing.assert_allclose(x,y,atol=1e-7)
    f_info=g.data["Covariance"]["data"].get("depSigDict",{}).get(f"{b.id}:{h.id}:Scale")
    f_sigma=float(f_info[1]) if f_info and f_info[1] is not None else None
    return dict(metrics,r=float(r),f=float(f),r_active=bool(active),f_sigma=f_sigma)


def admission(baseline_rwp, candidate):
    return candidate.get("ok",False) and .02<=candidate["f"]<=.98 and baseline_rwp-candidate["rwp"]>=.3-1e-12


def recover_texture(project, single, directory, audit=None, validate=None, relative_receipt=False):
    """Use a new directory. Return selected (original or new) GPX and machine receipt."""
    single, directory=Path(single),Path(directory)
    directory.mkdir(parents=True,exist_ok=False)
    control=directory/"single_control.gpx"
    shutil.copyfile(single,control)
    # Native ID indexing may save even during a parameter query.
    g=project(str(control));h=g.histogram(0)
    if len(g.histograms())!=1 or hap(g.phase(0),h)["Pref.Ori."][0]!="MD":
        raise ValueError("Expected a single-histogram primary-phase MD endpoint")
    p=g.phase(0); base=native_metrics(g);r0=float(hap(p,h)["Pref.Ori."][1])
    free_before=int(f"{p.id}:{h.id}:MD" in base["variables"])
    receipt=dict(single=single.name,baseline=base,r0=r0,trials=[],used_grid=False)

    def run(name, source, r, free, repeat=False):
        path=directory/(name+".gpx"); log=path.with_suffix(".log")
        shutil.copyfile(source,path)
        row=dict(name=name,r_start=r,fixed=not free);receipt["trials"].append(row)
        try:
            with log.open("w",encoding="utf8") as stream,redirect_stdout(stream),redirect_stderr(stream):
                probe=project(str(path))
                if not repeat:setup_pair(probe,r,free,r0)
                probe.do_refinements()
                probe=project(str(path))
                met=check_pair(probe,None if free else r,base["k"]-free_before+int(free)+1)
                if validate:validate(probe)
            row.update(ok=True,**met)
        except Exception as exc:
            detail=str(exc)
            row.update(endpoint(project,path))
            kind=getattr(exc,"kind","failure")
            if kind=="failure" and any(t in (detail+" "+log.read_text(encoding="utf8")[-3500:]).lower()
                                       for t in ("singular","svd problem","rank deficient")):
                kind="rank"
            row.update(ok=False,kind=kind,detail=detail)
            row["gate"]=failure_gate(exc if hasattr(exc,"kind") else TrialFailure(kind,detail),row)
        return path,row

    def certify(path,row):
        if not admission(base["rwp"],row):
            return False
        _,re=run(row["name"]+"_reopen",path,row["r"],row["r_active"],True)
        if not re["ok"]:return False
        drift=abs(re["rwp"]-row["rwp"])
        row["repeat_delta_pp"]=drift
        return drift<.05 and admission(base["rwp"],re)

    chosen=single
    path,row=run("joint",single,r0,True)
    joint_ok=certify(path,row)
    if joint_ok:
        chosen=path
    # A numerically full-rank joint solution can still have an unresolved fraction.
    # Compare an identifiable lower-dimensional model without rejecting the valid joint fit.
    f_sigma=row.get("f_sigma")
    unresolved=(joint_ok and f_sigma is not None and
                1.96*f_sigma >= min(row["f"],1-row["f"]))
    if (unresolved or row.get("kind") in ("rank","texture-bound") or
          receipt["trials"][-1].get("kind") in ("rank","texture-bound")):
        receipt["used_grid"]=True
        receipt["grid_trigger"]="weight_uncertainty" if unresolved else "rank_or_bound"
        joint_rwp=row.get("rwp")
        candidates=[]
        for i,r in enumerate(fixed_r_grid(r0)):
            path,row=run(f"fixed_{i+1}",single,r,False)
            if row["ok"]:candidates.append((row["rwp"],path,row))
        if candidates:
            _,path,row=min(candidates,key=lambda item:item[0])
            if (not joint_ok or row["rwp"]<=joint_rwp+.05) and certify(path,row):
                chosen=path
                update_section(directory/"RISK_AND_CAVEATS.md","fixed-md",
                    f"MD r 已按网格最优值 {row['r']:.6g} 固定以消除 Scale–r–f_random 共线，"
                    "双组分权重为有效织构模型参数。")
    receipt["selected"]=chosen.name if relative_receipt else str(chosen)
    if chosen==single:
        valid=[v for v in receipt["trials"] if v["ok"] and not v["name"].endswith("_reopen")]
        best=min(valid,key=lambda v:v["rwp"]) if valid else None
        receipt["decision"]="retained_single"
        if best:
            receipt["best_trial"]=best["name"]
            receipt["improvement_pp"]=base["rwp"]-best["rwp"]
    else:
        receipt["decision"]="adopted_fixed_r" if chosen.stem.startswith("fixed_") else "adopted_joint"
    for row in receipt["trials"]:
        if not row["ok"]:
            status="rollback"
            gate=row.get("gate",("求解器",row.get("detail"),"正常收敛"))
            reason="候选求解或物理门禁未通过，已回退"
        elif row["name"].endswith("_reopen"):
            original=next(t for t in receipt["trials"] if t["name"]==row["name"].removesuffix("_reopen"))
            delta=abs(row["rwp"]-original["rwp"])
            status="baseline" if delta<.05 else "rollback"
            gate=("原生复算 |ΔRwp| (pp)",delta,"<0.05")
            reason="双组分原生复算对照" if delta<.05 else "原生复算漂移超限，回退"
        elif row["name"]==chosen.stem:
            status="accepted"
            gate=("相对单 MD 改善 (pp)",base["rwp"]-row["rwp"],">=0.30")
            reason="通过改善、权重与原生复算门禁"
        else:
            status="rejected"
            gate=("相对单 MD 改善 (pp)",base["rwp"]-row["rwp"],">=0.30")
            reason="改善未达晋级门槛"
            if not .02<=row["f"]<=.98:
                gate=("随机权重 f",row["f"],[.02,.98])
                reason="有效权重不在预设区间"
            elif row["name"]=="joint" and unresolved and chosen!=single:
                gate=("1.96σ(f)",1.96*f_sigma,min(row["f"],1-row["f"]))
                reason="权重置信区间覆盖物理端点，选用固定 r 降维解"
            elif admission(base["rwp"],row):
                gate=("候选 Rwp (%)",row["rwp"],next((t["rwp"] for t in receipt["trials"] if t["name"]==chosen.stem),base["rwp"]))
                reason="固定 r 网格或原生复算对照后保留其他检查点"
        row.update(status=status,reason_cn=reason,trigger_param=gate[0],measured_value=gate[1],threshold=gate[2])
        if audit:audit(row["name"],row,directory/(row["name"]+".gpx"))
    (directory/"texture_receipt.json").write_text(json.dumps(receipt,ensure_ascii=not relative_receipt,indent=2,
                                                             allow_nan=False),encoding="utf8")
    return chosen,receipt


def main(argv=None):
    import argparse
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--single",required=True,type=Path,help="Full-pattern single-component MD endpoint")
    parser.add_argument("--output",required=True,type=Path,help="Fresh comparison directory")
    parser.add_argument("--config",type=Path,default=Path(__file__).resolve().parents[1]/"config/paths.yml")
    args=parser.parse_args(argv)
    if args.config.is_file():
        import refine_xrd as rules
        cfg=rules.load_config(args.config)
        api=rules.load_gsasii_module(cfg,rules.project_root(cfg,args.config.resolve()))
    else:
        from start import environment
        environment()
        from GSASII import GSASIIscriptable as api
        cfg=None
    log=args.output/"reports"/"iteration_log.csv"
    def audit(name,row,path):
        if not hasattr(audit,'trace'):
            audit.trace=Decisions(args.output)
        audit.trace.add('双组分织构',name,row['status'],row,row['reason_cn'],row['trigger_param'],row['measured_value'],row['threshold'])
        if cfg is None:
            import csv
            log.parent.mkdir(exist_ok=True)
            fresh=not log.exists()
            with log.open("a",encoding="utf8",newline="") as stream:
                w=csv.writer(stream)
                if fresh:w.writerow(["stage","rule_id","rule_kind","rolled_back","rule_text","diagnosis","parameter_classes","rwp","rp","rexp","gof","decision"])
                w.writerow([name,"G8","governance",row["status"] in ("rollback","rejected"),"HAP 织构对照",
                            row["reason_cn"],"MD, weights",*(row.get(k) for k in ("rwp","rp","rexp","gof")),row["status"]])
            return
        if not log.exists():rules.init_iteration_log(log)
        reason=row.get("detail","native full-rank solution")
        rules.append_iteration_log(log,cfg,0,name,"texture comparison","G8",reason,
                                   ["histogram scale","HAP MD","effective weight"],path,
                                   row,
                                   decision="retain" if row["ok"] else "rollback",rolled_back=not row["ok"])
    chosen,_=recover_texture(api.G2Project,args.single.resolve(),args.output.resolve(),audit)
    print(chosen)
    return 0


if __name__=="__main__":
    raise SystemExit(main())
