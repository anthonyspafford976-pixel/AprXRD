"""Offline random-powder sticks for a known CIF. See SOURCES.txt for data provenance."""
from fractions import Fraction
from functools import lru_cache
import gzip
import json
import math
from pathlib import Path
import re

import numpy as np


@lru_cache(maxsize=1)
def tables():
    with gzip.open(Path(__file__).with_name("crystal_tables.json.gz"), "rt", encoding="utf8") as stream:
        return json.load(stream)


def tokens(text):
    """CIF 1.x quoted fields, comments and semicolon text fields."""
    token = re.compile(r"""'(.*?)'(?=\s|$)|"(.*?)"(?=\s|$)|(\S+)""")
    multiline = None
    for line in text.splitlines():
        if line.startswith(";"):
            if multiline is None:
                multiline = [line[1:]]
                continue
            yield "\n".join(multiline), False
            multiline = None
            line = line[1:]
        if multiline is not None:
            multiline.append(line)
            continue
        for match in token.finditer(line):
            plain = match[3]
            if plain and plain.startswith("#"):
                break
            yield match[match.lastindex], plain is not None
    if multiline is not None:
        raise ValueError("CIF 多行文本未闭合。")


def parse_block(path):
    items = list(tokens(path.read_text(encoding="utf-8-sig", errors="replace")))
    i, current, blocks = 0, None, []
    def control(item):
        s, plain = item
        return plain and (s.startswith("_") or s.lower().startswith(("data_", "save_")) or s.lower() in ("loop_", "stop_", "global_"))
    while i < len(items):
        value, plain = items[i]
        i += 1
        if not plain:
            continue
        key = value.lower()
        if key.startswith("data_"):
            current = {}
            blocks.append(current)
        elif current is not None and key == "loop_":
            tags = []
            while i < len(items) and items[i][1] and items[i][0].startswith("_"):
                tags.append(items[i][0].lower())
                i += 1
            first = i
            while i < len(items) and not control(items[i]):
                i += 1
            if not tags or (i-first) % len(tags):
                raise ValueError("CIF loop 列与数据个数不匹配。")
            for j, tag in enumerate(tags):
                current[tag] = [items[k][0] for k in range(first+j, i, len(tags))]
        elif current is not None and key.startswith("_") and i < len(items) and not control(items[i]):
            current[key] = items[i][0]
            i += 1
    usable = [b for b in blocks if any(t in b for t in ("_atom_site_fract_x", "_pd_refln_index_h", "_refln_index_h"))]
    if len(usable) != 1:
        raise ValueError("请选择含一个结构或一张粉末反射表的 CIF。")
    return usable[0]


def number(value):
    answer = float(re.sub(r"\(\d+\)(?=[eE]|$)", "", str(value)))
    if not math.isfinite(answer):
        raise ValueError("CIF 含非有限数值。")
    return answer


def operation(record):
    rot, trans = np.zeros((3, 3), int), np.zeros(3)
    fields = record.lower().replace(" ", "").split(",")
    if len(fields) != 3:
        raise ValueError("CIF 对称操作须为 x,y,z 三项。")
    for i, component in enumerate(fields):
        parts = re.findall(r"[+-]?[^+-]+", component)
        if not parts or "".join(parts) != component:
            raise ValueError("CIF 对称操作无效。")
        for part in parts:
            axis = re.fullmatch(r"([+-]?)([xyz])", part)
            if axis:
                rot[i, "xyz".index(axis[2])] += -1 if axis[1] == "-" else 1
            else:
                trans[i] += float(Fraction(part))
    if abs(round(np.linalg.det(rot))) != 1:
        raise ValueError("CIF 的对称操作矩阵无效。")
    return rot, trans


