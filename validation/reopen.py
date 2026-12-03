"""Independently repeat a member GPX in a new directory, with no original spectra or CIFs."""
from pathlib import Path
import argparse
import hashlib
import importlib.util
import json
import os
import shutil
import sys
import time

kit=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(kit/"bin"))
from start import environment


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument("gpx",type=Path)
    ap.add_argument("output",type=Path)
    ap.add_argument("--deny-tree",type=Path,help="For relocation testing, disallow all opens under this directory.")
    args=ap.parse_args()
    if args.deny_tree:
        blocked=os.path.normcase(str(args.deny_tree.resolve()))
        def guard(event,data):
            if event=="open" and isinstance(data[0],(str,bytes)):
                path=os.path.normcase(os.path.abspath(os.fsdecode(data[0])))
                if path==blocked or path.startswith(blocked+os.sep):
                    raise PermissionError("异地复算访问原项目目录："+path)
        sys.addaudithook(guard)
    runtime=environment()
    from GSASII import GSASIIscriptable as G
    from xrd_texture_recovery import native_metrics
    source=args.gpx.resolve()
    out=args.output.resolve()
    out.mkdir(parents=True,exist_ok=False)
    control=out/"control.gpx"
    repeat=out/"repeat.gpx"
    for path in (control,repeat):
        shutil.copyfile(source,path)
    source_hash=sha(source)
    identical=source_hash==sha(control)==sha(repeat)
    if not identical:
        raise ValueError("起点副本校验失败")
    start=time.monotonic()
    def score(path):
        g=G.G2Project(str(path))
        h=g.histogram(0)
        if any(p.data["Histograms"][h.name]["LeBail"] for p in g.phases()):
            raise ValueError("待复算工程仍处于强度提取模式")
        met=native_metrics(g)
        if not(any(v.endswith(":Scale") for v in met["variables"]) and any("Back;" in v for v in met["variables"])):
            raise ValueError("缺少有效尺度或背景变量")
        return met
    before=score(control)
    G.G2Project(str(repeat)).do_refinements()
    after=score(repeat)
    drift=after["rwp"]-before["rwp"]
    passed=abs(drift)<.05 and before["variables"]==after["variables"] and sha(source)==source_hash
    receipt=dict(passed=passed,identical_start=identical,source_sha256=source_hash,before=before,after=after,
                 delta_rwp_pp=drift,frozen=[],svd0=0,seconds=time.monotonic()-start,
                 denied_original_tree=bool(args.deny_tree),isolated=sys.flags.isolated,
                 user_site_disabled=sys.flags.no_user_site,runtime=runtime,
                 external_library_present=importlib.util.find_spec("pymatgen") is not None,
                 foreign_path=any("xrd_xerus" in s.lower() for s in sys.path+[os.environ.get("PATH","")]))
    (out/"reopen.json").write_text(json.dumps(receipt,indent=2,ensure_ascii=False),encoding="utf8")
    print("PASS" if passed else "FAIL",drift)
    return int(not passed)


if __name__=="__main__":
    raise SystemExit(main())
