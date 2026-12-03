"""Reflection-window intensities and powder-reference texture indices."""
import math
from collections.abc import Mapping

import numpy as np
from scipy.integrate import trapezoid

from .peaks import edge_line, finite_float, interval, spectrum


def _indices(item):
    try:
        hkl = tuple(finite_float(v, "晶面指数") for v in item)
        if len(hkl) == 3 and all(v.is_integer() for v in hkl) and any(hkl):
            return tuple(int(v) for v in hkl)
    except (TypeError, ValueError):
        pass
    raise ValueError("晶面指数须为三个整数且不能全部为零。")


def _friedel(hkl):
    return hkl if next(v for v in hkl if v) > 0 else tuple(-v for v in hkl)


def _selected(hkl, equivalents, family, specified):
    for h, k, l in (hkl, *[_indices(r) for r in equivalents]):
        if family == "00l" and h == k == 0:
            return True
        if family == "h00" and k == l == 0:
            return True
        if family == "0k0" and h == l == 0:
            return True
        if family == "manual" and _friedel((h, k, l)) in specified:
            return True
    return False


def _intensity(x, y, roi, scan, method):
    lo, hi = interval(roi)
    if lo < max(scan[0], x[0])-1e-8 or hi > min(scan[1], x[-1])+1e-8:
        raise ValueError("扫描范围未覆盖整个强度窗口。")
    first, last = np.searchsorted(x, [lo-1e-10, hi+1e-10])
    xx, yy = x[first:last], y[first:last]
    if len(xx) < 5:
        raise ValueError("强度窗口至少需要五个实测通道。")
    offset, slope = edge_line(xx, yy)
    inside = (xx > lo+1e-10) & (xx < hi-1e-10)
    xx = np.r_[lo, xx[inside], hi]
    yy = np.r_[np.interp(lo,x,y), yy[inside], np.interp(hi,x,y)]
    net = yy - (offset+slope*xx)
    value = float(trapezoid(net,xx) if method == "area" else np.max(net))
    tolerance = max(1., float(np.max(abs(yy)))) * (hi-lo if method == "area" else 1) * 1e-12
    if value < -tolerance:
        raise ValueError("扣除局部背景后净强度为负，请核对积分边界。")
    return value if value > tolerance else 0.


