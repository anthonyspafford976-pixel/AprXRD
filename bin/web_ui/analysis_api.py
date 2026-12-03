"""Bridge validated workbench file IDs to the independent quick-analysis routines."""
from functools import lru_cache
import math
import sys
from pathlib import Path

from apr_data import EXAMPLE_ID, stamp, synthetic_pattern
from library import UserStore, PATTERNS, Problem, child, local_dir

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from peak_analysis import fit_peak, orientation, rachinger, relative_shifts
from peak_analysis.cif_reference import reference
from peak_analysis.pattern_io import read_pattern


def source(identifier, cif=False):
    if not isinstance(identifier,str):
        raise Problem("需要选择工作区内的文件。")
    if cif:
        return UserStore().resolve(identifier, "phase")
    folder, _, name = identifier.rpartition("/")
    if folder != "input_data":
        raise Problem("请选择工作区内的谱图。")
    return child(local_dir(folder), name, PATTERNS)


def limits(values):
    if not isinstance(values,(tuple,list)) or len(values)!=2:
        raise ValueError("需要两个 2θ 角度边界。")
    lo, hi = map(float, values)
    if not 0<=lo<hi<180:
        raise ValueError("角区需满足 0° ≤ 下限 < 上限 < 180°。")
    return lo, hi


@lru_cache(maxsize=16)
def observed(path,version):
    return read_pattern(path)


def execute(action, body):
    wave = float(body.get("wavelength",1.5406))
    if not math.isfinite(wave) or not 0<wave<=10:
        raise ValueError("波长应以 Å 为单位且大于零。")
    if action == "reference":
        path = source(body.get("id"),cif=True)
        try:
            return reference(path,stamp(path),wave,limits(body.get("range",[5,120])))
        except (KeyError, IndexError, ZeroDivisionError, ArithmeticError) as exc:
            raise ValueError("CIF 结构参数不完整或格式有误。") from exc
    strip = body.get("strip_ka2",False)
    if not isinstance(strip,bool):
        raise ValueError("请选择是否剥离 Kα₂。")
    line2 = float(body.get("lambda2",1.5444)) if strip else None
    ratio = float(body.get("ratio",.5)) if strip else None
    def load(identifier):
        if identifier == EXAMPLE_ID:
            return synthetic_pattern()
        p = source(identifier)
        return observed(p,stamp(p))
    if action=="pattern":
        x,y = load(body.get("id"))
        if strip:
            y = rachinger(x,y,wave,line2,ratio)
        return {"x":x.tolist(),"y":y.tolist(),"name":Path(body["id"]).name}
    if action not in ("fit","texture"):
        raise Problem("未知分析接口。",404)
    samples = body.get("samples")
    if not isinstance(samples,list) or not samples:
        raise Problem("请至少勾选一份谱图。")
    if not all(isinstance(s,dict) and isinstance(s.get("id"),str) and isinstance(s.get("name",""),str) for s in samples):
        raise Problem("样品列表格式不正确。")
    if len({s["id"] for s in samples})!=len(samples):
        raise Problem("样品列表含重复条目。")
    region = limits(body.get("roi") if action=="fit" else body.get("range"))
    standard = body.get("reference")
    if action=="fit" and standard is not None and not 0<float(standard)<180:
        raise Problem("参考峰位须位于 0° 和 180° 之间。")
    refs = body.get("reflections")
    if action=="texture" and (not isinstance(refs,list) or not refs or not all(isinstance(r,dict) for r in refs)):
        raise Problem("请先选择或输入用于统计的标准反射。")
    results = []
    for sample in samples:
        identifier = sample["id"]
        try:
            x,y = load(identifier)
            if action=="fit":
                result = fit_peak(x,y,region,wavelength=wave,scherrer_k=body.get("scherrer_k",.9),
                                  instrument_fwhm=body.get("instrument_fwhm",0),strip_ka2=strip,
                                  lambda2=line2,ratio=ratio)
            else:
                if strip:
                    y = rachinger(x,y,wave,line2,ratio)
                result = orientation(x,y,refs,region,family=body.get("family","00l"),
                                     explicit_hkls=body.get("explicit_hkls",[]),method=body.get("method","area"))
        except (ValueError,OSError,Problem) as exc:
            result = {"ok":False,"reason":str(exc),"rows":[]}
        results.append({**result,"id":identifier,"name":sample.get("name") or Path(identifier).name})
    return {"rows":relative_shifts(results,standard) if action=="fit" else results}
