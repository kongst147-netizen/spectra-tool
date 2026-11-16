"""性能基准：100 条 × 8000 点数据下的核心路径耗时。

不跑 GUI（CI 无显示环境），只量"数据规模相关"的部分：
  - 5 种变换在 ~80 万点上的耗时
  - 显示抽稀（若 canvas_style.decimate 可用）的耗时与输出规模
  - nm→eV 坐标换算（每次重绘都会用到）
预算给得比较宽松，目的是防止 O(n²) 之类的回归，而不是卡死 CI。
"""

import time

import numpy as np
import pytest
from spectra.core import operations
from spectra.core.model import Spectrum, XMode

N_SPECTRA = 100
N_POINTS = 8000
BUDGET_S = 4.0


def _make():
    x = np.linspace(300.0, 800.0, N_POINTS)
    out = []
    for i in range(N_SPECTRA):
        y = np.exp(-0.5 * ((x - (520 + i)) / 18.0) ** 2) + 1e-3 * i
        out.append(Spectrum(name="s%d" % i, wl=x.copy(), values=y))
    return out


def test_transforms_scale_linearly():
    spectra = _make()
    t0 = time.perf_counter()
    for sp in spectra:
        sp.values = operations.apply_normalize(sp.wl, sp.values, 520.0)
        sp.values = operations.apply_scale(sp.wl, sp.values, 1.5)
        sp.values = operations.apply_offset(sp.wl, sp.values, 0.01)
        sp.values = operations.apply_baseline(sp.wl, sp.values, 800.0)
        sp.values = operations.apply_jump_fix(sp.wl, sp.values, 800.0)
    elapsed = time.perf_counter() - t0
    assert elapsed < BUDGET_S, "5 种变换在 %d×%d 上耗时 %.2fs" % (N_SPECTRA, N_POINTS, elapsed)


def test_display_xy_ev():
    spectra = _make()
    t0 = time.perf_counter()
    for sp in spectra:
        x, y = sp.display_xy(XMode.EV)
        assert x.size == N_POINTS
    elapsed = time.perf_counter() - t0
    assert elapsed < BUDGET_S


def test_decimate_keeps_size_and_peaks():
    decimate = pytest.importorskip(
        "spectra.ui.canvas_style", reason="canvas_style 尚未提供 decimate"
    )
    fn = getattr(decimate, "decimate", None)
    if fn is None:
        pytest.skip("canvas_style.decimate 不存在")

    x = np.linspace(300.0, 800.0, N_POINTS)
    # 一个很窄的尖峰：抽稀必须保留极值，否则峰会被"抹平"
    y = np.exp(-0.5 * ((x - 555.0) / 0.8) ** 2)
    target = 1600
    t0 = time.perf_counter()
    for _ in range(N_SPECTRA):
        dx, dy = fn(x, y, target)
    elapsed = time.perf_counter() - t0
    assert elapsed < BUDGET_S, "抽稀 100×%d 耗时 %.2fs" % (N_POINTS, elapsed)
    assert len(dx) <= target * 2 + 4
    # 注意：np.linspace(300, 800, 8000) 不含 x==555，峰顶采样值 < 1.0，
    # 所以正确断言是"与输入极值相同"（抽稀不能丢极值），而不是恒等于 1.0。
    assert np.max(dy) == pytest.approx(np.max(y), abs=1e-12), "抽稀丢了尖峰极值"
    assert np.all(np.diff(dx) > 0), "抽稀结果必须保持 x 升序"
