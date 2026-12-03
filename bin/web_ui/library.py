"""Validated local files and a read-only projection of the v1.1 result schema."""
import json
import sys
import re
from functools import lru_cache
from pathlib import Path
from urllib.parse import quote

ROOT=Path(__file__).resolve().parents[2]
PATTERNS={".raw",".txt",".xy",".xye",".dat"}
CIF={".cif"}
sys.path.insert(0, str(ROOT / "bin"))
from user_store import Problem, RADIATION, UserStore, name_ok, reserved


def local_dir(rel):
    path=ROOT/rel
    if path.resolve()!=path or not path.is_dir():
        raise Problem("目录不可用："+str(rel),404)
    return path


def child(folder,name,extensions=None):
    path=folder/name_ok(name)
    if path.resolve()!=path or not path.exists():
        raise Problem("该项已移动或不存在。",404)
    if extensions is not None and (not path.is_file() or path.suffix.lower() not in extensions):
        raise Problem("文件类型不受支持。")
    return path


def files(rel,ext):
    folder=local_dir(rel)
    return [dict(id=p.relative_to(ROOT).as_posix(),name=p.name,size=p.stat().st_size)
            for p in sorted(folder.iterdir(),key=lambda x:x.name.casefold())
            if p.suffix.lower() in ext and p.is_file() and p.resolve()==p and not reserved(p.name)]


def selected(ids,allowed,required=True):
    if not isinstance(ids,list) or not all(isinstance(x,str) for x in ids) or len(set(ids))!=len(ids):
        raise Problem("选择列表无效。")
    if required and not ids:
        raise Problem("请至少选择一份谱图和一个物相。")
    if not set(ids)<=allowed:
        raise Problem("部分文件已移走，请刷新选择。",409)
    return ids


def job_spec(body):
    patterns=selected(body.get("patterns"),{x["id"] for x in files("input_data",PATTERNS)})
    catalog = UserStore().snapshot()["library"]
    phases=selected(body.get("phases"),{x["id"] for x in catalog if x["kind"] == "phase" and x["available"]})
    names = {x["id"]: Path(x["original_name"]).stem.casefold() for x in catalog}
    if len({names[x] for x in phases})!=len(phases):
        raise Problem("物相 CIF 主文件名需要互不相同。")
    mode=body.get("mode")
    instrument=body.get("instrument") or None
    source=body.get("radiation") or ""
    if mode not in ("powder","layered") or source not in RADIATION:
        raise Problem("样品模式或辐射源无效。")
    if instrument:
        selected([instrument],{x["id"] for x in catalog if x["kind"] == "instrument" and x["available"]})
    return dict(patterns=patterns,phases=phases,mode=mode,instrument=instrument,radiation=source or None)


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def result_folder(name):
    p=child(local_dir("results"),name)
    if not p.is_dir():
        raise Problem("结果目录不存在。",404)
    child(p,"summary.json",{".json"})
    return p


@lru_cache(maxsize=256)
def cif_settings(path, timestamp, size):
    """Read the scalar fields from the kit's GSAS-II phase export."""
    blocks = []
    with path.open(encoding="utf-8-sig", errors="replace") as stream:
        for line in stream:
            parts = line.strip().split(None, 1)
            if not parts:
                continue
            if parts[0].lower().startswith("data_"):
                blocks.append({})
            elif blocks and len(parts) == 2 and parts[0].lower() in {
                "_pd_phase_name", "_symmetry_cell_setting", "_symmetry_space_group_name_h-m",
                "_space_group_crystal_system", "_space_group_name_h-m_alt"
            }:
                blocks[-1][parts[0].lower()] = parts[1].strip().strip("\"'")
    return {block["_pd_phase_name"]: block for block in blocks if "_pd_phase_name" in block}


def independent_axes(block, phase):
    setting = block.get("_symmetry_cell_setting", block.get("_space_group_crystal_system", "")).lower()
    group = block.get("_symmetry_space_group_name_h-m", block.get("_space_group_name_h-m_alt", "")).split()
    if setting == "cubic":
        return [0]
    if setting in ("trigonal", "rhombohedral"):
        # The exported axis setting distinguishes hexagonal and rhombohedral cells.
        angles = phase.get("final", [])[3:6]
        if len(angles) != 3:
            return []
        if abs(angles[0]-90)<0.001 and abs(angles[2]-120)<0.001:
            return [0, 2]
        return [0, 3]
    if setting in ("hexagonal", "tetragonal"):
        return [0, 2]
    if setting == "orthorhombic":
        return [0, 1, 2]
    if setting == "monoclinic":
        axes = [i for i, symbol in enumerate(group[1:4]) if symbol != "1"]
        if len(group) == 4 and len(axes) == 1:
            return [0, 1, 2, 3 + axes[0]]
        uncertain = phase.get("esd", [])[3:6]
        axes = [i for i, esd in enumerate(uncertain) if esd and esd > 0]
        return [0, 1, 2] + ([3+axes[0]] if len(axes) == 1 else [])
    return list(range(6)) if setting == "triclinic" else []


def result(name):
    folder=result_folder(name)
    s=read_json(folder/"summary.json")
    base="/results/"+quote(name,safe="")+"/"
    def link(filename):
        p=folder/filename
        return base+quote(filename) if p.resolve()==p and p.is_file() else None
    m=s.get("final",{})
    sample=s.get("sample") or re.sub(r"^\d{8}_\d{6}_\d{6}_","",name)
    provenance=folder/"studio_input.json"
    submission = {}
    if provenance.is_file() and provenance.resolve()==provenance:
        submission=read_json(provenance)
        original=submission.get("original")
        if isinstance(original,str):
            sample=Path(original).name
    inputs = folder / "inputs.json"
    job = read_json(inputs).get("job", {}) if link("inputs.json") else {}
    physical = s.get("physical") or {}
    cif = folder / "final.cif"
    blocks = {}
    if link("final.cif"):
        stat = cif.stat()
        blocks = cif_settings(cif, stat.st_mtime_ns, stat.st_size)
    for phase_name, phase in physical.items():
        phase["axes"] = independent_axes(blocks.get(phase_name, {}), phase)
    return dict(id=name,sample=sample,mode=job.get("mode") or submission.get("mode"),
                phase_count=len(job.get("phases") or physical) or submission.get("phase_count",0),
                quant_reason=s.get("quant_reason"),fit_reasons=s.get("reasons") or [],
                plot=link("final_fit.png"),
                date=name[:15],a=s.get("fit_lamp"),b=s.get("quant_lamp"),reason=s.get("reason"),
                rwp=m.get("rwp"),rexp=m.get("rexp"),gof=m.get("gof"),
                lebail=s.get("matched_lebail",{}).get("rwp"),physical=physical,
                seconds=s.get("seconds"),report=link("体检报告.html"),
                gpx=link("final.gpx") if s.get("native",{}).get("passed") else None)


def history():
    out=[]
    for p in sorted(local_dir("results").iterdir(),key=lambda p:p.name,reverse=True):
        try:
            out.append(result(p.name))
        except (Problem,OSError,ValueError,TypeError,AttributeError):
            continue
    return out


def atomic_json(path,data):
    tmp=path.with_suffix(".writing")
    tmp.write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding="utf8")
    tmp.replace(path)


def trace_tail(path,limit=5000):
    try:
        if not path.is_file() or path.resolve()!=path:
            return ""
        with path.open("rb") as stream:
            size=stream.seek(0,2)
            stream.seek(max(0,size-limit))
            if size>limit:
                stream.readline()
            return stream.read(limit).decode("utf8","replace")
    except OSError:
        return ""
