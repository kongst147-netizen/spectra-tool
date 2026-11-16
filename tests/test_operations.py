"""纯数值变换的手算结果和边界条件。"""

import numpy as np
import pytest
from spectra.core.operations import (
    apply_baseline,
    apply_jump_fix,
    apply_normalize,
    apply_offset,
    apply_scale,
    apply_smooth,
    differentiate,
    value_at,
)

X = np.array([100.0, 200.0, 300.0, 400.0])
Y = np.array([1.0, 2.0, 3.0, 4.0])


# ---------------------------------------------------------------- value_at
def test_value_at_interpolates():
    assert value_at(X, Y, 150.0) == 1.5
    assert value_at(X, Y, 250.0) == 2.5
    # 区间外按 np.interp 规则取端点值（v1 同样行为）
    assert value_at(X, Y, 0.0) == 1.0
    assert value_at(X, Y, 999.0) == 4.0


def test_value_at_empty_and_single():
    assert value_at(np.array([]), np.array([]), 500.0) == 0.0
    assert value_at(np.array([500.0]), np.array([2.5]), 400.0) == 2.5


# ---------------------------------------------------------------- normalize
def test_apply_normalize_hand_computed():
    out = apply_normalize(X, Y, 200.0)  # 参考值 2.0
    assert np.array_equal(out, np.array([0.5, 1.0, 1.5, 2.0]))


def test_apply_normalize_zero_reference_returns_unchanged_copy():
    y = np.array([-1.0, 0.0, 1.0, 2.0])
    out = apply_normalize(X, y, 200.0)  # 参考值 0 → 跳过变换
    assert np.array_equal(out, y)
    assert out is not y  # 返回新数组，调用方可安全就地改


def test_operations_do_not_modify_inputs():
    y0 = Y.copy()
    x0 = X.copy()
    apply_normalize(X, Y, 200.0)
    apply_scale(X, Y, 3.0)
    apply_baseline(X, Y, 250.0)
    apply_offset(X, Y, 0.5)
    apply_jump_fix(X, Y, 800.0)
    assert np.array_equal(X, x0)
    assert np.array_equal(Y, y0)


# ---------------------------------------------------------------- scale / baseline / offset
def test_apply_scale_hand_computed():
    assert np.array_equal(apply_scale(X, Y, 2.5), np.array([2.5, 5.0, 7.5, 10.0]))
    assert np.array_equal(apply_scale(X, Y, 0.0), np.zeros(4))


def test_apply_baseline_hand_computed():
    out = apply_baseline(X, Y, 250.0)  # 250 处插值 = 2.5
    assert np.allclose(out, np.array([-1.5, -0.5, 0.5, 1.5]), rtol=0, atol=1e-15)


def test_apply_offset_hand_computed():
    out = apply_offset(X, Y, 0.15)
    assert np.array_equal(out, Y + 0.15)  # 同一运算，结果应逐位相同
    assert np.array_equal(apply_offset(X, Y, -1.0), np.array([0.0, 1.0, 2.0, 3.0]))


# ---------------------------------------------------------------- 800nm 突跃
def _jump_data():
    x = np.arange(300.0, 801.0)  # 300..800，步长 1
    y = 0.5 + 0.001 * (x - 300.0)
    y[x >= 800.0] += 2.0  # 800nm 处向上突跃 2.0
    return x, y


def test_apply_jump_fix_hand_computed():
    x, y = _jump_data()
    y0, x0 = y.copy(), x.copy()
    out = apply_jump_fix(x, y)
    # 独立手算：offset = value(799) - value(800)
    offset = (0.5 + 0.001 * 499.0) - (0.5 + 0.001 * 500.0 + 2.0)
    expected = y.copy()
    expected[x <= 799.0] -= offset
    assert np.array_equal(out, expected)
    assert out is not y
    assert np.array_equal(y, y0) and np.array_equal(x, x0)


def test_apply_jump_fix_no_coverage_returns_copy():
    x = np.arange(300.0, 701.0)
    y = np.linspace(0.0, 1.0, x.size)
    out = apply_jump_fix(x, y)
    assert np.array_equal(out, y)
    assert out is not y


def test_apply_jump_fix_empty():
    out = apply_jump_fix(np.array([]), np.array([]))
    assert out.size == 0


@pytest.mark.parametrize("method", ["local_polynomial", "finite_difference"])
def test_differentiate_on_an_irregular_grid(method):
    offsets = np.array([0, 0.5, 1.4, 2, 3.7, 4, 5.8, 6, 7.4, 8.5, 10])
    wl = 500 + offsets
    y = 5 + 2 * offsets - 3 * offsets**2
    first, second = differentiate(wl, y, method, window=7)
    np.testing.assert_allclose(first, 2 - 6 * offsets, atol=1e-10)
    np.testing.assert_allclose(second, -6, atol=1e-10)


def test_local_polynomial_recovers_cubic_at_both_edges():
    offsets = np.linspace(-4.0, 4.0, 17)
    y = offsets**3 + 3 * offsets
    first, second = differentiate(450 + offsets, y)
    np.testing.assert_allclose(first, 3 * offsets**2 + 3, atol=1e-10)
    np.testing.assert_allclose(second, 6 * offsets, atol=1e-10)


@pytest.mark.parametrize(
    "wl,method,window,message",
    [
        ([1, 1, 2], "finite_difference", 3, "duplicates"),
        ([1, 2], "finite_difference", 3, "at least 3"),
        (range(7), "local_polynomial", 8, "odd integer"),
        (range(7), "local_polynomial", 9, "available points"),
    ],
)
def test_differentiate_rejects_invalid_grids_and_windows(wl, method, window, message):
    with pytest.raises(ValueError, match=message):
        differentiate(wl, np.ones(len(wl)), method, window)


def test_smooth_local_polynomial_preserves_cubic_on_irregular_grid():
    offsets = np.array([0, 0.5, 1.4, 2, 3.7, 4, 5.8, 6, 7.4])
    y = 5 + offsets - 2 * offsets**2 + offsets**3
    np.testing.assert_allclose(apply_smooth(450 + offsets, y, window=7), y, atol=1e-10)


@pytest.mark.parametrize(
    "method,expected",
    [
        ("moving_average", [2 / 3, 3, 10 / 3, 11 / 3, 4 / 3]),
        ("median", [1, 1, 1, 2, 1]),
    ],
)
def test_smooth_rolling_filters_use_centered_windows(method, expected):
    y = np.array([0, 1, 8, 1, 2])
    np.testing.assert_allclose(apply_smooth(np.arange(5), y, method, 3), expected)
    np.testing.assert_array_equal(y, [0, 1, 8, 1, 2])


@pytest.mark.parametrize(
    "window,degree,message",
    [(4, 2, "odd integer"), (7, 2, "available points"), (5, 4, "at least two more")],
)
def test_smooth_rejects_invalid_windows(window, degree, message):
    with pytest.raises(ValueError, match=message):
        apply_smooth(np.arange(5), np.ones(5), window=window, degree=degree)
