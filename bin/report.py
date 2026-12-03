"""Portable outputs and deterministic operator triage."""
import base64
import csv
from html import escape
import json
from pathlib import Path
import re
import time
import numpy as np
from scipy.signal import find_peaks
from GSASII.GSASIIpwd import getgamFW
from xrd_microabsorption import absorption_notice, write_quantitation


from dashboard import lights, build
from physical import physical_results


def unindexed(x,y,w,yc,b,positions,widths):
    net = y-b
    residual = y-yc
    top = max(float(np.max(net)),1.)
    # Require an observed peak, a co-located positive residual, significant net counts,
    # prominence, and separation from every permitted reflection of both wavelengths.
    peaks = find_peaks(net, prominence=.10*top, width=1.5)[0]
    out = []
    for i in peaks:
        if w[i] <= 0 or residual[i] < max(.10*top, 8/np.sqrt(w[i]), .5*net[i]):
            continue
        if np.all(abs(positions-x[i]) > np.maximum(max(.15,2*np.median(np.diff(x))),1.5*widths)):
            out.append(float(x[i]))
    return out


def failure(dest,reason,seconds):
    from html import escape
    title="拟合与定胞质量 · 红灯"
    b=("未评估","求解中止，未取得吸收资料")
    if (dest/"absorption_preflight.json").is_file():
        absorption=json.loads((dest/"absorption_preflight.json").read_text(encoding="utf8"))
        _,b=lights({"passed":False},0,"none",[],absorption,[])
    message="结果不可直接投稿，请转交人工/AI Agent 诊断"
    (dest/"RISK_AND_CAVEATS.md").write_text(f"# {title}\n\n{message}\n\n{reason}\n\n多相定量可信度 {b[0]} · {b[1]}\n",encoding="utf8")
    (dest/"summary.json").write_text(json.dumps(dict(lamp="红灯",fit_lamp="红灯",quant_lamp=b[0],
        reason=reason,seconds=seconds,native={"passed":False}),ensure_ascii=False,indent=2),encoding="utf8")
    (dest/"体检报告.html").write_text(f'<!doctype html><meta charset="utf-8"><title>精修体检</title><main style="font:18px/1.6 system-ui"><section style="display:flex;gap:3em"><h1>{title}</h1><h2>多相定量可信度 · {b[0]}</h2></section><p>{message}</p><p>{escape(reason)}</p><p>{escape(b[1])}</p></main>',encoding="utf8")


