"""Native histogram import, common channel weights and symmetry-constrained metric seed."""
from pathlib import Path
from itertools import product
import re
import numpy as np
from scipy.ndimage import percentile_filter
from scipy.optimize import least_squares, curve_fit
from scipy.signal import find_peaks
from GSASII import GSASIIlattice as lat

LINES = {"cu": (1.54056, 1.54439), "co": (1.78897, 1.79285), "mo": (.70932, .71361),
         "cr": (2.28970, 2.29361), "fe": (1.93604, 1.93998)}
DEFAULT = """#GSAS-II instrument parameter file
Type:PXCR
Lam1:1.54060
Lam2:1.54439
I(L2)/I(L1):0.5
Zero:0.0
Polariz.:0.7
U:2.0
V:-2.0
W:5.0
X:0.0
Y:0.0
Z:0.0
SH/L:0.03
Azimuth:0.0
Diff-type:Bragg-Brentano
Gonio.radius:280.0
"""


def instrument(work, file, source):
    body = file.read_text(encoding="utf-8-sig") if file else DEFAULT
    if source:
        key = str(source).strip().lower().replace(" ", "").replace("kα", "").replace("ka", "")
        waves = LINES.get(key)
        if not waves:
            wave = float(key)
            if not .1 < wave < 5:
                raise ValueError("单色波长需以 Å 输入")
            waves = (wave,)
        if body.count("Type:") != 1:
            raise ValueError("辐射源覆盖需要单 bank 仪器文件")
        body = re.sub(r"(?mi)^\s*(Lam[12]?|I\(L2\)/I\(L1\)):[^\n]*\n?", "", body)
        body += ("\nLam:%.10g\n" % waves[0] if len(waves) == 1 else
                 "\nLam1:%.10g\nLam2:%.10g\nI(L2)/I(L1):0.5\n" % waves)
    dest = work / "instrument.instprm"
    dest.write_text(body, encoding="utf8")
    return dest


def read_text_pattern(path):
    data = path.read_bytes()
    for encoding in ("utf-8-sig", "gb18030", "latin1"):
        try:
            content = data.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    rows = []
    for lineno, line in enumerate(content.splitlines(), 1):
        line = line.split("#")[0].strip()
        if not line or line.startswith(("!", "//")):
            continue
        fields = re.split(r"[\s,;]+", line)
        try:
            float(fields[0])
        except ValueError:
            if not rows:
                continue
            raise ValueError(f"第 {lineno} 行无法解析")
        if len(fields) not in (2, 3) or (rows and len(fields) != len(rows[0])):
            raise ValueError(f"第 {lineno} 行须有两列或三列（2θ、计数、可选标准差）")
        rows.append(list(map(float, fields)))
    a = np.asarray(rows)
    if len(a) < 20 or not np.isfinite(a).all() or np.any(np.diff(a[:, 0]) <= 0):
        raise ValueError("谱图需要至少 20 个有限且 2θ 严格递增的通道。")
    x, y = a[:, 0], a[:, 1]
    if a.shape[1] == 2 and np.any(y < 0):
        raise ValueError("负强度需提供实测标准差（第三列）。")
    sig = a[:, 2] if a.shape[1] == 3 else np.sqrt(np.maximum(y, 1.))
    if np.any(sig <= 0):
        raise ValueError("标准差必须为正。")
    return x, y, sig


def load_hist(g, path, ipfile, work, bank):
    if path.suffix.lower() == ".raw":
        histograms = g.add_powder_histogram(str(path), str(ipfile), fmthint="Bruker RAW",
                                            databank=bank, multiple=True)
        if len(histograms) != 1:
            raise ValueError("多扫描 RAW 请在作业中用 bank 指定扫描序号（从 1 起）。")
        hist = histograms[0]
    else:
        x, y, sig = read_text_pattern(path)
        pointfile = work / "observed.xye"
        np.savetxt(pointfile, np.column_stack([x, y, sig]), fmt="%.17g")
        hist = g.add_powder_histogram(str(pointfile), str(ipfile), fmthint="Topas xye")
        np.testing.assert_allclose(hist.getdata("x"), x, rtol=0, atol=1e-10)
        hist.data["data"][1][1][:] = y
        hist.data["data"][1][2][:] = 1 / sig**2
    x = np.asarray(hist.getdata("x"))
    if not np.all(np.diff(x) > 0) or not 0 < x[0] < x[-1] < 180:
        raise ValueError("需要恒波长 X 射线 2θ 角度谱。")
    hist.data["Limits"][1] = [float(x[0]), float(x[-1])]
    ip = hist.InstrumentParameters
    if not ip["Type"][0].startswith("PXC") or "Zero" not in ip:
        raise ValueError("仪器模板须为恒波长 Bragg–Brentano 粉末 X 射线。")
    for item in ip.values():
        if len(item) == 3:
            item[2] = False
    ip["Zero"][:3] = [0., 0., False]
    sample = hist.data["Sample Parameters"]
    sample.update(Type="Bragg-Brentano", Shift=[0., False], SurfRoughA=[1., False], SurfRoughB=[0., False])
    match = re.search(r"(?mi)^Gonio\.radius:\s*([\d.]+)", ipfile.read_text(encoding="utf8"))
    if match:
        sample["Gonio. radius"] = float(match.group(1))
    hist.set_refinements({"Background": {"type": "chebyschev-1", "no. coeffs": 8, "refine": True}})
    return hist


