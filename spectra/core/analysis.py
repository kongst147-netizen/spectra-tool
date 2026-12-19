"""峰识别 / 半高全宽 / 积分：从 v1 SpectrumApp 原样搬运的数值算法。

搬运原则：**只改函数签名（self/Spectrum -> 两个数组）与返回值包装，
不改任何中间计算**。这些算法是"科学结论"本身，改动一行都可能让同一个
样品得出不同的峰位/FWHM/面积，因此测试用黄金值锁死行为。
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

FIRST_PEAK_METHOD_LEGACY = "legacy"
FIRST_PEAK_METHOD_D2_MULTISCALE = "d2_multiscale"
FIRST_PEAK_METHOD_D2_RED_EDGE_FIT = "d2_red_edge_fit"
FIRST_PEAK_METHODS = (
    FIRST_PEAK_METHOD_D2_MULTISCALE,
    FIRST_PEAK_METHOD_D2_RED_EDGE_FIT,
    FIRST_PEAK_METHOD_LEGACY,
)

# ================= 第一激子峰识别的稳健性参数（v1 原值）=================
# 【策略】严格按位置：从长波到短波扫描，第一个"合格"峰即为第一激子峰，
# 不做强度偏置（长波端较弱的真实峰优先于短波端更强的峰）。
PEAK_MEDIAN_NM = 8.0  # 中值滤波窗口（去尖刺/坏点），单位 nm
PEAK_MIN_WIDTH_NM = 5.0  # 峰半高宽下限（nm），排除残余窄刺
PEAK_SMOOTH_FRAC = 0.02  # 平滑窗口占重采样点数的比例
PEAK_MIN_PROM_FRAC = 0.05  # 显著度下限：占动态范围的比例
PEAK_K_SIGMA = 5.0  # 显著度下限：噪声 σ 的倍数
PEAK_EDGE_FRAC = 0.03  # 短波端最小边距（避开边界假峰）
PEAK_EDGE_FRAC_LONG = 0.01  # 长波端最小边距（首峰常贴近红边，放宽以免漏检）
PEAK_MIN_SEP_NM = 10.0  # 同一峰顶附近合并范围（nm）
PEAK_USE_SECOND_DERIV = True  # 用二阶导数补充候选峰（肩峰/斜背景上的弱峰）
PEAK_D2_K = 5.0  # 二阶导数候选：深度需 ≥ K × d²噪声
PEAK_D2_AMP_FRAC = 0.5  # 二阶导数候选：局部抬升需 ≥ 该比例 × 动态范围×MIN_PROM
PEAK_D2_AMP_MIN = 0.4  # 二阶导数候选的幅度证据下限（× 显著度阈值）

# ================= 半高全宽（FWHM）（v1 原值）=================
FWHM_SMOOTH_FRAC = 0.03  # 找峰前的滑动平均窗口比例（抗噪，按区间点数取）
FWHM_MIN_POINTS = 5  # 区间内至少需要的点数
FWHM_PEAK_WIN_FRAC = 0.05  # 回到原始数据修正峰位的窗口比例


def _moving_average(y, win):
    """带镜像边界的滑动平均（win 为奇数），用于抑制高频噪声。"""
    if win <= 1:
        return np.asarray(y, dtype=float).copy()
    half = win // 2
    padded = np.pad(np.asarray(y, dtype=float), half, mode="reflect")
    kernel = np.ones(win, dtype=float) / float(win)
    return np.convolve(padded, kernel, mode="valid")


def _median_filter(y, win):
    """滑动中值滤波（win 为奇数）：剔除单点尖刺/坏点，同时保留宽峰的峰位与峰高。"""
    y = np.asarray(y, dtype=float)
    if win <= 1 or y.size <= win:
        return y.copy()
    half = win // 2
    padded = np.pad(y, half, mode="reflect")
    try:
        from numpy.lib.stride_tricks import sliding_window_view

        return np.median(sliding_window_view(padded, win), axis=1)
    except Exception:
        out = np.empty_like(y)
        for i in range(y.size):
            out[i] = np.median(padded[i : i + win])
        return out


def _peak_prominence(y, i, max_span):
    """峰显著度：峰值减去两侧谷值中较高者（搜索范围受限，整体 O(n)）。"""
    n = y.size
    left_min = y[i]
    j, steps = i - 1, 0
    while j >= 0 and steps < max_span and y[j] <= y[i]:
        left_min = min(left_min, y[j])
        j -= 1
        steps += 1
    right_min = y[i]
    k, steps = i + 1, 0
    while k < n and steps < max_span and y[k] <= y[i]:
        right_min = min(right_min, y[k])
        k += 1
        steps += 1
    return float(y[i] - max(left_min, right_min))


def _second_deriv_candidates(y, y_d, dx, w_med, w_sm, rng, sigma, npts, thr):
    """二阶导数候选峰（含肩峰），返回 {index: 深度/噪声比}。

    二阶导数能消掉缓变背景，并把"肩峰"变成极小值，所以在"斜背景上的弱首峰、
    肩峰、相互重叠的峰"这些场景下比直接找局部极大灵敏得多；
    代价是放大噪声，因此这里做了四重限制：
      · 先额外平滑一次；
      · 用 MAD 估计 d² 的噪声 σ_d2，深度须 ≥ PEAK_D2_K × σ_d2；
      · 半深宽 ≥ PEAK_MIN_WIDTH_NM（排除单点残留）；
      · 必须有"幅度证据"：显著度或按特征自身宽度取的弦高
        ≥ PEAK_D2_AMP_MIN × 阈值——否则只是尾部拐弯/台阶，不是真实的吸收峰。
    """
    y_dd = _moving_average(y_d, w_sm)
    d2 = np.diff(y_dd, n=2)
    d2 = np.concatenate([[d2[0]], d2, [d2[-1]]])
    nd = -d2  # 峰/肩 → 极大值
    med = float(np.median(nd))
    sigma_d2 = 1.4826 * float(np.median(np.abs(nd - med)))
    if sigma_d2 <= 0 or rng <= 0:
        return {}
    # 用"更激进去尖刺"的曲线再做一次 d²：真宽峰/肩峰依旧显著，尖刺会消失
    w_med2 = max(w_med * 2 + 1, (int(round(16.0 / dx)) | 1))
    y_rob = _moving_average(_median_filter(y, w_med2), w_sm)
    d2r = np.diff(_moving_average(y_rob, w_sm), n=2)
    d2r = np.concatenate([[d2r[0]], d2r, [d2r[-1]]])
    ndr = -d2r

    max_span = max(int(round(0.3 * npts)), 5)
    min_w = max(int(round(PEAK_MIN_WIDTH_NM / dx)), 2)
    need_amp = PEAK_D2_AMP_MIN * max(thr, 3.0 * sigma)
    out = {}
    for i in range(1, npts - 1):
        if nd[i] < nd[i - 1] or nd[i] <= nd[i + 1]:
            continue
        depth = _peak_prominence(nd, i, max_span)
        if depth < PEAK_D2_K * sigma_d2:
            continue
        if _peak_prominence(ndr, i, max_span) < 0.6 * depth:
            continue  # 尖刺/坏点在去尖刺曲线上不稳定
        half = nd[i] - 0.5 * depth
        left = r = i
        while left > 0 and nd[left] > half:
            left -= 1
        while r < npts - 1 and nd[r] > half:
            r += 1
        if (r - left) < min_w:
            continue
        # 幅度证据：① 平滑曲线上的显著度；② 按特征自身宽度(W)取的弦高
        # （弦高去掉局部线性背景，故对斜背景上的肩峰/弱峰也有效）
        W = max((r - left) // 2, min_w)
        a = max(0, i - W)
        b = min(npts - 1, i + W)
        chord = float(y_d[i] - 0.5 * (y_d[a] + y_d[b]))
        prom_yd = _peak_prominence(y_d, i, max_span)
        if max(prom_yd, chord) < need_amp:
            continue
        out[i] = depth / sigma_d2
    return out


@dataclass(frozen=True)
class FirstPeak:
    """第一激子峰识别结果。"""

    peak_nm: float  # 峰位波长 nm
    ref_value: float  # 归一化参考值 = 峰位小窗内"原始曲线"的最大值
    snr: float  # 显著度（二阶导数候选时为 d² 信噪比，否则 prom/sigma，sigma<=0 时 inf）


def _gauss_derivs(
    y: np.ndarray, dE: float, sigma_eV: float
) -> tuple[np.ndarray, np.ndarray, np.ndarray, float]:
    """解析高斯核卷积：同时计算平滑谱 y_s、一阶导 dA/dE、负二阶导 -d²A/dE² 与 k2 噪声放大因子 ||k2||₂。

    注意 np.convolve(padded, k, mode="valid") 会翻转核 k：
      - k1 = -(u / sigma²) * g：对 y = E 卷积得 +1（上升沿 d1 > 0）；
      - k2 = ((u² - sigma²) / sigma⁴) * g：零均值对称核，对 -0.5*(E-E0)² 卷积取负得 +1。
    """
    half = max(3, int(math.ceil(4.0 * sigma_eV / dE)))
    # 边界保护：防止超短数组 pad 超过有效范围（reflect 要求 pad < len）
    half = min(half, max(1, y.size - 1))
    u = np.arange(-half, half + 1, dtype=float) * dE
    g = np.exp(-0.5 * (u / sigma_eV) ** 2)
    g /= float(np.sum(g))
    k1 = -(u / (sigma_eV**2)) * g
    # 离散核精确归一：确保 y = E 时卷积结果严格为 +1.0
    k1_norm = float(-np.sum(u * k1))
    if abs(k1_norm) > 1e-18:
        k1 = k1 / k1_norm
    k2 = ((u**2 - sigma_eV**2) / (sigma_eV**4)) * g
    k2 = k2 - float(np.mean(k2))
    k2_norm = float(0.5 * np.sum((u**2) * k2))
    if abs(k2_norm) > 1e-18:
        k2 = k2 / k2_norm
    k2_l2 = float(np.linalg.norm(k2))
    padded = np.pad(y, half, mode="reflect")
    y_s = np.convolve(padded, g, mode="valid")
    d1 = np.convolve(padded, k1, mode="valid")
    nd2 = -np.convolve(padded, k2, mode="valid")
    return y_s, d1, nd2, k2_l2


def _mad_sigma(arr: np.ndarray) -> float:
    if arr.size == 0:
        return 0.0
    med = float(np.median(arr))
    return 1.4826 * float(np.median(np.abs(arr - med)))


def _d2_multiscale_locate(x: np.ndarray, y: np.ndarray) -> dict | None:
    """方案 1 核心定位：800nm 突跃免疫 → 能量域重采样 → 多尺度高斯二阶导追踪 → 物理门控。"""
    wl_raw = np.asarray(x, dtype=float)
    val_raw = np.asarray(y, dtype=float)
    if wl_raw.size != val_raw.size or wl_raw.size < 12:
        return None
    valid = np.isfinite(wl_raw) & np.isfinite(val_raw) & (wl_raw > 0.0)
    if int(np.count_nonzero(valid)) < 12:
        return None
    wl = wl_raw[valid]
    val = val_raw[valid]
    order = np.argsort(wl)
    wl = wl[order]
    val = val[order]
    # 去除重复波长点（np.interp 需严格单调）
    keep = np.concatenate(([True], np.diff(wl) > 0.0))
    wl = wl[keep]
    val = val[keep]
    if wl.size < 12:
        return None

    # 800nm 突跃免疫（仅在内部副本修正，不修改原始数据）：
    # 仅在确有显著台阶时消除，避免影响正常光谱斜率
    val_work = val.copy()
    if float(wl[0]) <= 795.0 and float(wl[-1]) >= 805.0:
        jump = float(np.interp(799.0, wl, val_work) - np.interp(800.0, wl, val_work))
        left_grid = np.arange(785.0, 798.0, 1.0)
        right_grid = np.arange(803.0, 816.0, 1.0)
        step_l = np.abs(np.diff(np.interp(left_grid, wl, val_work)))
        step_r = np.abs(np.diff(np.interp(right_grid, wl, val_work)))
        steps = np.concatenate((step_l, step_r))
        med_step = float(np.median(steps)) if steps.size else 0.0
        val_span = float(np.max(val_work) - np.min(val_work))
        if abs(jump) > max(6.0 * med_step, 0.03 * val_span) and val_span > 0:
            val_work[wl <= 799.0] = val_work[wl <= 799.0] - jump

    # 转换到均匀能量网格 (eV)：激子峰在能量轴上近似对称
    E_asc = (1240.0 / wl)[::-1]
    y_asc = val_work[::-1]
    span_E = float(E_asc[-1] - E_asc[0])
    if not np.isfinite(span_E) or span_E <= 1e-6:
        return None
    npts = int(min(max(round(span_E / 0.002) + 1, 120), 2500))
    E_grid = np.linspace(float(E_asc[0]), float(E_asc[-1]), npts)
    y_E = np.interp(E_grid, E_asc, y_asc)
    dE = float(E_grid[1] - E_grid[0])
    if dE <= 0:
        return None

    # 噪声估计（二阶差分 MAD）+ 轻度中值去尖刺
    if npts >= 5:
        d2_raw = np.diff(y_E, n=2)
        sigma_E = _mad_sigma(d2_raw) / math.sqrt(6.0)
    else:
        sigma_E = 0.0
    w_med = int(round(0.012 / dE)) | 1
    w_med = max(3, min(11, w_med))
    y_clean = _median_filter(y_E, w_med)

    # 长波末端（低能端）基线与吸收边（onset）门控
    tail_n = max(10, int(round(0.12 * npts)))
    tail = y_clean[:tail_n]
    y_tail = float(np.median(tail))
    sigma_tail = max(sigma_E, _mad_sigma(tail))
    rng = float(np.max(y_clean) - y_tail)
    if rng <= 0:
        return None
    net_y = y_clean - y_tail
    net_min = max(5.0 * sigma_tail, 0.04 * rng)

    # 多尺度高斯导数：按能量尺度定义，若扫描窗口很窄则等比缩小
    scale_ratio = min(1.0, span_E / 0.5)
    s_fine = max(0.008, 0.022 * scale_ratio)
    s_mid = max(0.015, 0.040 * scale_ratio)
    s_coarse = max(0.025, 0.068 * scale_ratio)

    _ys_f, d1_fine, nd2_fine, l2_f = _gauss_derivs(y_clean, dE, s_fine)
    _ys_m, d1_mid, nd2_mid, l2_m = _gauss_derivs(y_clean, dE, s_mid)
    _ys_c, _d1_c, nd2_coarse, l2_c = _gauss_derivs(y_clean, dE, s_coarse)

    # 噪声传播 σ_d2 = σ_E · ||k2||₂（避免峰占满窗口或陡峭背景把 MAD(nd2) 虚高）
    sigma_d2_f = sigma_E * l2_f
    sigma_d2_m = sigma_E * l2_m
    sigma_d2_c = sigma_E * l2_c
    max_nd2_f = float(np.max(nd2_fine))
    max_nd2_m = float(np.max(nd2_mid))
    max_nd2_c = float(np.max(nd2_coarse))
    if max_nd2_m <= 0:
        return None

    max_span = max(int(round(0.35 * npts)), 8)
    margin_low = max(2, int(round(0.01 * npts)))
    margin_high = max(2, int(round(0.02 * npts)))
    flank = max(2, int(round(1.5 * s_mid / dE)))
    win_f = max(3, int(round(1.5 * s_mid / dE)))
    win_c = max(4, int(round(2.0 * s_coarse / dE)))

    thr_m = max(5.0 * sigma_d2_m, 0.05 * max_nd2_m)
    thr_f = max(4.5 * sigma_d2_f, 0.04 * max_nd2_f)
    thr_c = max(3.5 * sigma_d2_c, 0.05 * max(max_nd2_c, 0.0))

    def _has_local_max(arr: np.ndarray, center: int, half_w: int, thr: float) -> int | None:
        lo = max(1, center - half_w)
        hi = min(npts - 1, center + half_w + 1)
        best_idx = None
        best_prom = -1.0
        for k in range(lo, hi):
            if arr[k] >= arr[k - 1] and arr[k] > arr[k + 1]:
                prom = _peak_prominence(arr, k, max_span)
                if prom >= thr and prom > best_prom:
                    best_prom = prom
                    best_idx = k
        return best_idx

    chosen_mid = None
    chosen_fine = None
    chosen_prom_m = 0.0

    # 严格由低能量（长波）向高能量（短波）扫描，命中第一个通过多尺度+物理门控的谷
    for i in range(margin_low, npts - margin_high):
        if nd2_mid[i] < nd2_mid[i - 1] or nd2_mid[i] <= nd2_mid[i + 1]:
            continue
        prom_m = _peak_prominence(nd2_mid, i, max_span)
        if prom_m < thr_m:
            continue
        # 吸收边门控：排除长波平坦区的噪声小坑
        if float(net_y[i]) < net_min:
            continue
        # 红边上升沿检查：真第一激子峰低能侧必须有正的 dA/dE
        if float(np.max(d1_mid[max(0, i - flank) : i + 1])) <= 0.0:
            continue
        # 多尺度一致性：细尺度须有对应峰，粗尺度须持续显著（或中+细信噪比极强）
        j_fine = _has_local_max(nd2_fine, i, win_f, thr_f)
        if j_fine is None:
            continue
        prom_f = _peak_prominence(nd2_fine, j_fine, max_span)
        j_coarse = _has_local_max(nd2_coarse, i, win_c, thr_c)
        strong_pair = (
            sigma_d2_m > 0
            and sigma_d2_f > 0
            and prom_m >= 8.0 * sigma_d2_m
            and prom_f >= 6.0 * sigma_d2_f
        )
        if j_coarse is None and not strong_pair:
            continue
        chosen_mid = i
        chosen_fine = j_fine
        chosen_prom_m = prom_m
        break

    if chosen_mid is None or chosen_fine is None:
        return None

    # 细尺度抛物线 3 点精修二阶导极值位置
    j = chosen_fine
    peak_E_d2 = float(E_grid[j])
    if 0 < j < npts - 1:
        y0, y1, y2 = float(nd2_fine[j - 1]), float(nd2_fine[j]), float(nd2_fine[j + 1])
        denom = y0 - 2.0 * y1 + y2
        if abs(denom) > 1e-18:
            delta = 0.5 * (y0 - y2) / denom
            delta = max(-0.5, min(0.5, delta))
            peak_E_d2 = float(E_grid[j] + delta * dE)

    # 判断是否为孤立真峰（细尺度 dA/dE 附近有 + -> - 过零点）还是纯肩峰
    zr = max(1, int(round(0.8 * s_fine / dE)))
    lo_z = max(0, j - zr)
    hi_z = min(npts - 2, j + zr)
    best_zero = None
    best_dist = float("inf")
    for k in range(lo_z, hi_z + 1):
        a, b = float(d1_fine[k]), float(d1_fine[k + 1])
        if a >= 0.0 and b < 0.0 and (a - b) > 0:
            frac = a / (a - b)
            ez = float(E_grid[k] + frac * dE)
            dist = abs(ez - peak_E_d2)
            if dist < best_dist:
                best_dist = dist
                best_zero = ez
    if best_zero is not None:
        peak_E = best_zero
        is_shoulder = False
    else:
        peak_E = peak_E_d2
        is_shoulder = True

    if peak_E <= 0 or not np.isfinite(peak_E):
        return None

    # 由中尺度 -d² 峰半高宽估算初始 HWHM (eV)
    half_lvl = float(nd2_mid[chosen_mid] - 0.5 * chosen_prom_m)
    l_idx = r_idx = chosen_mid
    while l_idx > 0 and nd2_mid[l_idx] > half_lvl:
        l_idx -= 1
    while r_idx < npts - 1 and nd2_mid[r_idx] > half_lvl:
        r_idx += 1
    # 高斯 -d² 中心主瓣半高全宽约为 1.077 * sigma_gauss，这里直接取保守 HWHM 估计
    hwhm_eV = max(0.015, min(0.18, 0.75 * float(E_grid[r_idx] - E_grid[l_idx])))
    peak_nm = 1240.0 / peak_E
    snr = float("inf") if sigma_d2_m <= 0 else float(chosen_prom_m / sigma_d2_m)
    return {
        "peak_eV": peak_E,
        "peak_nm": float(peak_nm),
        "hwhm_eV": hwhm_eV,
        "snr": snr,
        "is_shoulder": is_shoulder,
        "wl": wl,
        "val": val,
        "E_grid": E_grid,
        "y_clean": y_clean,
        "dE": dE,
    }


def _ref_value_for_peak(
    wl: np.ndarray,
    val: np.ndarray,
    peak_nm: float,
    peak_eV: float,
    hwhm_eV: float,
    is_shoulder: bool,
) -> float:
    if is_shoulder:
        return float(np.interp(peak_nm, wl, val))
    half_nm = min(3.0, max(0.5, 0.25 * (peak_nm * hwhm_eV / max(peak_eV, 1e-6))))
    mask = (wl >= peak_nm - half_nm) & (wl <= peak_nm + half_nm)
    if np.any(mask):
        return float(np.max(val[mask]))
    return float(np.interp(peak_nm, wl, val))


def _detect_first_peak_d2_multiscale(x: np.ndarray, y: np.ndarray) -> FirstPeak | None:
    """方案 1：能量域多尺度高斯二阶导 + 吸收边门控 + 800nm 突跃免疫。"""
    loc = _d2_multiscale_locate(x, y)
    if loc is None:
        return None
    ref_val = _ref_value_for_peak(
        loc["wl"],
        loc["val"],
        loc["peak_nm"],
        loc["peak_eV"],
        loc["hwhm_eV"],
        loc["is_shoulder"],
    )
    return FirstPeak(peak_nm=loc["peak_nm"], ref_value=ref_val, snr=loc["snr"])


def _eval_varpro_gauss(
    Ew: np.ndarray, yw: np.ndarray, E0: float, mu: float, s: float
) -> tuple[float, tuple[float, float, float, float]]:
    """Variable Projection 评估：y ≈ A * exp(-0.5*((E-mu)/s)²) + b0 + b1*d + b2*d²，要求 A > 0。

    用二次多项式局部背景吸收陡峭带间吸收边/散射尾的曲率，避免线性背景把肩峰高斯推向高能端。
    """
    d = Ew - E0
    g = np.exp(-0.5 * ((Ew - mu) / s) ** 2)
    design = np.column_stack((g, np.ones_like(Ew), d, d**2))
    coef, *_ = np.linalg.lstsq(design, yw, rcond=None)
    amp, b0, b1, b2 = float(coef[0]), float(coef[1]), float(coef[2]), float(coef[3])
    if amp <= 0.0 or not (
        np.isfinite(amp) and np.isfinite(b0) and np.isfinite(b1) and np.isfinite(b2)
    ):
        return float("inf"), (0.0, 0.0, 0.0, 0.0)
    resid = yw - (amp * g + b0 + b1 * d + b2 * (d**2))
    return float(np.dot(resid, resid)), (amp, b0, b1, b2)


def _detect_first_peak_red_edge_fit(x: np.ndarray, y: np.ndarray) -> FirstPeak | None:
    """方案 2：方案 1 粗定位 + 低能红边半高斯与线性背景 Variable-Projection 精修。"""
    loc = _d2_multiscale_locate(x, y)
    if loc is None:
        return None
    base_ref = _ref_value_for_peak(
        loc["wl"],
        loc["val"],
        loc["peak_nm"],
        loc["peak_eV"],
        loc["hwhm_eV"],
        loc["is_shoulder"],
    )
    fallback = FirstPeak(peak_nm=loc["peak_nm"], ref_value=base_ref, snr=loc["snr"])

    E0 = float(loc["peak_eV"])
    w0 = float(loc["hwhm_eV"])
    E_grid = loc["E_grid"]
    y_clean = loc["y_clean"]

    lo_E = E0 - 2.6 * w0
    hi_E = E0 + 0.75 * w0
    mask = (E_grid >= lo_E) & (E_grid <= hi_E)
    Ew = E_grid[mask]
    yw = y_clean[mask]
    if Ew.size < 10:
        return fallback

    sst = float(np.sum((yw - float(np.mean(yw))) ** 2))
    if sst <= 0:
        return fallback

    mu_min = E0 - 0.8 * w0
    mu_max = E0 + 0.8 * w0
    s_min = max(0.012, 0.4 * w0)
    s_max = min(0.25, 2.2 * w0)
    if s_max <= s_min or mu_max <= mu_min:
        return fallback

    best_sse = float("inf")
    best_mu = E0
    best_s = max(s_min, min(s_max, w0))
    best_amp = 0.0

    cur_mu_lo, cur_mu_hi = mu_min, mu_max
    cur_s_lo, cur_s_hi = s_min, s_max
    for stage, (n_mu, n_s) in enumerate(((15, 11), (11, 9), (9, 7))):
        mus = np.linspace(cur_mu_lo, cur_mu_hi, n_mu)
        ss = np.linspace(cur_s_lo, cur_s_hi, n_s)
        for mu in mus:
            for s in ss:
                sse, (amp, _b0, _b1, _b2) = _eval_varpro_gauss(Ew, yw, E0, float(mu), float(s))
                if sse < best_sse:
                    best_sse = sse
                    best_mu = float(mu)
                    best_s = float(s)
                    best_amp = amp
        if not np.isfinite(best_sse):
            return fallback
        if stage < 2:
            half_mu = (cur_mu_hi - cur_mu_lo) / 6.0
            half_s = (cur_s_hi - cur_s_lo) / 6.0
            cur_mu_lo = max(mu_min, best_mu - half_mu)
            cur_mu_hi = min(mu_max, best_mu + half_mu)
            cur_s_lo = max(s_min, best_s - half_s)
            cur_s_hi = min(s_max, best_s + half_s)

    r2 = 1.0 - best_sse / sst
    tol = 0.02 * (mu_max - mu_min)
    if r2 < 0.85 or best_amp <= 0 or not (mu_min + tol < best_mu < mu_max - tol):
        return fallback

    peak_nm = 1240.0 / best_mu
    ref_val = _ref_value_for_peak(
        loc["wl"], loc["val"], peak_nm, best_mu, best_s, loc["is_shoulder"]
    )
    return FirstPeak(peak_nm=float(peak_nm), ref_value=float(ref_val), snr=loc["snr"])


def detect_first_exciton_peak(
    x: np.ndarray, y: np.ndarray, *, method: str = FIRST_PEAK_METHOD_LEGACY
) -> FirstPeak | None:
    """稳健识别第一激子吸收峰（最低能量 = 最长波长的显著峰）。

    支持三种算法：
      - "legacy"（默认，保持与 v1 黄金值完全一致）：原谱局部极大 + 二阶差分补充；
      - "d2_multiscale"（方案 1）：能量域多尺度高斯二阶导 + 吸收边门控 + 800nm 突跃免疫；
      - "d2_red_edge_fit"（方案 2）：方案 1 粗定位 + 红边高斯与线性背景精修拟合。
    """
    if method == FIRST_PEAK_METHOD_D2_MULTISCALE:
        return _detect_first_peak_d2_multiscale(x, y)
    if method == FIRST_PEAK_METHOD_D2_RED_EDGE_FIT:
        return _detect_first_peak_red_edge_fit(x, y)
    if method == FIRST_PEAK_METHOD_LEGACY:
        return _detect_first_peak_legacy(x, y)
    raise ValueError(f"Unknown first peak method: {method}")


def _detect_first_peak_legacy(x: np.ndarray, y: np.ndarray) -> FirstPeak | None:
    """经典综合算法（v1 原样保留）：原谱局部极大 + 二阶差分候选峰。

    抗噪 / 抗坏点措施：
    1) 重采样到均匀网格，避免原始采样间隔不均造成伪极值；
    2) 中值滤波去掉尖刺（坏点、宇宙射线），再滑动平均抑制高频噪声；
       并用"平滑稳定性"判据剔除尖刺：真宽峰在额外平滑下显著度基本不变，
       尖刺/坏点会骤降（该判据是局部的，贴近红边的真峰也不会被误杀）；
    3) 用二阶差分的 MAD 估计噪声 σ（对峰形不敏感），显著度下限取
       max(K·σ, 动态范围×MIN_PROM)，滤掉噪声毛刺；
    4) 峰需离数据两端足够远（长波端更宽松），半高宽 ≥ MIN_WIDTH；
       紧贴边界的峰改用单侧显著度（阈值 2 倍），避免红边首峰因谷值被截断而漏检；
    5) 候选峰有两个来源：平滑曲线的局部极大（常规峰），以及二阶导数的显著极小
       （肩峰、或被缓变背景淹没的弱峰——二阶导数能消掉背景，故更灵敏）；
    6) **严格按位置判定**：由长波向短波扫描，取第一个合格候选作为第一激子峰，
       与该峰的强弱无关；归一化使用去噪后的峰值，避免带噪原始值造成过冲。
    识别不到返回 None。
    """
    wl = np.asarray(x, dtype=float)
    val = np.asarray(y, dtype=float)
    n = wl.size
    if n < 12:
        return None
    span = float(wl[-1] - wl[0])
    if not np.isfinite(span) or span <= 0:
        return None
    step = float(np.median(np.diff(wl)))
    if not np.isfinite(step) or step <= 0:
        step = span / float(n - 1)
    npts = int(min(max(round(span / step) + 1, 60), 4000))
    x_fit = np.linspace(float(wl[0]), float(wl[-1]), npts)
    y_fit = np.interp(x_fit, wl, val)
    dx = float(x_fit[1] - x_fit[0])

    # 噪声估计：二阶差分只反映噪声，不受宽峰形状影响
    if npts >= 5:
        d2 = np.diff(y_fit, n=2)
        sigma = 1.4826 * float(np.median(np.abs(d2 - np.median(d2)))) / float(np.sqrt(6.0))
    else:
        sigma = 0.0

    # 去尖刺（中值）→ 去高频噪声（滑动平均）
    w_med = int(round(PEAK_MEDIAN_NM / dx))
    w_med = max(3, w_med + (0 if w_med % 2 else 1))
    w_sm = int(round(PEAK_SMOOTH_FRAC * npts))
    w_sm = max(5, w_sm + (0 if w_sm % 2 else 1))
    y_med = _median_filter(y_fit, w_med)  # 只去尖刺，保留宽峰形状
    y_d = _moving_average(y_med, w_sm)  # 再去高频噪声

    rng = float(np.max(y_d) - np.min(y_d))
    if rng <= 0:
        return None
    thr = max(PEAK_K_SIGMA * sigma, PEAK_MIN_PROM_FRAC * rng)

    max_span = max(int(round(0.3 * npts)), 5)
    margin_short = int(round(PEAK_EDGE_FRAC * npts))  # 短波端
    margin_long = int(round(PEAK_EDGE_FRAC_LONG * npts))  # 长波端（红边）
    min_half_w = max(int(round(PEAK_MIN_WIDTH_NM / dx)), 2)
    edge_zone = max(int(round(15.0 / dx)), w_sm)  # 贴边判定范围

    def _ok(i):
        """返回 (是否合格, 显著度, 半高宽点数)。"""
        lmin = float(np.min(y_d[max(0, i - max_span) : i + 1]))
        rmin = float(np.min(y_d[i : i + max_span + 1]))
        near_edge = i >= npts - 1 - margin_long - edge_zone or i <= margin_short + edge_zone
        if near_edge:
            # 贴边峰：一侧的谷值被数据边界截断，改用可测一侧的显著度，
            # 但把门槛提高到 2×阈值，避免噪声假峰（红边首峰常落在这里）
            prom = y_d[i] - min(lmin, rmin)
            need = 2.0 * thr
        else:
            prom = y_d[i] - max(lmin, rmin)
            need = thr
        if prom < need:
            return False, prom, 0
        # 尖刺判据（局部、不依赖边界上下文）：真宽峰在额外平滑下显著度基本不变，
        # 而尖刺/坏点会骤降。红边处的峰同样适用，不会被误杀。
        prom_med = _peak_prominence(y_med, i, max_span)
        if prom < 0.7 * prom_med:
            return False, prom, 0
        half = y_d[i] - 0.5 * prom
        left = right = i
        while left > 0 and y_d[left] > half:
            left -= 1
        while right < npts - 1 and y_d[right] > half:
            right += 1
        return (right - left) >= min_half_w, prom, (right - left)

    # 二阶导数候选（肩峰 / 被缓变背景淹没的弱峰）
    d2_map = (
        _second_deriv_candidates(y_fit, y_d, dx, w_med, w_sm, rng, sigma, npts, thr)
        if PEAK_USE_SECOND_DERIV
        else {}
    )
    from_d2 = False

    idx = None
    for i in range(npts - 2, 0, -1):  # 由长波向短波扫描
        if i < margin_short or i > npts - 1 - margin_long:
            continue
        is_max = y_d[i] >= y_d[i - 1] and y_d[i] > y_d[i + 1]
        if is_max and _ok(i)[0]:  # 常规峰：幅度/显著度判据
            idx = i
            break
        if i in d2_map:  # 肩峰等：二阶导数判据
            idx = i
            from_d2 = True
            break
    if idx is None:
        return None
    # 峰顶微调：在 ±PEAK_MIN_SEP_NM 内取"最近的合格局部极大"，
    # 处理平顶，以及两个靠得很近的峰被二阶导数合并成鞍部的情况
    limit = max(int(round(PEAK_MIN_SEP_NM / dx)), 1)
    best = None
    for k in range(max(1, idx - limit), min(npts - 1, idx + limit + 1)):
        if k == idx:
            continue
        if y_d[k] >= y_d[k - 1] and y_d[k] > y_d[k + 1] and _ok(k)[0]:
            if best is None or abs(k - idx) < abs(best - idx):
                best = k
    if best is not None:
        idx = best
    if from_d2 and idx in d2_map:
        snr = float(d2_map[idx])  # 二阶导数候选：报告其 d² 信噪比
    else:
        prom = _peak_prominence(y_d, idx, max_span)
        snr = float("inf") if sigma <= 0 else prom / sigma
    # 参考值 = 峰位小窗内"原始曲线"的最大值：
    # 检测用稳健曲线（中值+平滑）保证峰位不跑偏，但参考值不能取平滑曲线
    # ——平滑会把 ~10 nm 宽的峰压低 10% 以上。小窗最大值对单点噪声的抬升
    # 约 1σ，远小于平滑造成的偏差。
    ref_w = max(2, w_med // 3)
    a = max(0, idx - ref_w)
    b = min(npts - 1, idx + ref_w)
    ref_val = float(np.max(y_fit[a : b + 1]))
    return FirstPeak(peak_nm=float(x_fit[idx]), ref_value=ref_val, snr=snr)


@dataclass(frozen=True)
class FwhmResult:
    """FWHM 测量结果；字段与 v1 _fwhm_in_range 返回的 dict 一一对应。"""

    peak_nm: float
    peak_y: float
    base: float
    half_y: float
    half_h: float
    left_nm: float
    right_nm: float
    fwhm_nm: float


def fwhm_in_range(x: np.ndarray, y: np.ndarray, x1: float, x2: float) -> FwhmResult | None:
    """在 [x1,x2] 内找最高峰并求半高全宽（FWHM），返回 FwhmResult 或 None。

    步骤：
      1. 取区间内的点并按 x 升序；
      2. 轻微滑动平均后取最高点作为峰，再回到原始数据在小窗口内修正峰位 / 峰高；
      3. 基线 = 区间两端连线在峰位处的取值（背景倾斜时比"区间最小值"更合理）；
         若两端连线几乎贴住峰顶，则退回区间最小值兜底；
      4. 半高高度 =（峰高 − 基线）/ 2，从峰位向两侧找曲线降到半高处的交点，
         线性插值得到左右位置，两者之差即 FWHM。
    """
    x = np.asarray(x, dtype=float)
    y = np.asarray(y, dtype=float)
    if x.size < 3 or y.size != x.size:
        return None
    lo, hi = (float(x1), float(x2)) if x1 <= x2 else (float(x2), float(x1))
    m = (x >= lo) & (x <= hi)
    if np.count_nonzero(m) < FWHM_MIN_POINTS:
        return None
    xs, ys = x[m], y[m]
    o = np.argsort(xs)
    xs, ys = xs[o], ys[o]
    n = xs.size
    # 全量数据（升序）用于估计区间外的背景
    of = np.argsort(x)
    xf, yf = x[of], y[of]
    win = int(round(n * FWHM_SMOOTH_FRAC))
    if win % 2 == 0:
        win += 1
    ys_s = _moving_average(ys, win) if win > 1 else ys
    i_peak = int(np.argmax(ys_s))
    # 回到原始数据：在平滑峰位附近的小窗口里取真正的最高点
    w = max(win, int(round(n * FWHM_PEAK_WIN_FRAC)), 1)
    a = max(i_peak - w, 0)
    b = min(i_peak + w + 1, n)
    j = a + int(np.argmax(ys[a:b]))
    peak_x, peak_y = float(xs[j]), float(ys[j])
    ymin = float(np.min(ys))
    if peak_y - ymin <= 0:
        return None
    # 基线：把区间向两侧各扩展 50%（取到数据边界为止）后用两端连线在峰位处的值。
    # 这样"只框住峰、没框到两侧背景"的窄区间不会被峰自己的高度拉高基线而虚报半高宽。
    pad = 0.5 * float(xs[-1] - xs[0])
    xl_ext = max(float(xs[0]) - pad, float(xf[0]))
    xr_ext = min(float(xs[-1]) + pad, float(xf[-1]))
    bl = float(np.interp(xl_ext, xf, yf))
    br = float(np.interp(xr_ext, xf, yf))
    if xr_ext - xl_ext < 1e-12:
        base = 0.5 * (bl + br)
    else:
        base = float(np.interp(peak_x, [xl_ext, xr_ext], [bl, br]))
    if base > peak_y - 0.02 * (peak_y - ymin):  # 基线几乎贴住峰顶 → 取最小值兜底
        base = ymin
    half = (peak_y - base) / 2.0
    if half <= 0:
        return None
    net = ys - base

    def cross(i_from, step):
        """从峰位向一侧找 net 降到 half 的位置，线性插值出交点 x。"""
        i = i_from
        while 0 <= i + step < n:
            i2 = i + step
            if net[i2] <= half:
                dy = float(net[i2] - net[i])
                if abs(dy) < 1e-15:
                    return float(xs[i2])
                f = min(max(float(half - net[i]) / dy, 0.0), 1.0)
                return float(xs[i] + f * (xs[i2] - xs[i]))
            i = i2
        return None

    left = cross(j, -1)
    right = cross(j, 1)
    if left is None or right is None or right <= left:
        return None
    return FwhmResult(
        peak_nm=peak_x,
        peak_y=peak_y,
        base=base,
        half_y=base + half,
        half_h=half,
        left_nm=left,
        right_nm=right,
        fwhm_nm=right - left,
    )


@dataclass(frozen=True)
class AreaResult:
    """积分结果：net=带符号面积，gross=绝对面积，lo/hi=实际覆盖区间。"""

    net: float
    gross: float
    lo: float
    hi: float


def integrate_range(x: np.ndarray, y: np.ndarray, x1: float, x2: float) -> AreaResult | None:
    """把 [x1,x2] 内"曲线与横轴之间"的面积做梯形积分。

    与 v1 _integrate_spectrum 的数学完全一致：先把上下限归一化，再把区间
    夹到数据覆盖范围内；用**端点插值 + 去重**补上 x1/x2 处的值（只按掩码点
    做 np.trapz 会少掉两端的一小段，与 v1 不一致），最后梯形积分。
    区间与数据无重叠时返回 None。
    """
    x = np.asarray(x, dtype=float)
    y = np.asarray(y, dtype=float)
    if x.size < 2:
        return None
    lo, hi = (x1, x2) if x1 <= x2 else (x2, x1)
    lo = max(float(lo), float(x[0]))
    hi = min(float(hi), float(x[-1]))
    if hi <= lo:
        return None
    mask = (x >= lo) & (x <= hi)
    xs = np.concatenate(([lo], x[mask], [hi]))
    order = np.argsort(xs)
    xs = xs[order]
    ys = np.interp(xs, x, y)
    keep = np.concatenate(([True], np.diff(xs) > 0))
    xs, ys = xs[keep], ys[keep]
    if xs.size < 2:
        return None
    dx = np.diff(xs)
    net = float(np.sum(0.5 * (ys[1:] + ys[:-1]) * dx))
    gross = float(np.sum(0.5 * (np.abs(ys[1:]) + np.abs(ys[:-1])) * dx))
    return AreaResult(net=net, gross=gross, lo=float(lo), hi=float(hi))