def publish(dest,g,m,path,tier,matched,native,absorption,texture,start,initial):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    h=g.histogram(0)
    x,y,w,yc,b=[np.asarray(h.getdata(s)) for s in ("x","yobs","yweight","ycalc","background")]
    np.savetxt(dest/"origin_profile.csv",np.column_stack((x,y,yc,b,y-yc,w)),fmt="%.12g",delimiter=",",
               header="two_theta_deg,observed,calculated,background,difference,weight",comments="")
    ip=h.InstrumentParameters
    lam=(ip.get("Lam") or ip["Lam1"])[1]
    waves=[("Ka1" if "Lam1" in ip else "mono",lam)]
    if "Lam2" in ip and ip["I(L2)/I(L1)"][1]>0:
        waves.append(("Ka2",ip["Lam2"][1]))
    positions,widths,blocks=[],[],[]
    phase_names=[]
    weights={}
    dual=texture["decision"].startswith("adopted")
    duplicate = g.phase(0).name+"_random" if dual else None
    cv=g.data["Covariance"]["data"]
    with (dest/"origin_hkl.csv").open("w",newline="",encoding="utf-8-sig") as f:
        writer=csv.writer(f)
        writer.writerow(["phase","h","k","l","multiplicity","d_A","line","lambda_A","two_theta_deg","fwhm_deg"])
        for j,p in enumerate(g.phases()):
            name=p.name
            phase_names.append(name)
            wfrac=cv.get("depSigDict",{}).get(f"{p.id}:{h.id}:WgtFrac")
            if wfrac is not None:
                key=g.phase(0).name if name==duplicate else name
                weights[key]=weights.get(key,0)+100*float(wfrac[0])
            for r in h.reflections()[name]["RefList"]:
                width=float(getgamFW(r[7],np.sqrt(r[6]))/100)
                for label,wave in waves:
                    if wave/(2*r[4])>=1:
                        continue
                    angle=r[5]+360*(wave-lam)/(np.pi*lam)*np.tan(np.deg2rad(r[5]/2))
                    positions.append(angle)
                    widths.append(width)
                    writer.writerow([name,*map(int,r[:4]),r[4],label,wave,angle,width])
            if name != duplicate:
                file=dest/"work"/f"phase_{j+1}.cif"
                p.export_CIF(str(file))
                block=file.read_text()
                blocks.append(re.sub(r"(?m)^data_\S+",f"data_phase_{j+1}",block,count=1))
    (dest/"final.cif").write_text("\n".join(blocks),encoding="utf8")
    if not weights and len(blocks)==1:
        weights={phase_names[0]:100.}
    peaks=unindexed(x,y,w,yc,b,np.asarray(positions),np.asarray(widths))
    fig,(ax,da)=plt.subplots(2,1,figsize=(10.5,5.6),sharex=True,gridspec_kw={"height_ratios":[3,1]})
    ax.plot(x,y,".",ms=1.9,color="#364354",label="Observed")
    ax.plot(x,yc,lw=.8,color="#cf5136",label="Calculated")
    ax.plot(x,b,lw=.8,color="#648857",label="Background")
    ax.set_ylabel("Counts")
    ax.legend(frameon=False)
    da.plot(x,y-yc,lw=.65,color="#236c83")
    for angle in peaks:
        da.axvline(angle,color="#b73936",lw=.65,ls=":")
    da.axhline(0,color=".55",lw=.5)
    da.set(xlabel="2θ (degrees)",ylabel="Obs − calc",xlim=(x[0],x[-1]))
    fig.tight_layout()
    fig.savefig(dest/"final_fit.png",dpi=320)
    plt.close(fig)
    weak=[f"{v} / {u} ({c:+.3f})" for v,u,c in m["correlations"] if abs(c)>=.95]
    for var,val,err in zip(m["variables"],cv["variables"],cv["sig"]):
        if any(t in var for t in (":Scale",":MD","AUiso","Size;","Mustrain;","::constr")) and err>abs(val)*.5:
            weak.append(f"{var} 相对标准不确定度超过 50%")
    gap=m["rwp"]-matched["rwp"]
    from paired_lebail import kernel
    A,u,_,weights_chan,_,_=kernel(g)
    intensities=(A.T@(np.gradient(x)*(weights_chan>0)))*u
    off=0
    for p in g.phases():
        rr=h.reflections()[p.name]["RefList"]
        areas=intensities[off:off+len(rr)]
        off+=len(rr)
        if p.name==duplicate or not len(areas) or areas.max()<=0:
            continue
        hkls=rr[areas>=.10*areas.max(),:3].astype(int)
        families={tuple(v//max(1,np.gcd.reduce(abs(v)))) for v in hkls}
        if len(families)==1:
            weak.append(f"{p.name} 计算积分强度 ≥ 最强线 10% 的反射仅采样一个方向族")
    (lamp,reasons),B=lights(native,gap,texture["decision"],weak,absorption,peaks,matched.get("warning"))
    physical=physical_results(g,initial,dual)
    result=dict(lamp=lamp,fit_lamp=lamp,quant_lamp=B[0],quant_reason=B[1],physical=physical,
                sh_triggered=(dest/"sh_comparison.json").exists(),reasons=reasons,sample=path.name,final=m,tier0=tier,matched_lebail=matched,
                delta_lebail_pp=gap,native=native,texture=texture["decision"],unindexed_deg=peaks,
                weights_pct=weights,absorption=absorption,weak=weak,seconds=time.monotonic()-start)
    note=absorption_notice(absorption).replace("**","")
    texture_note=texture["decision"]
    if dual:
        t=next(row for row in texture["trials"] if row["name"]==Path(texture["selected"]).stem)
        texture_note+=f"；[001] MD r={t['r']:.6g}，随机组分有效权重 f={t['f']:.6g}。该权重仅描述织构。"
        if texture["decision"]=="adopted_fixed_r":
            trigger = ("联合解的权重不确定度覆盖物理端点"
                       if texture.get("grid_trigger")=="weight_uncertainty" else "联合分支缺秩或触界")
            texture_note+=f"{trigger}，采用固定 r 的降维模型。"
    drift=native.get("delta_rwp_pp")
    drift_text="未测得" if drift is None else f"{drift:+.6f}"
    info=(f"Rwp {m['rwp']:.3f}%　Rp {m['rp']:.3f}%　Rexp {m['rexp']:.3f}%　GOF {m['gof']:.3f}　"
          f"N={m['N']}，秩/变量数 {m['rank']}/{m['k']}。")
    comparison=(f"Tier 0 Rwp {tier['rwp']:.3f}%，配对 Le Bail {matched['rwp']:.3f}%，"
                f"终版与配对地板之差 {gap:+.3f} 个百分点。原生复算漂移 {drift_text} 个百分点。")
    if matched["warning"]:
        comparison+=matched["warning"]
    risk=(f"# {path.name} · A {lamp} / B {B[0]}\n\n"+ "\n".join(reasons)+f"\n\n{B[1]}\n\n{info}\n\n{comparison}\n\n"
          f"织构选择：{texture_note}\n\n相关参数对（相关系数）：{m['correlations']}\n\n"
          "组成沿用输入 CIF 的占位和坐标。常规 Bragg–Brentano 几何固定 Zero=0°、粗糙度 A=1/B=0。"
          "逐分支比较共享或固定热参数与受限峰宽；退化项回滚，具体见 reports/iteration_log.csv。\n\n"
          f"独立活动变量：{', '.join(m['variables'])}。\n\n"
          "未索引强峰筛查使用扣背景峰显著度 ≥10% 最强峰、正残差 ≥8σ 且距所有双线反射超过角度与峰宽容差；"
          "重叠杂峰仍需人工核对。\n\n"
          "Whole-pattern Rietveld fits used the original observations and a matched Le Bail reference. "
          "The native project was tested by repeating refinement on a byte-identical copy with active variables.\n")
    (dest/"RISK_AND_CAVEATS.md").write_text(risk,encoding="utf8")
    write_quantitation(dest,absorption,weights)
    rows=json.loads((dest/"decision_log.json").read_text(encoding="utf8"))
    build(dest,path.name,(lamp,reasons),B,m,matched,native,physical,texture,rows)
    (dest/"summary.json").write_text(json.dumps(result,ensure_ascii=False,indent=2,allow_nan=False),encoding="utf8")
    return result
