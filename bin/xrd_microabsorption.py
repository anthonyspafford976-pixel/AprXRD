"""Advisory X-ray Brindley contrast check using GSAS-II photoabsorption tables."""
import math
from collections import defaultdict


def high_contrast(minimum, maximum):
    """Legacy screening predicate retained for compatibility with the v1.0 audit."""
    ratio = maximum / minimum
    return ratio > 2.5 or (maximum > 400 and ratio > 1.8)


def absorption_preflight(histogram, phases):
    phases = [p for p in phases if p.data["Histograms"].get(histogram.name, {}).get("Use", True)
              and histogram.name in p.data["Histograms"]]
    result = {"status": "single" if len(phases) < 2 else "unavailable", "phases": {}}
    if len(phases) < 2:
        return result
    try:
        from GSASII import GSASIIElem as elem, GSASIIlattice as lat
        ip = histogram.InstrumentParameters
        if "X" not in ip["Type"][0]:
            raise ValueError("需要有明确波长的 X 射线直方图")
        if "Lam" in ip:
            lines = [(float(ip["Lam"][1]), 1.)]
        else:
            ratio = float(ip["I(L2)/I(L1)"][1])
            if not math.isfinite(ratio) or ratio < 0:
                raise ValueError("无效的双线强度比")
            lines = [(float(ip["Lam1"][1]), 1.), (float(ip["Lam2"][1]), ratio)]
        result["wavelengths_A_and_weights"] = lines
        cache = {}
        for p in phases:
            gen = p.data["General"]
            volume = lat.calc_V(lat.cell2A(gen["Cell"][1:7]))
            cx, ct, cs, _ = gen["AtomPtrs"]
            counts = defaultdict(float)
            for atom in p.data["Atoms"]:
                counts[elem.getElSym(atom[ct])] += float(atom[cx+3]) * float(atom[cs+1])
            if not counts or any(n < 0 for n in counts.values()):
                raise ValueError("晶胞原子数无效: " + p.name)
            mus = []
            for wave, weight in lines:
                atoms = {}
                for symbol, count in counts.items():
                    key = (symbol, wave)
                    if key not in cache:
                        orbitals = elem.GetXsectionCoeff(symbol)
                        if not orbitals and symbol not in ("H", "D"):
                            raise ValueError("无原子吸收数据: " + symbol)
                        cache[key] = elem.FPcalc(orbitals, 12.397639/wave)[2]
                    atoms[symbol] = {"FormulaNo": count, "mu": cache[key]}
                mus.append(float(lat.CellAbsorption(atoms, volume)))
            mu = sum(m*w for m, (_, w) in zip(mus, lines)) / sum(w for _, w in lines)
            if not math.isfinite(mu) or mu <= 0:
                raise ValueError("非正或非有限吸收系数: " + p.name)
            result["phases"][p.name] = dict(mu_cm_inv=mu, by_line_cm_inv=mus,
                                            volume_A3=float(volume), atoms_per_cell=dict(counts))
        values = [v["mu_cm_inv"] for v in result["phases"].values()]
        lo, hi = min(values), max(values)
        ratio = hi / lo
        result.update(status="high" if ratio > 2.5 else "moderate" if ratio >= 1.8 else "normal",
                      mu_ratio=ratio)
    except Exception as exc:
        # Missing metadata must not cancel a multiphase refinement.
        result.update(status="unavailable", reason=str(exc))
    return result


def absorption_notice(result):
    if result["status"] == "unavailable":
        return "微吸收对比度未能评估。" + result["reason"]
    if result["status"] == "moderate":
        return (f"μmax/μmin = {result['mu_ratio']:.3f}，中度微吸收风险。重元素吸收差异可能导致数个百分点的 wt% 偏差。"
                "该预警针对积分强度与质量分数，晶胞参数可按拟合与定胞质量灯独立采用。")
    if result["status"] != "high":
        return ""
    phases = result["phases"]
    lo = min(phases, key=lambda n: phases[n]["mu_cm_inv"])
    hi = max(phases, key=lambda n: phases[n]["mu_cm_inv"])
    values = "，".join(f"{n} {p['mu_cm_inv']:.2f}" for n, p in phases.items())
    return (f"**【Brindley 微吸收高风险提示】** 各相 μ（cm⁻¹）为 {values}，"
            f"μ_max/μ_min = {result['mu_ratio']:.3f}。颗粒尺度相近且微吸收显著时，"
            f"高吸收相 {hi} 的含量预计被系统性低估，低吸收相 {lo} 的含量预计被系统性高估。"
            "补充独立粒径并实施 Brindley 修正前，当前精修 wt% 仅供参考，不能直接等同于真实称量配比。")


def update_section(path, tag, body, at_top=False):
    start, end = f"<!-- {tag}:begin -->", f"<!-- {tag}:end -->"
    old = path.read_text(encoding="utf8") if path.exists() else ""
    if start in old and end in old:
        left, rest = old.split(start, 1)
        old = left.rstrip() + "\n\n" + rest.split(end, 1)[1].lstrip()
    block = f"{start}\n{body.strip()}\n{end}\n" if body else ""
    text = (block.rstrip()+"\n\n"+old.lstrip() if at_top else old.rstrip()+"\n\n"+block)
    path.write_text(text.strip()+"\n", encoding="utf8")


def write_quantitation(directory, result, weights):
    """Insert the notice immediately below the generated mass table and first in risk notes."""
    if result["status"] == "single":
        return
    notice = absorption_notice(result)
    table = ["## 精修相含量", "", "| 物相 | wt% |", "|---|---:|"]
    table.extend(f"| {phase} | {weight:.3f} |" for phase, weight in weights.items())
    if notice:
        table.extend(["", notice])
    update_section(directory/"FINAL_REPORT.md", "phase-quantitation", "\n".join(table))
    risk=directory/"RISK_AND_CAVEATS.md"
    if notice or risk.exists():
        update_section(risk, "brindley", notice, at_top=True)