def geometry(g, layered_phase=None):
    h = g.histogram(0)
    x, y = [np.asarray(h.getdata(t)) for t in ("x", "yobs")]
    base = percentile_filter(y, 20, size=75)
    net = y - base
    ids = find_peaks(net, prominence=max(np.percentile(net, 96)*.2, 3),
                     distance=max(3, int(.12 / np.median(np.diff(x)))))[0]
    obs = []
    for i in sorted(ids, key=lambda i: -net[i])[:100]:
        use = abs(x - x[i]) < max(.14, 3.1 * np.median(np.diff(x)))
        if use.sum() < 6:
            continue
        try:
            def peak(t, c, a, u, s):
                return c + a*np.exp(-.5*((t-u)/s)**2)
            pars, _ = curve_fit(peak, x[use], y[use], p0=[base[i], max(1, net[i]), x[i], .045],
                                bounds=([-np.inf, 0, x[i]-.11, .008], [np.inf, np.inf, x[i]+.11, .2]),
                                maxfev=180)
            obs.append(pars[2])
        except (RuntimeError, ValueError):
            continue
    obs = np.sort(obs)
    ip = h.InstrumentParameters
    lam = (ip.get("Lam") or ip["Lam1"])[1]
    results = {}
    for p in g.phases():
        cell = p.data["General"]["Cell"]
        before = np.array(cell[1:4])
        rr = np.asarray(h.reflections()[p.name]["RefList"])
        if len(obs) < 3 or len(rr) < 3:
            results[p.name] = {"seed": "CIF", "observed_peaks": len(obs)}
            continue
        order = rr[:, 9]*rr[:, 3]/np.maximum(.003, np.sin(np.deg2rad(rr[:, 5]/2))**2)
        hk = rr[np.argsort(-order)[:20], :3]
        h1, k, l = hk.T
        mat = np.array([h1*h1, k*k, l*l, h1*k, h1*l, k*l]).T
        system = p.data["General"]["SGData"]["SGSys"].lower()
        groups = np.array([0, 0, 0] if system == "cubic" or cell[4] == cell[5] == cell[6] != 90 else
                          [0, 0, 1] if system in ("trigonal", "hexagonal", "tetragonal") else [0, 1, 2])
        def residual(t):
            lengths = before*(1 + t[groups])
            invd = np.sqrt(np.maximum(0., mat @ lat.cell2A([*lengths, *cell[4:7]])))
            pos = 2*np.rad2deg(np.arcsin(np.minimum(.9999, lam*invd/2)))
            d = pos[:, None] - obs
            return d[np.arange(len(pos)), np.argmin(abs(d), axis=1)] / np.sqrt(1+np.arange(len(pos)))
        starts = product((-.015, 0, .015), repeat=max(groups)+1)
        fit = min((least_squares(residual, t, bounds=(-.03, .03), loss="soft_l1", f_scale=.09)
                   for t in starts), key=lambda r: r.cost)
        if np.max(abs(fit.x)) < .02999 and np.sum(residual(fit.x)**2) < np.sum(residual(np.zeros_like(fit.x))**2):
            cell[1:4] = list(before*(1+fit.x[groups]))
            cell[7] = lat.calc_V(lat.cell2A(cell[1:7]))
        results[p.name] = dict(before=before.tolist(), after=list(cell[1:4]), observed_peaks=len(obs))
        if p.name == layered_phase and cell[4] == cell[5] == 90 and before[2] != before[0]:
            basal = rr[(rr[:,0] == 0) & (rr[:,1] == 0)]
            if len(basal) < 3:
                continue
            basal = basal[np.argsort(basal[:,5])]
            idx = np.argmin(abs(obs[:,None]-basal[:,5]),axis=1)
            strength = np.maximum(np.interp(obs,x,net),0)
            use = (abs(obs-basal[idx,5]) < .55) & (strength > .06*strength.max())
            if len(set(idx[use])) < 3 or strength[use].sum() < .55*strength.sum():
                continue
            target, order_l = obs[use], abs(basal[idx[use],2])
            radius = h.data["Sample Parameters"]["Gonio. radius"]
            def basal_error(params):
                c, shift = params
                theta = np.arcsin(np.minimum(.9999,lam*order_l/(2*c)))
                pos = 2*np.rad2deg(theta)-.36/(np.pi*radius)*shift*np.cos(theta)
                return (pos-target)*np.sqrt(strength[use]/strength[use].max())
            fit = least_squares(basal_error,[before[2],0],bounds=([.97*before[2],-500],[1.03*before[2],500]),
                                loss="soft_l1",f_scale=.04)
            if abs(fit.x[1]) < 499 and np.max(abs(basal_error(fit.x))) < .15:
                cell[1:4] = [*before[:2],float(fit.x[0])]
                cell[7] = lat.calc_V(lat.cell2A(cell[1:7]))
                h.data["Sample Parameters"]["Shift"][0] = float(fit.x[1])
                results[p.name].update(after=list(cell[1:4]), basal_lines=int(use.sum()),shift_um=float(fit.x[1]))
    return results
