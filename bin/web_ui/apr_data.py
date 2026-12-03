"""Read-only plotting data for AprXRD. Calculations stay in the validated kit."""
import csv
from functools import lru_cache
import json
import math
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading

UI = Path(__file__).resolve().parent
sys.path.insert(0, str(UI))
from library import PATTERNS, RADIATION, UserStore, Problem, child, local_dir, read_json, result_folder

MAX_DISPLAY = 16000
READ_LOCK = threading.Lock()
WAVELENGTH_LOCK = threading.Lock()
PROFILE_COLUMNS = {
    "x": "two_theta_deg", "observed": "observed", "calculated": "calculated",
    "difference": "difference", "background": "background",
}


def chart_data(name, columns, *, full=False):
    """Keep all result channels; large raw previews preserve coincident extrema."""
    n = len(columns["x"])
    if not n or any(len(values) != n for values in columns.values()):
        raise ValueError("找不到有效的谱图通道。")
    if not full and n > MAX_DISPLAY:
        signals = [v for key, v in columns.items() if key != "x"]
        bins = (MAX_DISPLAY - 2) // (2 * len(signals))
        keep = {0, n - 1}
        for start in range(0, n, math.ceil(n / bins)):
            region = range(start, min(n, start + math.ceil(n / bins)))
            for signal in signals:
                keep.add(min(region, key=signal.__getitem__))
                keep.add(max(region, key=signal.__getitem__))
        order = sorted(keep)
        columns = {key: [float(values[i]) for i in order] for key, values in columns.items()}
    else:
        columns = {key: list(map(float, values)) for key, values in columns.items()}
    out = dict.fromkeys(PROFILE_COLUMNS, None)
    out.update(columns)
    return {**{k: v if v is not None else [] for k, v in out.items()},
            "name": name, "x_unit": "° 2θ", "points": n,
            "display_points": len(columns["x"]), "reflections": []}


def pattern_worker(path, directory):
    # Use exactly the same text/Bruker importers as refinement. GSAS-II initializes
    # process-global tables; isolate those and any temporary GPX in this process.
    sys.path.insert(0, str(UI.parent))
    from start import environment
    environment()
    from powder import instrument, load_hist, read_text_pattern
    if path.suffix.lower() == ".raw":
        from GSASII import GSASIIscriptable as G2
        project = G2.G2Project(newgpx=str(directory / "preview.gpx"))
        hist = load_hist(project, path, instrument(directory, None, None), directory, None)
        x, y = hist.getdata("x"), hist.getdata("yobs")
    else:
        x, y, _ = read_text_pattern(path)
    data = chart_data(path.name, {"x": x, "observed": y})
    (directory / "preview.json").write_text(json.dumps(data, allow_nan=False), encoding="utf8")


def stamp(path):
    stat = path.stat()
    return stat.st_mtime_ns, stat.st_ctime_ns, stat.st_size


def run_reader(args, label):
    with tempfile.TemporaryDirectory(prefix="AprXRD_plot_") as tmp:
        folder = Path(tmp)
        interpreter = Path(sys.executable)
        if interpreter.name.lower() == "pythonw.exe":
            interpreter = interpreter.with_name("python.exe")
        flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        try:
            proc = subprocess.run([str(interpreter), "-I", "-B", "-X", "utf8", str(__file__), *args, tmp],
                                  cwd=tmp, capture_output=True, timeout=90, creationflags=flags)
        except subprocess.TimeoutExpired:
            raise Problem(label + "读取超时。", 422)
        if proc.returncode:
            lines = proc.stderr.decode("utf8", errors="replace").strip().splitlines()
            detail = lines[-1].split(": ", 1)[-1][:240] if lines else "文件格式无法识别"
            raise Problem("无法读取" + label + "：" + detail, 422)
        return read_json(folder / "preview.json")


@lru_cache(maxsize=4)
def cached_pattern(path, version):
    return run_reader([str(path)], "谱图")


def wavelength_record(value, line, source):
    if not isinstance(value, (float, int)) or not math.isfinite(value) or value <= 0:
        value, line = None, None
    return {"angstrom": value, "line": line, "source": source}


def instrument_worker(path, directory):
    sys.path.insert(0, str(UI.parent))
    from start import environment
    environment()
    from powder import instrument
    from GSASII import GSASIIfiles
    options = {}
    for radiation in sorted(RADIATION):
        source = ("当前辐射源设置 · " + radiation.capitalize() if radiation else
                  "当前仪器设置 · " + (path.name if path else "内置模板"))
        result = wavelength_record(None, None, source)
        try:
            file = instrument(directory, path, radiation)
            # Inspect the selected configuration. Empty records from a radiation override
            # contain no parameter. The native engine receives its own original file.
            lines = [line for line in file.read_text(encoding="utf-8-sig").splitlines(True) if line.strip()]
            banks = [line for line in lines if line.lower().lstrip().startswith("#bank ")]
            if len(banks) <= 1:
                _, (ip, _) = GSASIIfiles.ReadInstprm(lines, None, {})
                if ip["Type"][1].startswith("PXC"):
                    if "Lam1" in ip and "Lam" not in ip:
                        result = wavelength_record(ip["Lam1"][1], "Ka1", source)
                    elif "Lam" in ip and "Lam1" not in ip:
                        result = wavelength_record(ip["Lam"][1], "mono", source)
        except (OSError, ValueError, KeyError, TypeError, IndexError, AttributeError):
            pass
        options[radiation] = result
    (directory / "preview.json").write_text(json.dumps(options, ensure_ascii=False, allow_nan=False), encoding="utf8")


