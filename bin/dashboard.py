"""Offline bilingual-axis decision display; standalone HTML with escaped sample metadata."""
import base64
from html import escape
import json
from pathlib import Path


def lights(native,gap,texture,weak,absorption,peaks,warning=None):
    red=[]
    if not native.get("passed") or abs(native.get("delta_rwp_pp",0))>=.05:
        red.append("原生复算失败或漂移触界。"+str(native.get("reason","")))
    repeat=native.get("repeat",{})
    if repeat.get("svd0") or repeat.get("frozen") or repeat.get("rank")!=repeat.get("k"):
        red.append("原生复算出现奇异或活动参数触界")
    if peaks:
        red.append("明显未索引强峰 2θ = "+", ".join(f"{v:.3f}°" for v in peaks))
    yellow=[]
    if warning or gap<-.1:
        yellow.append("LeBail标尺异常（需复核重叠峰提取）")
    if gap>4:
        yellow.append(f"结构 Rwp 高于终版配对 Le Bail {gap:.3f} 个百分点")
    if texture.startswith(("adopted","SH")):
        yellow.append("采用双组分有效织构或球谐织构："+texture)
    if weak:
        yellow.extend(weak)
    a=("红灯",red) if red else ("黄灯",yellow) if yellow else ("绿灯",["原生复算通过，拟合差值在预设范围内。"])
    ratio=absorption.get("mu_ratio")
    if absorption["status"]=="single":
        b=("单相/不适用","单一化学物相")
    elif ratio is None:
        b=("未评估","吸收数据缺失："+str(absorption.get("reason","")))
    elif ratio>2.5:
        phases=absorption["phases"]
        hi=max(phases,key=lambda k:phases[k]["mu_cm_inv"])
        lo=min(phases,key=lambda k:phases[k]["mu_cm_inv"])
        b=("红灯",f"μmax/μmin = {ratio:.3f}。高 μ 相 {hi} 可能低估，低 μ 相 {lo} 可能高估。未补粒径修正前不可直接作称量配比。")
    elif ratio>=1.8:
        b=("黄灯",f"μmax/μmin = {ratio:.3f}。重元素吸收差异可能导致数个百分点的 wt% 偏差。此效应作用于强度，晶胞参数按 A 灯独立采用。")
    else:
        b=("绿灯",f"μmax/μmin = {ratio:.3f}，吸收对比度低。")
    return a,b


def fmt(v,n=3):
    return "—" if v is None else f"{v:.{n}f}"


def trace_chart(rows):
    data=[r for r in rows if r["Rwp"] is not None]
    if not data:
        return ""
    left,right,top,bottom=60,940,35,245
    low=max(0,min(r["Rwp"] for r in data)-1)
    high=max(r["Rwp"] for r in data)+1
    def xy(row):
        return (left+(right-left)*(row["step_id"]-1)/max(1,len(rows)-1),
                bottom-(bottom-top)*(row["Rwp"]-low)/(high-low))
    parts=['<svg viewBox="0 0 980 290" role="img" aria-label="全流程候选 Rwp 轨迹">']
    for i in range(5):
        yy=top+(bottom-top)*i/4
        parts.append(f'<path d="M{left} {yy}H{right}" stroke="#dfebed"/><text x="12" y="{yy+4}">{high-(high-low)*i/4:.1f}</text>')
    line=" ".join(f"{x:.2f},{y:.2f}" for x,y in map(xy,[r for r in data if r["status"]=="accepted"]))
    parts.append(f'<polyline points="{line}" fill="none" stroke="#146153" stroke-width="2"/>')
    for row in data:
        x,y=xy(row)
        rejected=row["status"] in ("rollback","rejected")
        color="#a24630" if rejected else "#146153" if row["status"]=="accepted" else "#72859b"
        fill="white" if rejected else color
        title=escape(f'#{row["step_id"]} {row["candidate_name"]} Rwp {row["Rwp"]:.3f}%')
        parts.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="4" stroke="{color}" fill="{fill}"><title>{title}</title></circle>')
        if rejected:
            dy=-9 if row["step_id"]%2 else 17
            parts.append(f'<text x="{x:.1f}" y="{y+dy:.1f}" text-anchor="middle">{row["step_id"]}</text>')
    return "".join(parts)+'<text x="15" y="18">Rwp (%)</text><text x="435" y="277">决策步骤编号</text></svg>'