def operations(block):
    records = block.get("_space_group_symop_operation_xyz") or block.get("_symmetry_equiv_pos_as_xyz")
    if records:
        groups = [operation(v) for v in (records if isinstance(records,list) else [records])]
        return np.array([g[0] for g in groups]), np.array([g[1] for g in groups]), ""
    clean = lambda v: re.sub(r"[\s_]", "", str(v)).lower()
    hall = clean(block.get("_space_group_name_hall", block.get("_symmetry_space_group_name_hall", "")))
    hm = clean(block.get("_space_group_name_h-m_alt", block.get("_symmetry_space_group_name_h-m", "")))
    hm, _, choice = hm.partition(":")
    choice = choice or clean(block.get("_space_group_it_coordinate_system_code", ""))
    num = block.get("_space_group_it_number", block.get("_symmetry_int_tables_number", ""))
    candidates = [g for g in tables()["groups"]
                  if ((hall and hall == clean(g[3])) or
                      (not hall and ((hm and hm in (clean(g[1]), clean(g[2]))) or
                       (not hm and str(g[0]) == str(num)))))]
    if choice:
        candidates = [g for g in candidates if clean(g[4]) == choice]
    if not candidates:
        raise ValueError("CIF 缺少可识别的对称操作或空间群设置，可手动输入标准峰。")
    g = next((g for g in candidates if g[4] in ("2", "H")), candidates[0])
    data = np.array(g[5])
    return data[:, :9].reshape(-1,3,3), data[:,9:]/24, f"空间群 {g[1]}，设置 {g[4] or '标准'}。"


def metric(block):
    lengths = np.array([number(block["_cell_length_"+a]) for a in "abc"])
    angles = [number(block["_cell_angle_"+a]) for a in ("alpha", "beta", "gamma")]
    if min(lengths) <= 0 or not all(0<a<180 for a in angles):
        raise ValueError("CIF 晶胞参数无效。")
    ca, cb, cg = np.cos(np.deg2rad(angles))
    g = np.outer(lengths,lengths)*np.array([[1,cg,cb],[cg,1,ca],[cb,ca,1]])
    if np.min(np.linalg.eigvalsh(g)) <= 0:
        raise ValueError("CIF 晶胞度量无效。")
    return lengths, np.linalg.inv(g)


def tabulated(block, wave, scan):
    def col(*keys):
        return next((block[k] for k in keys if isinstance(block.get(k),list)), None)
    intensity = col("_pd_refln_intensity_calc", "_pd_refln_intensity_rel")
    if intensity is None:
        return None
    indices = [col("_pd_refln_index_"+k, "_refln_index_"+k) for k in "hkl"]
    spacings = col("_refln_d_spacing", "_pd_refln_d_spacing")
    angles = col("_pd_refln_2theta", "_pd_refln_2theta_calc")
    if any(v is None for v in indices) or (spacings is None and angles is None):
        return None
    recorded_wave = block.get("_diffrn_radiation_wavelength")
    if isinstance(recorded_wave, list):
        recorded_wave = recorded_wave[0] if len(recorded_wave)==1 else None
    has_wave = recorded_wave not in (None, ".", "?")
    rows = []
    for j, raw in enumerate(intensity):
        if raw in (".","?"):
            continue
        if spacings is not None:
            s = wave/(2*number(spacings[j]))
        else:
            s = math.sin(math.radians(number(angles[j])/2))*(wave/number(recorded_wave) if has_wave else 1)
        if not 0 < s < 1:
            continue
        angle = math.degrees(2*math.asin(s))
        if scan[0] <= angle <= scan[1]:
            rows.append(dict(zip("hkl", [int(v[j]) for v in indices]), two_theta=angle, i0=number(raw)))
    note = "标准强度按 CIF 粉末反射表读取。"
    if spacings is None and not has_wave:
        note += "表内仅有角度且未记录波长，沿用原表角度，请核对辐射源。"
    return sorted(rows,key=lambda r:r["two_theta"]), note


