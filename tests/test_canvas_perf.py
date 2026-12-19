"""画布性能护栏与回归测试（全无头，root.withdraw()）。"""

from __future__ import annotations

import tkinter as tk
from types import SimpleNamespace

import numpy as np
import pytest
from matplotlib import ticker as mticker
from spectra.core.analysis import fwhm_in_range
from spectra.core.model import Spectrum
from spectra.ui.canvas import PlotCanvas
from spectra.ui.sidebar import SpectrumList
from spectra.ui.theme import apply_theme, get_palette


@pytest.fixture(scope="module")
def tk_env():
    """模块级共享 Tk 根窗口（避免 Windows Anaconda 反复创建/销毁 Tcl 解释器报 init.tcl）。"""
    try:
        root = tk.Tk()
    except tk.TclError:
        pytest.skip("没有可用的图形环境")
    root.withdraw()
    theme = apply_theme(root, get_palette("light"))
    yield root, theme
    try:
        root.destroy()
    except tk.TclError:
        pass


def _make_canvas(tk_env):
    root, theme = tk_env
    pc = PlotCanvas(root, theme)
    pc.fig.set_size_inches(11.0, 7.0, forward=False)
    return pc


def test_minor_locator_disabled_when_grid_off(tk_env):
    pc = _make_canvas(tk_env)
    try:
        wl = np.linspace(400.0, 800.0, 200)
        sp = Spectrum(name="s1", wl=wl, values=np.exp(-(((wl - 550.0) / 20.0) ** 2)))
        pc.set_spectra([sp], [sp.id], revision=1)
        pc.set_view("nm", False, False, None)
        assert isinstance(pc.ax.xaxis.get_minor_locator(), mticker.NullLocator)
        assert isinstance(pc.ax.yaxis.get_minor_locator(), mticker.NullLocator)

        # 开启网格后必须恢复次刻度定位器
        pc.set_view("nm", False, True, None)
        assert isinstance(pc.ax.xaxis.get_minor_locator(), mticker.AutoMinorLocator)
        assert isinstance(pc.ax.yaxis.get_minor_locator(), mticker.AutoMinorLocator)

        # 对数 Y 轴 + 网格开启 → LogLocator
        pc.set_view("nm", True, True, None)
        assert isinstance(pc.ax.yaxis.get_minor_locator(), mticker.LogLocator)
    finally:
        pc.destroy()


def test_two_tier_blit_cache_populated_and_updated_on_selection(tk_env):
    pc = _make_canvas(tk_env)
    try:
        wl = np.linspace(400.0, 800.0, 400)
        s1 = Spectrum(name="s1", wl=wl, values=np.exp(-(((wl - 520.0) / 20.0) ** 2)))
        s2 = Spectrum(name="s2", wl=wl, values=np.exp(-(((wl - 600.0) / 20.0) ** 2)))
        pc.set_spectra([s1, s2], [s1.id], revision=1)
        pc.autoscale()
        fwhm = fwhm_in_range(s1.wl, s1.values, 450.0, 620.0)
        assert fwhm is not None
        pc.set_marks(None, [{"rows": [fwhm]}])
        pc.canvas.draw()

        assert pc._bg is not None
        assert pc._stable_bg is not None
        assert pc._stable_bg is not pc._bg  # 存在选中线 / FWHM 叠加层，应生成独立缓存

        old_stable = pc._stable_bg
        pc.set_selected([s1.id, s2.id], redraw=True)
        assert pc._bg is not None
        assert pc._stable_bg is not None
        assert pc._stable_bg is not old_stable  # 选中变化后立即刷新 _stable_bg
    finally:
        pc.destroy()


def test_resize_debounce_skips_duplicate_sizes_and_flushes_once(tk_env):
    pc = _make_canvas(tk_env)
    try:
        calls = []
        pc._orig_canvas_resize = lambda ev: calls.append((ev.width, ev.height))
        pc._on_canvas_tk_resize(SimpleNamespace(width=800, height=500))
        pc._on_canvas_tk_resize(SimpleNamespace(width=820, height=510))
        pc._on_canvas_tk_resize(SimpleNamespace(width=840, height=520))
        assert calls == []  # 防抖期间不执行全量 resize

        pc._flush_resize()
        assert calls == [(840, 520)]

        # 相同尺寸再次触发应直接跳过
        pc._on_canvas_tk_resize(SimpleNamespace(width=840, height=520))
        assert pc._resize_apply_job is None
    finally:
        pc.destroy()


def test_scroll_zoom_updates_limits_and_settles(tk_env):
    pc = _make_canvas(tk_env)
    try:
        wl = np.linspace(400.0, 800.0, 400)
        sp = Spectrum(name="s1", wl=wl, values=np.exp(-(((wl - 560.0) / 20.0) ** 2)))
        pc.set_spectra([sp], [sp.id], revision=1)
        pc.autoscale()
        pc.canvas.draw()
        x0, x1 = pc.ax.get_xlim()
        ev = SimpleNamespace(
            inaxes=pc.ax,
            step=1,
            xdata=560.0,
            ydata=0.5,
            key="",
        )
        pc._on_scroll(ev)
        nx0, nx1 = pc.ax.get_xlim()
        assert (nx1 - nx0) < (x1 - x0)
        assert pc._view_locked is True
        assert pc._scrolling is True

        pc._finish_scroll_zoom()
        assert pc._scrolling is False
    finally:
        pc.destroy()


def test_spectrum_list_skips_full_redraw_on_height_only_resize(tk_env):
    root, theme = tk_env
    lst = SpectrumList(
        root,
        theme,
        on_selection=lambda *_: None,
        on_visibility=lambda *_: None,
        on_rename=lambda *_: None,
    )
    try:
        redraws = []
        orig_redraw = lst._redraw
        lst._redraw = lambda: (redraws.append(1), orig_redraw())

        lst._on_configure(SimpleNamespace(width=280, height=300))
        lst._flush_cfg_redraw()
        assert len(redraws) == 1

        # 仅高度变化（宽度不变）不应触发整表 _redraw
        lst._on_configure(SimpleNamespace(width=280, height=520))
        assert lst._cfg_redraw_job is None
        assert len(redraws) == 1

        # 尺寸完全不变同样跳过
        lst._on_configure(SimpleNamespace(width=280, height=520))
        assert lst._cfg_redraw_job is None
        assert len(redraws) == 1
    finally:
        lst.destroy()
