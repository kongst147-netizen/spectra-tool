"""光谱数值变换：全部是纯函数（返回新数组，不修改入参）。

这些公式就是 v1 里 apply_norm / apply_scale / apply_baseline / apply_offset /
apply_jump_correction 的数值逻辑，单独抽出来是为了：
  · 复现脚本可以直接嵌入同一份源码重放，公式只写一遍，不会漂移；
  · 单元测试可以不经 GUI 直接断言数值。
"""

import numpy as np


def value_at(x: np.ndarray, y: np.ndarray, xq: float) -> float:
    """在 xq 处线性插值取值（x 需升序）。行为与 v1 Spectrum.value_at 一致。"""
    x = np.asarray(x, dtype=float)
    y = np.asarray(y, dtype=float)
    if x.size == 0:
        # 空光谱没有可插值的数据；v1 返回 0.0，后续归一化会因参考值为 0 而被跳过
        return 0.0
    if x.size == 1:
        # 单点光谱无法插值，直接把唯一值当作参考值（与 v1 一致）
        return float(y[0])
    return float(np.interp(xq, x, y))


def apply_normalize(x: np.ndarray, y: np.ndarray, wave_nm: float) -> np.ndarray:
    """按指定波长处强度归一化（整体除以该处值）。

    参考值≈0 时原样返回：v1 在 |ref| < 1e-12 时跳过该条光谱，
    避免除零产生 inf/nan 污染后续处理与日志。
    """
    ref = value_at(x, y, float(wave_nm))
    arr = np.array(y, dtype=float, copy=True)
    if abs(ref) < 1e-12:
        return arr
    return arr / ref


def apply_scale(x: np.ndarray, y: np.ndarray, factor: float) -> np.ndarray:
    """Y 轴整体乘以 factor（x 不参与计算，保留参数是为了五个变换签名一致）。"""
    return np.array(y, dtype=float, copy=True) * float(factor)


def apply_baseline(x: np.ndarray, y: np.ndarray, wave_nm: float) -> np.ndarray:
    """扣基线：整体减去指定波长处的强度值。"""
    base = value_at(x, y, float(wave_nm))
    return np.array(y, dtype=float, copy=True) - base


def apply_reference_subtract(
    x: np.ndarray,
    y: np.ndarray,
    ref_x: np.ndarray,
    ref_y: np.ndarray,
    scale: float = 1.0,
) -> np.ndarray:
    """扣参比背景：按当前光谱波长网格插值参比光谱并减去 scale × ref。"""
    wl = np.asarray(x, dtype=float)
    val = np.array(y, dtype=float, copy=True)
    rx = np.asarray(ref_x, dtype=float)
    ry = np.asarray(ref_y, dtype=float)
    if rx.size == 0 or ry.size == 0 or wl.size == 0:
        return val
    order = np.argsort(rx)
    interp_ref = np.interp(wl, rx[order], ry[order])
    return val - float(scale) * interp_ref


def apply_offset(x: np.ndarray, y: np.ndarray, delta: float) -> np.ndarray:
    """上下平移：整体加上 delta（正数上移）。"""
    return np.array(y, dtype=float, copy=True) + float(delta)


def transform_derivative(
    x: np.ndarray, derivatives: np.ndarray, order: int, tool: str, value: float
) -> np.ndarray:
    """平移或缩放指定阶数，返回新的两阶微分数组。"""
    if not isinstance(order, (int, np.integer)) or order not in (1, 2):
        raise ValueError("Choose the first or second derivative.")
    if tool not in ("shift", "scale") or not np.isfinite(value):
        raise ValueError("Invalid derivative drag parameters.")
    result = derivatives.copy()
    transform = apply_scale if tool == "scale" else apply_offset
    result[order - 1] = transform(x, result[order - 1], value)
    if not np.isfinite(result[order - 1]).all():
        raise ValueError("The adjusted derivative contains non-finite values.")
    return result


def apply_jump_fix(x: np.ndarray, y: np.ndarray, center_nm: float = 800.0) -> np.ndarray:
    """矫正 center_nm 处的向上突跃（默认 800nm）。

    v1 的判据：光谱必须同时覆盖 center-1 与 center；偏移量取
    value_at(center-1) - value_at(center)，再把 x <= center-1 的点整体减去它。
    数据不足时原样返回（不报错，保持 v1 "跳过而不是失败" 的行为）。
    """
    x = np.asarray(x, dtype=float)
    out = np.array(y, dtype=float, copy=True)
    if x.size == 0:
        return out
    center = float(center_nm)
    if float(np.min(x)) <= center - 1.0 and float(np.max(x)) >= center:
        offset = value_at(x, y, center - 1.0) - value_at(x, y, center)
        mask = x <= center - 1.0
        out[mask] = out[mask] - offset
    return out