@lru_cache(maxsize=12)
def cached_wavelengths(path, version):
    return run_reader(["--wavelengths", str(path) if path else ""], "仪器波长")


def selected_wavelength(identifier="", radiation=""):
    if radiation not in RADIATION:
        raise Problem("辐射源选项无效。")
    path = None
    if identifier:
        path = UserStore().resolve(identifier, "instrument")
    with WAVELENGTH_LOCK:
        return cached_wavelengths(path, stamp(path) if path else None)[radiation]


def pattern(identifier, instrument="", radiation=""):
    rel, sep, name = identifier.partition("/")
    if (rel, sep) != ("input_data", "/"):
        raise Problem("请选择工作台中的谱图。")
    path = child(local_dir("input_data"), name, PATTERNS)
    # Deduplicate simultaneous imports of large files without blocking the job queue.
    with READ_LOCK:
        data = cached_pattern(path, stamp(path))
    try:
        wave = selected_wavelength(instrument, radiation)
    except Problem as exc:
        if exc.code != 409:
            raise
        wave = wavelength_record(None, None, str(exc))
    return {**data, "wavelength": wave}


@lru_cache(maxsize=4)
def cached_profile(profile_path, version, hkl_path, hkl_version):
    columns = {k: [] for k in PROFILE_COLUMNS}
    with profile_path.open(encoding="utf-8-sig", newline="") as stream:
        for row in csv.DictReader(stream):
            for key, source in PROFILE_COLUMNS.items():
                v = float(row[source])
                if not math.isfinite(v):
                    raise ValueError("轮廓数据中包含非有限数值。")
                columns[key].append(v)
    data = chart_data(profile_path.parent.name, columns, full=True)
    # report.publish writes the final histogram's full-precision Lam1 or Lam on
    # each reflection. A secondary line alone cannot establish the primary scale.
    primary = set()
    if hkl_path:
        with hkl_path.open(encoding="utf-8-sig", newline="") as stream:
            for row in csv.DictReader(stream):
                if not row.get("two_theta_deg"):
                    continue
                x = float(row["two_theta_deg"])
                if not math.isfinite(x):
                    continue
                if row.get("line") in ("Ka1", "mono"):
                    try:
                        value = float(row.get("lambda_A", ""))
                    except (ValueError, TypeError):
                        value = None
                    primary.add((row["line"], value))
                data["reflections"].append({"phase": row["phase"], "x": x,
                    "h": int(row["h"]), "k": int(row["k"]), "l": int(row["l"]),
                    "line": row.get("line")})
    line, value = next(iter(primary)) if len(primary) == 1 else (None, None)
    data["wavelength"] = wavelength_record(value, line, "精修导出 · origin_hkl.csv" if hkl_path else "精修结果未记录波长")
    return data


def profile(identifier):
    folder = result_folder(identifier)
    path = child(folder, "origin_profile.csv", {".csv"})
    hkl = child(folder, "origin_hkl.csv", {".csv"}) if (folder / "origin_hkl.csv").exists() else None
    try:
        return cached_profile(path, stamp(path), hkl, stamp(hkl) if hkl else None)
    except (csv.Error, KeyError, ValueError) as exc:
        raise Problem("无法读取此结果的谱图数据。", 422) from exc


def decisions(identifier):
    folder = result_folder(identifier)
    rows = read_json(child(folder, "decision_log.json", {".json"}))
    if not isinstance(rows, list):
        raise Problem("该记录的精修轨迹格式无效。", 422)
    return {"steps": rows}


EXAMPLE_ID = "example/synthetic.xy"


def synthetic_pattern():
    """An arbitrary mixture of Gaussian and Lorentzian lines on a sloping baseline."""
    import numpy as np
    x = np.linspace(10, 80, 3501)
    y = 40 + 0.3 * x
    for center, height, width in [(22, 180, .28), (32, 520, .32), (46, 260, .44), (63, 120, .52)]:
        z = ((x - center) / width) ** 2
        y += height * (.65 * np.exp(-4 * math.log(2) * z) + .35 / (1 + 4 * z))
    return x, y


def example():
    return {"temporary": True, "pattern": {"id": EXAMPLE_ID, "name": "通用合成谱.xy"}}


if __name__ == "__main__":
    if sys.argv[1] == "--wavelengths":
        instrument_worker(Path(sys.argv[2]) if sys.argv[2] else None, Path(sys.argv[3]))
    else:
        pattern_worker(Path(sys.argv[1]), Path(sys.argv[2]))
