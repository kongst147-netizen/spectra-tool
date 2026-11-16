"""峰识别、半高全宽与积分的解析值和边界条件。"""

import math
from dataclasses import fields

import numpy as np
import pytest
from spectra.core.analysis import (
    AreaResult,
    FirstPeak,
    FwhmResult,
    detect_first_exciton_peak,
    fwhm_in_range,
    integrate_range,
)

FWHM_FACTOR = 2.0 * math.sqrt(2.0 * math.log(2.0))


def gauss(x, center, sigma, amp=1.0, offset=0.0):
    x = np.asarray(x, dtype=float)
    return offset + amp * np.exp(-0.5 * ((x - center) / sigma) ** 2)


# ---------------------------------------------------------------- 数据结构
def test_result_dataclass_fields():
    # 字段名必须与 v1 返回 dict 的键一一对应（UI 直接按名字取，漏字段会崩）
    assert [f.name for f in fields(FirstPeak)] == ["peak_nm", "ref_value", "snr"]
    assert [f.name for f in fields(FwhmResult)] == [
        "peak_nm",
        "peak_y",
        "base",
        "half_y",
        "half_h",
        "left_nm",
        "right_nm",
        "fwhm_nm",
    ]
    assert [f.name for f in fields(AreaResult)] == ["net", "gross", "lo", "hi"]


# ---------------------------------------------------------------- FWHM
def test_fwhm_matches_analytic_gaussian():
    x = np.arange(400.0, 500.0 + 0.25, 0.25)
    y = gauss(x, 450.0, 5.0)
    r = fwhm_in_range(x, y, 430.0, 470.0)
    assert isinstance(r, FwhmResult)
    assert r.peak_nm == pytest.approx(450.0, abs=1e-9)
    assert r.peak_y == pytest.approx(1.0, rel=1e-12)
    assert abs(r.base) < 1e-6
    assert r.half_h == pytest.approx(0.5, rel=1e-6)
    assert r.half_y == pytest.approx(0.5, rel=1e-6)
    assert r.left_nm < 450.0 < r.right_nm
    assert r.fwhm_nm == pytest.approx(5.0 * FWHM_FACTOR, rel=1e-3)


def test_fwhm_with_constant_background():
    x = np.arange(400.0, 500.0 + 0.25, 0.25)
    y = gauss(x, 450.0, 5.0, offset=0.2)
    r = fwhm_in_range(x, y, 430.0, 470.0)
    assert r.base == pytest.approx(0.2, abs=1e-6)
    assert r.peak_y == pytest.approx(1.2, rel=1e-12)
    assert r.half_y == pytest.approx(0.7, rel=1e-6)
    # 基线抬高不改变宽度
    assert r.fwhm_nm == pytest.approx(5.0 * FWHM_FACTOR, rel=1e-3)


def test_fwhm_returns_none_when_not_measurable():
    x = np.arange(400.0, 500.0, 0.25)
    y = gauss(x, 450.0, 5.0)
    assert fwhm_in_range(x, y, 449.0, 450.0) is None  # 区间点太少
    assert fwhm_in_range(x, np.ones_like(x), 430.0, 470.0) is None  # 无峰
    assert fwhm_in_range(np.array([]), np.array([]), 1.0, 2.0) is None


# ---------------------------------------------------------------- 首峰识别
def test_detect_first_peak_scans_from_long_wavelength():
    x = np.arange(400.0, 700.0 + 0.5, 0.5)
    # 长波 550nm 处是弱峰、短波 450nm 处是强峰；按 v1 策略应报 550nm
    y = gauss(x, 550.0, 10.0, 0.5) + gauss(x, 450.0, 10.0, 3.0)
    det = detect_first_exciton_peak(x, y)
    assert isinstance(det, FirstPeak)
    assert det.peak_nm == pytest.approx(550.0, abs=1.0)
    assert det.ref_value == pytest.approx(0.5, abs=0.02)
    assert det.snr > 0


def test_detect_first_peak_robust_to_noise():
    x = np.arange(400.0, 700.0 + 0.5, 0.5)
    rng = np.random.default_rng(0)
    y = gauss(x, 560.0, 12.0, 0.6) + gauss(x, 460.0, 10.0, 2.0)
    y = y + rng.normal(0.0, 0.01, size=y.size)
    det = detect_first_exciton_peak(x, y)
    assert det is not None
    assert det.peak_nm == pytest.approx(560.0, abs=2.0)


def test_detect_first_peak_returns_none_for_degenerate_data():
    assert detect_first_exciton_peak(np.arange(10.0), np.ones(10)) is None  # 点数不足
    x = np.arange(0.0, 20.0)
    assert detect_first_exciton_peak(x, np.ones_like(x)) is None  # 无起伏
    assert detect_first_exciton_peak(np.array([1.0]), np.array([1.0])) is None


# ---------------------------------------------------------------- 积分
def test_integrate_range_exact_small_array():
    x = np.array([0.0, 1.0, 2.0, 3.0])
    y = np.array([1.0, 3.0, 5.0, 7.0])
    r = integrate_range(x, y, 0.0, 3.0)
    assert r.net == 12.0  # (1+3)/2 + (3+5)/2 + (5+7)/2
    assert r.gross == 12.0
    assert r.lo == 0.0 and r.hi == 3.0


def test_integrate_range_interpolates_endpoints():
    x = np.array([0.0, 1.0, 2.0, 3.0])
    y = np.array([0.0, 10.0, 20.0, 30.0])
    r = integrate_range(x, y, 0.5, 2.5)
    # 端点插值后：[5,10,20,25] → 3.75 + 15 + 11.25 = 30
    assert r.net == 30.0
    assert r.lo == 0.5 and r.hi == 2.5


def test_integrate_range_swaps_bounds_and_clips():
    x = np.array([0.0, 1.0, 2.0, 3.0])
    y = np.array([0.0, 10.0, 20.0, 30.0])
    r = integrate_range(x, y, 2.5, 0.5)  # 上下限颠倒
    assert r.net == 30.0 and r.lo == 0.5 and r.hi == 2.5
    clipped = integrate_range(x, y, -5.0, 10.0)  # 超出数据范围 → 夹到 [0,3]
    assert clipped.lo == 0.0 and clipped.hi == 3.0


def test_integrate_range_signed_vs_absolute():
    x = np.array([0.0, 1.0])
    y = np.array([1.0, -1.0])
    r = integrate_range(x, y, 0.0, 1.0)
    assert r.net == 0.0  # 带符号面积抵消
    assert r.gross == 1.0  # 几何面积


def test_integrate_range_returns_none_without_overlap():
    x = np.arange(400.0, 500.0, 0.5)
    y = gauss(x, 450.0, 5.0)
    assert integrate_range(x, y, 600.0, 700.0) is None
    assert integrate_range(x, y, 450.0, 450.0) is None
    assert integrate_range(np.array([1.0]), np.array([1.0]), 0.0, 2.0) is None


def test_integrate_gaussian_matches_analytic_area():
    x = np.arange(400.0, 500.0 + 0.25, 0.25)
    y = gauss(x, 450.0, 5.0)
    r = integrate_range(x, y, 400.0, 500.0)
    analytic = 5.0 * math.sqrt(2.0 * math.pi)  # A*sigma*sqrt(2π) = 12.533...
    assert r.net == pytest.approx(analytic, rel=2e-4)
    assert r.gross == pytest.approx(analytic, rel=2e-4)