def orientation(x, y, reflections, scan_range, *, family="00l", explicit_hkls=(), method="area"):
    """Compare net peak integrals/heights with tabulated random-powder intensities.

    Each row supplies h,k,l,two_theta,i0 and optionally roi, equivalents, overlap,
    tc_selected. F uses the matched, resolved reflection set within scan_range.
    No per-peak clipping of negative count noise prior to integration.
    """
    out = dict(ok=False,reason="",rows=[],p=None,p0=None,f=None,n=0,tc_n=0,
               tc_n_requested=0,tc_reason="",f_reason="",warnings=[],excluded=[],out_of_range=0)
    try:
        x, y = spectrum(x,y)
        scan = interval(scan_range)
        family = str(family).lower().replace("(","").replace(")","").replace(" ","")
        if family not in ("00l","h00","0k0","manual") or method not in ("area","height"):
            raise ValueError("取向族或强度方法无效。")
        specified = {_friedel(_indices(row)) for row in explicit_hkls}
        if family == "manual" and not specified:
            raise ValueError("请至少指定一个目标 hkl。")
        eligible = []
        for r in reflections:
            if not isinstance(r, Mapping):
                raise ValueError("反射条目须包含 2θ、hkl 和参考强度。")
            angle = finite_float(r.get("two_theta"),"参考 2θ")
            if not scan[0] <= angle <= scan[1]:
                out["out_of_range"] += 1
                continue
            hkl = _indices([r.get(k) for k in ("h","k","l")])
            row = dict(h=hkl[0],k=hkl[1],l=hkl[2],two_theta=angle,i0=None,
                       target=_selected(hkl,r.get("equivalents") or [],family,specified),
                       tc_selected=bool(r.get("tc_selected",True)),tc=None,
                       intensity=None,roi=None,ok=False,reason="",overlap=bool(r.get("overlap")))
            if r.get("i0") is not None:
                try:
                    row["i0"] = finite_float(r["i0"],"参考 I₀")
                except ValueError:
                    row["reference_note"] = "参考 I₀ 缺失或无效。"
            eligible.append((row,r.get("roi")))
        eligible.sort(key=lambda pair:pair[0]["two_theta"])
        rows = out["rows"] = [row for row,_ in eligible]
        if not rows:
            raise ValueError("选定角度范围内没有参考反射。")
        for i,(row,roi) in enumerate(eligible):
            center = row["two_theta"]
            coincident = any(abs(center-rows[j]["two_theta"])<1e-8 for j in (i-1,i+1) if 0<=j<len(rows))
            if row["overlap"] or coincident:
                row.update(overlap=True,reason="同位置的非等价晶面无法分配净强度，已排除重合线。")
                continue
            if roi is None:
                left = max(center-.3,(center+rows[i-1]["two_theta"])/2) if i else center-.3
                right = min(center+.3,(center+rows[i+1]["two_theta"])/2) if i+1<len(rows) else center+.3
                roi = [left,right]
            try:
                lo,hi = interval(roi)
                row["roi"] = [lo,hi]
                if not lo < center < hi:
                    raise ValueError("强度窗口须包含参考峰位且两侧均有背景。")
                row["intensity"] = _intensity(x,y,roi,scan,method)
                row["ok"] = True
            except (ValueError,TypeError) as exc:
                row["reason"] = str(exc)
        # An explicit overlapping ROI would use the same counts twice. Preserve the
        # measured values for inspection but exclude both lines from quantitative indices.
        valid_windows = sorted((row for row in rows if row["roi"] and row["ok"]),key=lambda r:r["roi"][0])
        for i, left in enumerate(valid_windows):
            for j in range(i+1,len(valid_windows)):
                right = valid_windows[j]
                if right["roi"][0] >= left["roi"][1]-1e-8:
                    break
                for row in (left,right):
                    row.update(ok=False,overlap=True,reason="与另一积分窗口相交，已排除以免重复计数。")
        out["excluded"] = [[r["h"],r["k"],r["l"]] for r in rows if r["overlap"]]
        use = [r for r in rows if not r["overlap"]]
        if out["excluded"]:
            out["warnings"].append("已从实测和参考的分子、分母中同时剔除重合线，取向因子基于其余可分辨反射。")
        out["n"] = len(use)
        if not use:
            raise ValueError("没有可分辨的反射用于取向分析。")
        if any(not r["ok"] or r["i0"] is None or r["i0"]<0 for r in use):
            out["f_reason"] = "存在未测全的反射或无效的 I₀，无法计算该范围的完整取向因子。"
        elif not any(r["target"] for r in use):
            out["f_reason"] = "角度范围内没有可分辨的目标族反射。"
        else:
            total = math.fsum(r["intensity"] for r in use)
            ref = math.fsum(r["i0"] for r in use)
            if total>0 and ref>0:
                out["p"] = math.fsum(r["intensity"] for r in use if r["target"])/total
                out["p0"] = math.fsum(r["i0"] for r in use if r["target"])/ref
                denominator = 1-out["p0"]
                if denominator>1e-14:
                    out["f"] = (out["p"]-out["p0"])/denominator
                else:
                    out["f_reason"] = "P₀ 为 1，缺少非目标族的参考强度。"
            else:
                out["f_reason"] = "实测总强度或随机粉末参考总强度为零。"
        selected = [r for r in use if r["tc_selected"]]
        out["tc_n_requested"] = len(selected)
        if not selected:
            out["tc_reason"] = "未选中 Harris TC 的反射。"
        elif any(not r["ok"] or r["i0"] is None or r["i0"]<=0 for r in selected):
            out["tc_reason"] = "所选反射含无效测量或 I₀ ≤ 0，不能计算该组 Harris TC。"
        else:
            rates = [r["intensity"]/r["i0"] for r in selected]
            mean = math.fsum(rates)/len(selected)
            if mean>0 and math.isfinite(mean):
                for r,rate in zip(selected,rates):
                    r["tc"] = rate/mean
                out["tc_n"] = len(selected)
            else:
                out["tc_reason"] = "所选反射的总相对强度为零。"
        out["ok"] = out["f"] is not None or out["tc_n"]>0
        out["reason"] = " ".join(v for v in (out["f_reason"],out["tc_reason"]) if v)
    except (ValueError,TypeError,OverflowError,FloatingPointError) as exc:
        out["reason"] = str(exc)
    return out