def build(dest,sample,A,B,m,matched,native,physical,texture,rows):
    E=lambda s:escape(str(s))
    color={"绿灯":"#17654c","红灯":"#a33328","黄灯":"#825a00","单相/不适用":"#48596c","未评估":"#48596c"}
    def card(title,lamp,content):
        return f'<article style="border-color:{color[lamp]}"><small>{title}</small><h2 style="color:{color[lamp]}">{lamp}</h2>{content}</article>'
    cards=card("A · 拟合与定胞质量",A[0],"<ul>"+"".join("<li>"+E(t)+"</li>" for t in A[1])+"</ul>")+card("B · 多相定量可信度",B[0],"<p>"+E(B[1])+"</p>")
    labels=[("Rwp",m["rwp"],"%"),("Rp",m["rp"],"%"),("R_exp",m["rexp"],"%"),("GOF (N−k)",m["gof"],""),
            ("终版配对 Le Bail Rwp",matched["rwp"],"%"),("原生复算 ΔRwp",native.get("delta_rwp_pp")," pp")]
    metrics="".join(f"<div><small>{k}</small><b>{fmt(v,5)}{unit}</b></div>" for k,v,unit in labels)
    table=[]
    for name,p in physical.items():
        for i,(symbol,unit) in enumerate(zip(("a","b","c","α","β","γ","V"),("Å","Å","Å","°","°","°","Å³"))):
            err=p["esd"][i]
            val=fmt(p["final"][i],5)+(" ± "+fmt(err,6) if err>1e-10 else "（固定/对称）")
            wt=f'{p["wt_pct"]:.3f} ± {p["wt_esd"]:.3f}% · {B[0]}' if len(physical)>1 else "单相"
            table.append("<tr>"+(f'<th rowspan="7">{E(name)}</th>' if i==0 else "")+f"<td>{symbol} ({unit})</td><td>{p['initial'][i]:.5f}</td><td>{val}</td><td>{p['percent'][i]:+.3f}%</td>"+(f'<td rowspan="7">{wt}</td>' if i==0 else "")+"</tr>")
    reasons=[]
    statuses={"accepted":"采用","rejected":"拒绝","rollback":"回退","baseline":"对照"}
    def value(v):
        if isinstance(v,float):
            return f"{v:.6g}"
        return "—" if v is None else E(v)
    for r in rows:
        cells=[r["step_id"],E(r["candidate_name"]),statuses[r["status"]],fmt(r["Rwp"]),fmt(r["GOF"]),
               E(r["rank_vs_vars"] or "—"),value(r["trigger_param"]),value(r["measured_value"]),value(r["threshold"]),E(r["reason_cn"])]
        if r.get("nonbasal_areas_counts_deg"):
            cells[-1]+="<br>非基面反射计算面积变化（counts·°）<br>"+"；".join(f"{E(k)} {v['delta']:+.2f}" for k,v in r["nonbasal_areas_counts_deg"].items())
        reasons.append("<tr>"+"".join(f"<td>{v}</td>" for v in cells)+"</tr>")
    hint=""
    if A[0]=="黄灯":
        hint="<p><strong>当前为固定原子坐标模式；如基面峰相对强度仍明显失配，可将本结果目录转交高阶精修 / AI Agent 评估原子坐标释放。</strong></p>"
    elif A[0]=="红灯":
        hint="<p><strong>结果不可直接投稿，请转交人工/AI Agent 诊断。</strong></p>"
    raw=base64.b64encode((dest/"final_fit.png").read_bytes()).decode("ascii")
    html=f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>{E(sample)} · XRD 精修体检</title><style>*{{box-sizing:border-box}}body{{margin:0;background:#eff4f3;color:#1d3236;font:15px/1.55 system-ui,sans-serif}}
main{{max-width:1240px;margin:auto;padding:30px 4%;background:white}}h1{{font-size:1.7rem}}h2{{font-size:1.27rem}}.cards,.metrics{{display:grid;gap:10px}}
.cards{{grid-template-columns:repeat(2,1fr)}}article{{border-left:5px solid;padding:12px 18px;background:#f5f8f7}}article h2{{margin:.3em 0}}article p,ul{{margin:.3em 0}}
.metrics{{grid-template-columns:repeat(auto-fit,minmax(142px,1fr));margin:20px 0}}small,b{{display:block}}b{{font:600 1.25rem system-ui}}
table{{border-collapse:collapse;width:100%;font-variant-numeric:tabular-nums}}td,th{{padding:6px 8px;border-bottom:1px solid #dae2e3;text-align:left}}
.scroll{{overflow:auto}}svg,img{{width:100%;height:auto}}svg text{{font:12px sans-serif}}@media(max-width:650px){{.cards{{grid-template-columns:1fr}}}}</style>
<main><h1>{E(sample)} · 精修体检</h1><section class="cards">{cards}</section>{hint}<section class="metrics">{metrics}</section>
<p>N = {m['N']}，独立变量 k = {m['k']}，协方差秩 {m['rank']}。R_exp = Rwp / GOF，GOF 按 N−k 计算。高计数下结合差值曲线解释 GOF。</p>
<h2>核心物理结果</h2><div class="scroll"><table><tr><th>化学物相</th><th>参数</th><th>CIF 初值</th><th>终值 ± esd</th><th>相对变化</th><th>wt% 与 B 灯</th></tr>{''.join(table)}</table></div>
<h2>全谱拟合与差值</h2><img alt="原始、计算、背景与差值" src="data:image/png;base64,{raw}">
<h2>精修决策轨迹</h2><p>实心绿点连线为采用步骤，灰点为对照，带编号的空心点为拒绝或回退。</p>{trace_chart(rows)}
<h2>被拒分支与完整决策明细</h2><div class="scroll"><table><tr>{''.join('<th>'+k+'</th>' for k in ('编号','候选','决策','Rwp %','GOF','秩/k','门禁','实测','阈值','原因'))}</tr>{''.join(reasons)}</table></div></main></html>"""
    (dest/"体检报告.html").write_text(html,encoding="utf8")
