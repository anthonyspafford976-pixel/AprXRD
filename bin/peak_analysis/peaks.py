"""Single-peak metrology; independent of the full-pattern refinement engine."""
import math

import numpy as np
from scipy.optimize import least_squares


def spectrum(x, y):
    x, y = np.asarray(x, dtype=float), np.asarray(y, dtype=float)
    if x.ndim != 1 or y.shape != x.shape or len(x) < 3:
        raise ValueError("谱图至少需三个一一对应的角度和强度。")
    if not np.isfinite(x).all() or not np.isfinite(y).all():
        raise ValueError("谱图含缺失或非有限的角度、强度。")
    if not np.all(np.diff(x) > 0) or x[0] < 0 or x[-1] > 180:
        raise ValueError("2θ 须在 0° 至 180° 内严格递增。")
    return x, y


def finite_float(value, label):
    try:
        result = float(value)
    except (TypeError, ValueError, OverflowError):
        raise ValueError(label + "须为有限数值。") from None
    if not math.isfinite(result):
        raise ValueError(label + "须为有限数值。")
    return result


def interval(limits):
    try:
        lo, hi = limits
    except (TypeError, ValueError):
        raise ValueError("请给出两个角度作为范围。") from None
    lo, hi = (finite_float(v, "边界") for v in (lo, hi))
    if not 0 <= lo < hi <= 180:
        raise ValueError("需要 0° ≤ 下限 < 上限 ≤ 180°。")
    return lo, hi


