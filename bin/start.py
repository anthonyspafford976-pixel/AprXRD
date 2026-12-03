"""Local GSAS-II bootstrapping, configuration and Chinese operator menu."""
from pathlib import Path
import argparse
import json
import os
import sys
import time
import traceback
from datetime import datetime

BIN = Path(__file__).resolve().parent
ROOT = BIN.parent
sys.path.insert(0, str(BIN))
if BIN.name=="xrd_practical":
    sys.path.insert(1,str(BIN.parent))
from user_store import UserStore

CONFIG = ROOT / "job_config.json"
ENV = ROOT / "local_env.json"
EXT = {".raw", ".txt", ".xy", ".xye"}


def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def write(path, value):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf8")
    tmp.replace(path)


def environment():
    prefix = Path(sys.executable).resolve().parent
    for base in (prefix / "GSAS-II", prefix, prefix.parent / "GSAS-II"):
        if (base / "GSASII" / "GSASIIscriptable.py").is_file():
            sys.path.insert(0, str(base))
            break
    from GSASII import GSASIIscriptable, GSASIIpath
    package_file = Path(GSASIIscriptable.__file__).resolve()
    if not (package_file.is_relative_to(prefix) or
            package_file.is_relative_to(prefix.parent / "GSAS-II")):
        raise ValueError("GSAS-II 模块与所选解释器安装位置不匹配。")
    GSASIIpath.SetBinaryPath()
    import numpy, scipy, matplotlib
    return dict(python=str(prefix / "python.exe"), gsasii=str(Path(GSASIIscriptable.__file__).parent),
                numpy=numpy.__version__, scipy=scipy.__version__, matplotlib=matplotlib.__version__)


def choose(files, title, many=False, all_option=False):
    if not files:
        raise ValueError(title + "：目录中没有可选文件")
    print("\n" + title)
    for i, f in enumerate(files, 1):
        print(f"  {i}. {f}")
    while True:
        ans = input(("输入序号（多选用逗号）" if many else "输入序号") +
                    ("，A 表示全部" if all_option else "") + " [1]：").strip() or "1"
        if all_option and ans.lower() == "a":
            return files
        try:
            ids = list(dict.fromkeys(int(v.strip()) for v in ans.replace("，", ",").split(",")))
            if (many or len(ids) == 1) and all(1 <= i <= len(files) for i in ids):
                return [files[i - 1] for i in ids]
        except ValueError:
            pass
        print("请输入列表中的序号。")


def files_in(folder, ext):
    if not (ROOT / folder).is_dir():
        return []
    return sorted(p.relative_to(ROOT).as_posix() for p in (ROOT / folder).iterdir()
                  if p.is_file() and p.suffix.lower() in ext)


def menu():
    patterns = choose(files_in("input_data", EXT), "选择谱图", True, True)
    catalog = UserStore().snapshot()["library"]
    def choices(kind, suffix):
        options = {f'{r["name"]} [{r["id"]}]': r["id"] for r in catalog if r["available"] and r["kind"] == kind}
        options.update((p, p) for p in files_in("input_data", {suffix}))
        return options
    models = choices("phase", ".cif")
    phases = [models[label] for label in choose(list(models), "选择 CIF（层状模式请把织构主相列在第一位）", True)]
    mode = choose(["常规粉末", "层状强织构"], "选择样品类型")[0]
    instruments = {"默认内置 Cu Kα 模板": None, **choices("instrument", ".instprm")}
    inst = instruments[choose(list(instruments), "选择仪器参数")[0]]
    radiation = input("辐射源 [随仪器，默认 Cu Kα]；可填 Cu、Co、Mo、Cr、Fe 或单色波长 Å：").strip()
    job = dict(patterns=patterns, phases=phases, mode="layered" if mode == "层状强织构" else "powder",
               instrument=inst, radiation=radiation or None)
    write(CONFIG, {"jobs": [job]})
    return [job]


def local(value, extensions):
    if not isinstance(value, str) or Path(value).is_absolute():
        raise ValueError("请使用包内相对路径：" + str(value))
    if len(value) == 32 and all(c in "0123456789abcdef" for c in value):
        for suffix, kind in ((".cif", "phase"), (".instprm", "instrument")):
            if suffix in extensions:
                return UserStore().resolve(value, kind)
    path = (ROOT / value).resolve()
    if not path.is_relative_to(ROOT) or path.suffix.lower() not in extensions or not path.is_file():
        raise ValueError("文件或扩展名无效：" + value)
    return path


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--probe", action="store_true")
    parser.add_argument("--config", nargs="?", const=str(CONFIG))
    parser.add_argument("--menu", action="store_true")
    args = parser.parse_args()
    if not args.probe and not ENV.exists():
        raise ValueError("请先运行环境自检。")
    versions = environment()
    if args.probe:
        write(ENV, versions)
        print("环境自检通过", versions["python"])
        return 0
    if Path(read(ENV)["python"]).resolve() != Path(sys.executable).resolve():
        raise ValueError("解释器与自检记录不符，请重新自检。")
    saved = (not args.config and CONFIG.exists() and not args.menu and
             choose(["选择样品和参数","沿用 job_config.json"],"运行方式")[0].startswith("沿用"))
    if args.config or saved:
        jobs = read(Path(args.config or CONFIG))["jobs"]
    else:
        jobs = menu()
    if not isinstance(jobs, list) or not jobs:
        raise ValueError("配置需要非空 jobs 列表。")
    from fit import refine
    from report import failure
    from contextlib import redirect_stdout, redirect_stderr
    errors = 0
    for job in jobs:
        patterns = job["patterns"]
        if patterns == "all":
            patterns = files_in("input_data", EXT)
        if not isinstance(patterns, list) or not patterns:
            raise ValueError("每项作业至少需要一份谱图。")
        for name in patterns:
            start = time.monotonic()
            stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
            dest = ROOT / "results" / (stamp + "_" + Path(name).stem)
            dest.mkdir(parents=True)
            print("正在精修", name, "→", dest.name, flush=True)
            try:
                if not isinstance(job["phases"], list) or not job["phases"]:
                    raise ValueError("每项作业至少需要一份 CIF。")
                phases = [local(p, {".cif"}) for p in job["phases"]]
                if len(set(p.stem.casefold() for p in phases)) != len(phases):
                    raise ValueError("每个 CIF 的文件主名必须唯一。")
                inst = local(job["instrument"], {".instprm"}) if job.get("instrument") else None
                with (dest / "run.log").open("w", encoding="utf8") as stream, redirect_stdout(stream), redirect_stderr(stream):
                    result = refine(dest, local(name, EXT), phases, inst, job, start)
                print(result["lamp"], f"Rwp {result['final']['rwp']:.3f}%", flush=True)
                errors += int(not result["native"]["passed"])
            except Exception as exc:
                with (dest / "run.log").open("a", encoding="utf8") as stream:
                    traceback.print_exc(file=stream)
                failure(dest, str(exc), time.monotonic() - start)
                print("红灯：", exc, flush=True)
                errors += 1
    return int(bool(errors))


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="backslashreplace")
    sys.stderr.reconfigure(encoding="utf-8", errors="backslashreplace")
    try:
        sys.exit(main())
    except Exception as exc:
        print("运行中止：", exc, file=sys.stderr)
        sys.exit(2)
