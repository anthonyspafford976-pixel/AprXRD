"""Use the validated text reader and the GSAS-II Bruker RAW layouts without starting GSAS-II."""
import re
import struct

import numpy as np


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


def read_pattern(path):
    if path.suffix.lower() != ".raw":
        x, y, _ = read_text_pattern(path)
    else:
        x, y = read_raw(path)
    if not 0 < x[0] < x[-1] < 180:
        raise ValueError("需要 0° 到 180° 之间的恒波长 2θ 扫描。")
    return x, y


def read_raw(path):
    """GSAS-II G2pwd_BrukerRAW single-scan v2/v3/v4 layout, including v3 short header."""
    data = path.read_bytes()
    def field(fmt, pos):
        return struct.unpack_from("<"+fmt, data, pos)[0]
    try:
        if data.startswith(b"RAW2"):
            if field("i",4) != 1:
                raise ValueError("多扫描 RAW 请先导出单条 2θ 谱图。")
            pos = 256
            n = field("H",pos+2)
            step, start = struct.unpack_from("<ff",data,pos+12)
            offset = pos+field("H",pos)
        elif data.startswith(b"RAW1.01"):
            if field("i",12) != 1:
                raise ValueError("多扫描 RAW 请先导出单条 2θ 谱图。")
            pos = 712
            n = field("i",pos+4)
            start, step = field("d",pos+16),field("d",pos+176)
            offset = pos+field("i",pos)+40
            if offset+4*n>len(data):
                offset -= 40
        elif data.startswith(b"RAW4.00"):
            if data.count(b"2Theta") != 1:
                raise ValueError("需要单条 2θ 扫描的 RAW4 文件。")
            pos = 61
            while field("I",pos) not in (0,160):
                pos += max(8,field("I",pos+4))
            scan = data[pos+32:pos+56].split(b"\0")[0]
            if scan not in (b"Locked Coupled", b"Unlocked Coupled", b"Detector Scan"):
                raise ValueError("需要耦合 2θ 扫描或探测器扫描。")
            start, step, n = struct.unpack_from("<ddI",data,pos+72)
            datum, headers = struct.unpack_from("<II",data,pos+136)
            if datum != 4:
                raise ValueError("不支持此 RAW4 通道记录长度。")
            offset = pos+160+headers
        else:
            raise ValueError("无法识别 Bruker RAW 版本，请导出为 XY 或 XYE。")
        if n < 20 or offset<0 or offset+n*4>len(data) or not np.isfinite([start,step]).all() or step<=0:
            raise ValueError("RAW 通道数、步长或文件长度异常。")
        # Native powder importer floors RAW counts at one for Poisson weighting.
        y = np.maximum(1.,np.frombuffer(data,dtype="<f4",count=n,offset=offset).astype(float))
        if not np.isfinite(y).all():
            raise ValueError("RAW 中存在非有限计数。")
        return start+np.arange(n)*step,y
    except struct.error as exc:
        raise ValueError("RAW 数据头不完整。") from exc