def edge_line(x, y):
    """Median intensity in each edge strip determines a local straight baseline."""
    n = max(1, min(12, len(x) // 10))
    x1, x2 = np.median(x[:n]), np.median(x[-n:])
    y1, y2 = np.median(y[:n]), np.median(y[-n:])
    slope = (y2 - y1) / (x2 - x1)
    return float(y1 - slope * x1), float(slope)


def pseudo_voigt(x, center, fwhm, eta):
    """Unit-area profile. η is the Lorentzian fraction, and both components share FWHM."""
    z = (np.asarray(x, dtype=float) - center) / fwhm
    gaussian = math.sqrt(4 * math.log(2) / math.pi) * np.exp(-4 * math.log(2) * z**2)
    lorentz = (2 / math.pi) / (1 + 4 * z**2)
    return ((1 - eta) * gaussian + eta * lorentz) / fwhm


def rachinger(x, y, lambda1=1.5406, lambda2=1.5444, ratio=.5):
    """Invert I(t)=I₁(t)+r I₁(t₁), sin(t₁/2)=λ₁/λ₂ sin(t/2).

    Use the same input count series for every analysis of an experimental scan.
    The transformed baseline is estimated locally in each measurement. Interpolate
    on the actual grid; if interpolation involves the current unknown channel,
    solve its two-term equation directly. Assume zero contributing signal before the scan.
    Rachinger (1948), J. Sci. Instrum. 25, 254. Count noise can produce negative I₁.
    """
    x, y = spectrum(x, y)
    a, b, r = (finite_float(v, "双线参数") for v in (lambda1, lambda2, ratio))
    if not 0 < a < b or not 0 <= r < 1:
        raise ValueError("剥离需要 0 < λ₁ < λ₂，强度比 I₂/I₁ 在 [0,1) 内。")
    if r == 0:
        return y.copy()
    earlier = np.rad2deg(2 * np.arcsin(a / b * np.sin(np.deg2rad(x / 2))))
    right = np.searchsorted(x, earlier, side="right")
    res = np.empty_like(y)
    for i, (target, j) in enumerate(zip(earlier, right)):
        if target < x[0]:
            res[i] = y[i]
        elif target >= x[i]:
            res[i] = y[i] / (1 + r)
        else:
            left = j - 1
            f = (target - x[left]) / (x[j] - x[left])
            previous = (1 - f) * res[left]
            if j == i:
                res[i] = (y[i] - r * previous) / (1 + r * f)
            else:
                res[i] = y[i] - r * (previous + f * res[j])
    return res


def fit_peak(x, y, roi, *, wavelength=1.5406, scherrer_k=.9, instrument_fwhm=0.,
             strip_ka2=False, lambda2=1.5444, ratio=.5):
    """Return a JSON-safe peak measurement. The fitted area has units counts·degrees.

    A linear baseline is initialized at the edges, then optimized together with
    the peak so that Lorentzian tails at the edges do not become background.
    R² uses the baseline-subtracted, optionally stripped observations.
    """
    blank = {key: None for key in ("center", "d_angstrom", "fwhm", "height", "area", "eta",
                                   "r_squared", "scherrer_nm", "background_slope",
                                   "background_intercept", "corrected_fwhm", "delta_2theta")}
    result = dict(blank, ok=False, reason="", warnings=[], curve={})
    try:
        x, y = spectrum(x, y)
        lo, hi = interval(roi)
        wave, k, iw = (finite_float(v, "波长、K 或仪器峰宽") for v in (wavelength, scherrer_k, instrument_fwhm))
        if wave <= 0 or k <= 0 or iw < 0:
            raise ValueError("波长和 K 须大于零，仪器 FWHM 须大于或等于零。")
        result.update(apparent=iw == 0, wavelength=wave, scherrer_k=k, instrument_fwhm=iw,
                      stripped=bool(strip_ka2), roi=[lo, hi])
        if lo < x[0]-1e-9 or hi > x[-1]+1e-9:
            raise ValueError("谱图未覆盖完整拟合窗口。")
        first, last = np.searchsorted(x, [lo-1e-10, hi+1e-10])
        xx, raw = x[first:last], y[first:last]
        if len(xx) < 9:
            raise ValueError("窗口内至少需要 9 个实测点以拟合峰形和线性背景。")
        anchor = (lo + hi) / 2
        correction = raw
        if strip_ka2:
            # The inverse only depends on earlier channels. This is exactly the same
            # count series as stripping the full scan for display or texture measurements.
            correction = rachinger(x[:last], y[:last], wave, lambda2, ratio)[first:last]
            partner = 2 * math.degrees(math.asin(wave / float(lambda2) * math.sin(math.radians(lo / 2))))
            if partner < x[0]:
                result["warnings"].append("低角端缺少 Kα₂ 对应的 Kα₁ 数据，边缘剥离依赖起始边界假设。")
        offset, slope = edge_line(xx, correction)
        baseline_start = offset + slope * xx
        net = correction - baseline_start
        i = int(net.argmax())
        height = float(net[i])
        limit = max(1e-10, float(np.max(abs(correction))) * 1e-12)
        if height <= limit:
            raise ValueError("扣除线性背景后没有可分辨的正峰。")
        if i == 0 or i == len(xx)-1:
            raise ValueError("峰顶位于窗口边缘，请扩展拟合窗口。")
        step = float(np.median(np.diff(xx)))
        left = i
        while left > 0 and net[left] > height/2:
            left -= 1
        right = i
        while right < len(xx)-1 and net[right] > height/2:
            right += 1
        width = float(np.clip(xx[right]-xx[left], step, hi-lo))
        width_min = max(1e-9, step * .35)
        init = [xx[i], width, .45, height * width, offset + slope*anchor, slope]

        def residual(params):
            center, w, eta, area, level, gradient = params
            return level + gradient*(xx-anchor) + area*pseudo_voigt(xx, center, w, eta) - correction

        opt = least_squares(residual, init, x_scale="jac", max_nfev=900,
                            bounds=([xx[0], width_min, 0., 0., -np.inf, -np.inf],
                                    [xx[-1], hi-lo, 1., np.inf, np.inf, np.inf]))
        if not opt.success or not np.isfinite(opt.x).all():
            raise ValueError("单峰模型未收敛。")
        center, w, eta, area, level, slope = map(float, opt.x)
        if center - w/2 < xx[0] or center + w/2 > xx[-1]:
            raise ValueError("窗口未覆盖拟合峰的两个半高位置。")
        if w <= width_min*1.001 or area*pseudo_voigt(center,center,w,eta) <= limit:
            raise ValueError("峰宽或峰面积不可分辨。")
        if w < 2*step:
            result["warnings"].append("拟合半高宽不足两个采样步长，宽度与尺寸需复核。")
        bg = level + slope*(xx-anchor)
        signal = correction - bg
        estimated = bg + area*pseudo_voigt(xx,center,w,eta)
        diff = correction - estimated
        amplitude = float(area*pseudo_voigt(center,center,w,eta))
        noise = 1.4826*float(np.median(abs(diff-np.median(diff))))
        if amplitude < 3*noise:
            raise ValueError("拟合峰高低于三倍局部残差噪声，未检出可靠峰。")
        sst = float(np.dot(signal-signal.mean(), signal-signal.mean()))
        if not sst > len(signal)*limit**2:
            raise ValueError("局部净信号近似常数，无法计算 R²。")
        r2 = 1 - float(np.dot(diff,diff)) / sst
        theta = math.radians(center/2)
        if not 0 < theta < math.pi/2:
            raise ValueError("拟合峰位超出布拉格定律的有效范围。")
        if iw >= w:
            intrinsic, size = None, None
            result["warnings"].append("实测 FWHM 不大于仪器 FWHM，无法分辨样品展宽或计算 Scherrer 尺寸。")
        else:
            intrinsic = math.sqrt((w-iw)*(w+iw))
            size = .1*k*wave/(math.radians(intrinsic)*math.cos(theta))
        if r2 < .5:
            result["warnings"].append("单峰模型的 R² 较低，请核对叠峰和背景。")
        result.update(ok=True,center=center,d_angstrom=wave/(2*math.sin(theta)),fwhm=w,
                      height=amplitude,area=area,eta=eta,
                      r_squared=r2,scherrer_nm=size,corrected_fwhm=intrinsic,
                      background_slope=slope,background_intercept=level-slope*anchor,
                      curve=dict(x=xx.tolist(),observed=raw.tolist(),corrected=correction.tolist(),
                                 background=bg.tolist(),calculated=estimated.tolist(),difference=diff.tolist()))
    except (TypeError, ValueError, RuntimeError, FloatingPointError, OverflowError, np.linalg.LinAlgError) as exc:
        result["reason"] = str(exc)
    return result


def relative_shifts(rows, reference=None):
    """A failed first spectrum remains a missing reference; do not change the anchor silently."""
    if reference is None and rows and rows[0].get("ok"):
        reference = rows[0].get("center")
    try:
        center = finite_float(reference, "参考峰位")
    except ValueError:
        center = None
    result = []
    for row in rows:
        delta = None
        if center is not None and row.get("ok") and row.get("center") is not None:
            val = float(row["center"])
            if math.isfinite(val):
                delta = val - center
        result.append(dict(row, delta_2theta=delta))
    return result