def apply_smooth(
    x: np.ndarray, y: np.ndarray, method: str = "local_polynomial", window: int = 9, degree: int = 3
) -> np.ndarray:
    """保持波长与点数，用以采样点计的窗口平滑强度。"""
    x, y = np.asarray(x, dtype=float), np.asarray(y, dtype=float)
    if x.ndim != 1 or x.shape != y.shape or not np.isfinite(x).all() or not np.isfinite(y).all():
        raise ValueError("Expected matching one-dimensional arrays of finite samples.")
    if not isinstance(window, (int, np.integer)) or window < 3 or window % 2 == 0:
        raise ValueError("The smoothing window must be an odd integer of at least 3 points.")
    if window > x.size:
        raise ValueError(f"The {window}-point window exceeds the {x.size} available points.")

    if method == "local_polynomial":
        if not isinstance(degree, (int, np.integer)) or not 1 <= degree <= 4:
            raise ValueError("The polynomial degree must be an integer from 1 to 4.")
        if window <= degree + 1:
            raise ValueError("The window must have at least two more points than the degree.")
        steps = np.diff(x)
        if np.any(steps <= 0) or not np.isfinite(steps).all():
            raise ValueError("Wavelengths must be strictly increasing, without duplicates.")
        t, _scales, coefficients = _local_polynomial_fit(x, y, window, degree)
        result = np.polynomial.polynomial.polyval(t, coefficients, tensor=False)
    elif method in ("moving_average", "median"):
        # 两端反射补点，使每个位置的窗口保持等宽且居中。
        padded = np.pad(y, window // 2, mode="reflect")
        if method == "moving_average":
            result = np.convolve(padded, np.full(window, 1.0 / window), mode="valid")
        else:
            windows = np.lib.stride_tricks.sliding_window_view(padded, window)
            result = np.empty_like(y)
            batch = max(1, 65536 // window)
            for start in range(0, y.size, batch):
                block = slice(start, start + batch)
                result[block] = np.median(windows[block], axis=1)
    else:
        raise ValueError(f"Unknown smoothing method: {method}")
    if not np.isfinite(result).all():
        raise ValueError(
            "Smoothing produced non-finite values. Check the wavelengths and intensities."
        )
    return result


def differentiate(
    x: np.ndarray, y: np.ndarray, method: str = "local_polynomial", window: int = 9
) -> np.ndarray:
    """在原采样坐标计算两阶导数，返回形状为 (2, N) 的数组。"""
    x, y = np.asarray(x, dtype=float), np.asarray(y, dtype=float)
    if x.ndim != 1 or x.shape != y.shape or not np.isfinite(x).all() or not np.isfinite(y).all():
        raise ValueError("Expected matching one-dimensional arrays of finite samples.")
    steps = np.diff(x)
    if np.any(steps <= 0) or not np.isfinite(steps).all():
        raise ValueError("Wavelengths must be strictly increasing, without duplicates.")

    if method == "finite_difference":
        if x.size < 3:
            raise ValueError("Finite differences need at least 3 points.")
        # 三点二次插值：内点用左右点，端点分别沿用首、末三个实测点。
        with np.errstate(divide="ignore", invalid="ignore", over="ignore"):
            slopes = np.diff(y) / steps
            middle = 2 * np.diff(slopes) / (steps[:-1] + steps[1:])
            first = np.empty_like(y)
            first[1:-1] = slopes[:-1] + 0.5 * middle * steps[:-1]
            first[0] = slopes[0] - 0.5 * middle[0] * steps[0]
            first[-1] = slopes[-1] + 0.5 * middle[-1] * steps[-1]
        result = np.vstack((first, np.r_[middle[0], middle, middle[-1]]))
    elif method == "local_polynomial":
        if window != int(window) or window < 5 or window % 2 != 1:
            raise ValueError("The cubic fit window must be an odd integer of at least 5 points.")
        window = int(window)
        if x.size < window:
            raise ValueError(f"The {window}-point window exceeds the {x.size} available points.")
        result = _local_polynomial_derivatives(x, y, window)
    else:
        raise ValueError(f"Unknown differentiation method: {method}")
    if not np.isfinite(result).all():
        raise ValueError(
            "The derivatives are non-finite. Check the sampling intervals and intensities."
        )
    return result


def _local_polynomial_derivatives(x: np.ndarray, y: np.ndarray, window: int) -> np.ndarray:
    t, scales, coefficients = _local_polynomial_fit(x, y, window, 3)
    a1, a2, a3 = coefficients[1:]
    first = (a1 + (2 * a2 + 3 * a3 * t) * t) / scales
    second = ((2 * a2 + 6 * a3 * t) / scales) / scales
    return np.vstack((first, second))


def _local_polynomial_fit(
    x: np.ndarray, y: np.ndarray, window: int, degree: int
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """返回各采样点所在窗口的归一化坐标、尺度和多项式系数。"""
    half = window // 2
    x_windows = np.lib.stride_tricks.sliding_window_view(x, window)
    y_windows = np.lib.stride_tricks.sliding_window_view(y, window)
    centers = x_windows[:, half]
    scales = np.maximum(centers - x_windows[:, 0], x_windows[:, -1] - centers)
    coefficients = np.empty((len(centers), degree + 1))

    # 分批求解归一化坐标上的最小二乘，限制大窗口下的临时数组体积。
    batch = max(1, 65536 // window)
    for start in range(0, len(centers), batch):
        block = slice(start, start + batch)
        t = (x_windows[block] - centers[block, None]) / scales[block, None]
        design = np.polynomial.polynomial.polyvander(t, degree)
        u, singular, vh = np.linalg.svd(design, full_matrices=False)
        tolerance = np.finfo(float).eps * window * singular[:, 0]
        if np.any(singular[:, -1] <= tolerance):
            raise ValueError("Some wavelengths are too close to fit the polynomial reliably.")
        signals = y_windows[block] - y_windows[block, half, None]
        projected = (u.swapaxes(-2, -1) @ signals[..., None]) / singular[..., None]
        coefficients[block] = (vh.swapaxes(-2, -1) @ projected)[..., 0]

    coefficients[:, 0] += y_windows[:, half]
    # 两端沿用首、末窗口的多项式，内部点位于各自窗口中心。
    fits = np.clip(np.arange(x.size) - half, 0, len(centers) - 1)
    scales = scales[fits]
    t = (x - centers[fits]) / scales
    return t, scales, coefficients[fits].T