def structure_sticks(block, wave, scan):
    lengths, reciprocal = metric(block)
    rotations, shifts, setting = operations(block)
    factors = tables()["factors"]
    sites = []
    labels = block.get("_atom_site_type_symbol", block.get("_atom_site_label", []))
    if not labels:
        raise ValueError("CIF 缺少原子种类。")
    for j,label in enumerate(labels):
        element = re.match(r"[A-Za-z]+", label)
        symbol = element[0].capitalize() if element else ""
        if symbol not in factors:
            raise ValueError(f"缺少 {label} 的 X 射线散射因子，可改用手动标准峰。")
        point = np.array([number(block["_atom_site_fract_"+a][j]) for a in "xyz"])
        expanded = (rotations @ point + shifts) % 1
        # Deposited special positions often use five-decimal thirds.
        unique = []
        for p in expanded:
            delta = p-np.array(unique) if unique else None
            if delta is None or not np.any(np.max(np.abs(delta-np.rint(delta)),axis=1)<2e-5):
                unique.append(p)
        def atom_value(tag, default):
            vals = block.get(tag)
            return number(vals[j]) if vals and vals[j] not in ("?",".") else default
        occupancy = atom_value("_atom_site_occupancy", 1.)
        b = atom_value("_atom_site_b_iso_or_equiv", None)
        if b is None:
            b = 8*math.pi**2 * atom_value("_atom_site_u_iso_or_equiv", 0.)
        sites.append((np.array(unique),occupancy,b,factors[symbol]))
    qmax = 2*math.sin(math.radians(scan[1]/2))/wave
    ext = np.ceil(lengths*qmax).astype(int)
    if math.prod(2*int(v)+1 for v in ext)>1_000_000:
        raise ValueError("此晶胞的候选反射过多，请缩小计算角区。")
    hkl = np.stack(np.meshgrid(*(np.arange(-v,v+1) for v in ext), indexing="ij"),axis=-1).reshape(-1,3)
    q2 = np.einsum("ij,jk,ik->i",hkl,reciprocal,hkl)
    qmin = 2*math.sin(math.radians(scan[0]/2))/wave
    keep = (q2>0)&(q2>=qmin*qmin)&(q2<=qmax*qmax)
    hkl, q2 = hkl[keep],q2[keep]
    # Same deposited-setting extinction check as cif_prefit_worker.forbidden.
    # A screw, glide or lattice centring can cancel a reciprocal vector exactly.
    present = np.ones(len(q2),dtype=bool)
    for rotation, translation in zip(rotations,shifts):
        phase = hkl @ translation
        present &= ~(np.all(hkl @ rotation == hkl,axis=1) & (abs(phase-np.rint(phase))>1e-5))
    hkl, q2 = hkl[present], q2[present]
    theta = np.arcsin(np.clip(wave*np.sqrt(q2)/2,0,1))
    s2 = q2/4
    intensity = np.empty(len(q2))
    for start in range(0,len(hkl),4096):
        sl = slice(start,start+4096)
        total = np.zeros(len(hkl[sl]),complex)
        for positions,occ,b,(fa,fb,fc) in sites:
            ff = np.exp(-s2[sl,None]*fb) @ fa + fc
            phase = np.exp((2j*np.pi)*(hkl[sl] @ positions.T)).sum(axis=1)
            total += occ * ff * np.exp(-b*s2[sl]) * phase
        t = theta[sl]
        intensity[sl] = abs(total)**2 * (1+np.cos(2*t)**2)/(np.sin(t)**2*np.cos(t))
    angles = np.rad2deg(2*theta)
    shells = {}
    for j in np.argsort(angles):
        if intensity[j] <= 0:
            continue
        key = round(float(angles[j]),6)
        shells.setdefault(key, []).append(int(j))
    sums = [(float(intensity[inds].sum()),angle,inds) for angle,inds in shells.items()]
    maximum = max((s[0] for s in sums),default=0)
    rows = []
    for value,angle,inds in sums:
        if value <= maximum*1e-5:
            continue
        cutoff = np.max(intensity[inds])*1e-9
        shell = [tuple(map(int,hkl[j])) for j in inds if intensity[j]>cutoff]
        best = max(shell, key=lambda v:(min(v)>=0, v[0],v[1],v[2]))
        star = np.array(best) @ rotations
        equiv = set(map(tuple,np.vstack([star,-star]).tolist()))
        overlap = any(v not in equiv for v in shell)
        rows.append(dict(zip("hkl",best),two_theta=angle,i0=100*value/maximum,
                         equivalents=sorted(equiv),overlap=overlap))
    return rows, "中性原子散射因子、占位率、各向同性温度因子及粉末洛伦兹–偏振因子。"+setting


@lru_cache(maxsize=12)
def reference(path, stamp, wave, scan):
    block = parse_block(path)
    result = tabulated(block,wave,scan)
    source = "CIF 粉末反射表" if result is not None else "CIF 结构计算"
    rows, note = result if result is not None else structure_sticks(block,wave,scan)
    if not rows:
        raise ValueError("此角区内没有标准粉末峰。")
    return {"rows":rows,"source":source,"notes":note}
