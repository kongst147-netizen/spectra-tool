"""第一激子峰多算法（方案 1 / 方案 2 / 经典）、本地记忆与下拉按钮测试。"""

from __future__ import annotations

import tkinter as tk

import numpy as np
from spectra.config import AppConfig
from spectra.core.analysis import (
    FIRST_PEAK_METHOD_D2_MULTISCALE,
    FIRST_PEAK_METHOD_D2_RED_EDGE_FIT,
    FIRST_PEAK_METHOD_LEGACY,
    FirstPeak,
    _gauss_derivs,
    detect_first_exciton_peak,
)
from spectra.ui.controller import AppController
from spectra.ui.sidebar import ProcessingPanel
from spectra.ui.theme import apply_theme, get_palette


def _gauss(x, center, sigma, amp=1.0):
    return amp * np.exp(-0.5 * ((x - center) / sigma) ** 2)


def _write_two_col(path, wl, values) -> None:
    lines = ["Wavelength (nm)\tSignal"]
    for x, y in zip(wl, values):
        lines.append(f"{x:.4f}\t{y:.8f}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def test_gauss_derivs_sign_and_magnitude():
    E = np.linspace(1.5, 3.5, 1001)
    dE = float(E[1] - E[0])
    # 线性函数 y = E：内部区域 d1 应严格接近 +1.0
    _ys, d1, nd2, _l2 = _gauss_derivs(E, dE, 0.04)
    assert np.allclose(d1[150:-150], 1.0, atol=1e-3)
    assert np.allclose(nd2[150:-150], 0.0, atol=1e-3)

    # 下开口抛物线 y = -0.5*(E-2.5)²：二阶导 -1，故 -d² 应严格接近 +1.0
    y2 = -0.5 * (E - 2.5) ** 2
    _ys2, d1_2, nd2_2, _l2_2 = _gauss_derivs(y2, dE, 0.04)
    assert np.allclose(nd2_2[150:-150], 1.0, atol=1e-2)
    assert abs(float(d1_2[500])) < 1e-2


def test_isolated_weak_first_peak_all_methods():
    wl = np.arange(400.0, 720.0 + 0.5, 0.5)
    y = _gauss(wl, 550.0, 10.0, 0.5) + _gauss(wl, 450.0, 10.0, 3.0)
    for method in (
        FIRST_PEAK_METHOD_LEGACY,
        FIRST_PEAK_METHOD_D2_MULTISCALE,
        FIRST_PEAK_METHOD_D2_RED_EDGE_FIT,
    ):
        det = detect_first_exciton_peak(wl, y, method=method)
        assert isinstance(det, FirstPeak), method
        assert abs(det.peak_nm - 550.0) < 2.5, (method, det)
        assert abs(det.ref_value - 0.5) < 0.05, (method, det)


def test_weak_shoulder_on_steep_background_schemes_1_and_2():
    wl = np.arange(380.0, 750.0 + 0.5, 0.5)
    E = 1240.0 / wl
    # 强陡峭带间背景 + 弱肩峰（E0 ≈ 2.214 eV <=> 560 nm）
    # 背景足够陡，使原谱在 560 nm 附近完全没有局部极大值
    bg = 0.02 + 2.5 / (1.0 + np.exp(-(E - 2.40) / 0.14))
    shoulder = 0.16 * np.exp(-0.5 * ((E - (1240.0 / 560.0)) / 0.055) ** 2)
    y = bg + shoulder
    # 确认原谱在 540..580 nm 确实单调无局部极大
    mask = (wl >= 540.0) & (wl <= 580.0)
    assert np.all(np.diff(y[mask]) <= 0.0)

    d1 = detect_first_exciton_peak(wl, y, method=FIRST_PEAK_METHOD_D2_MULTISCALE)
    d2 = detect_first_exciton_peak(wl, y, method=FIRST_PEAK_METHOD_D2_RED_EDGE_FIT)
    assert d1 is not None
    assert d2 is not None
    assert abs(d1.peak_nm - 560.0) < 10.0, d1
    assert abs(d2.peak_nm - 560.0) < 8.0, d2


def test_800nm_jump_immunity_and_noisy_tail():
    rng = np.random.default_rng(42)
    wl = np.arange(420.0, 950.0 + 1.0, 1.0)
    y = 0.05 + _gauss(wl, 580.0, 12.0, 0.8) + _gauss(wl, 470.0, 14.0, 2.0)
    y = y + rng.normal(0.0, 0.008, size=y.size)
    # 注入未矫正的 800nm 突跃（<=799nm 整体抬高 0.25）
    y[wl <= 799.0] += 0.25

    for method in (FIRST_PEAK_METHOD_D2_MULTISCALE, FIRST_PEAK_METHOD_D2_RED_EDGE_FIT):
        det = detect_first_exciton_peak(wl, y, method=method)
        assert det is not None, method
        assert abs(det.peak_nm - 580.0) < 4.0, (method, det)


def test_broad_nir_peak_with_noisy_tail():
    rng = np.random.default_rng(7)
    wl = np.arange(650.0, 1150.0 + 1.0, 1.0)
    y = 0.02 + _gauss(wl, 920.0, 28.0, 0.7) + _gauss(wl, 750.0, 32.0, 1.8)
    y = y + rng.normal(0.0, 0.006, size=y.size)

    for method in (FIRST_PEAK_METHOD_D2_MULTISCALE, FIRST_PEAK_METHOD_D2_RED_EDGE_FIT):
        det = detect_first_exciton_peak(wl, y, method=method)
        assert det is not None, method
        assert abs(det.peak_nm - 920.0) < 8.0, (method, det)


def test_degenerate_inputs_return_none():
    x_short = np.arange(10.0)
    x_flat = np.linspace(400.0, 800.0, 200)
    for method in (
        FIRST_PEAK_METHOD_LEGACY,
        FIRST_PEAK_METHOD_D2_MULTISCALE,
        FIRST_PEAK_METHOD_D2_RED_EDGE_FIT,
    ):
        assert detect_first_exciton_peak(x_short, np.ones(10), method=method) is None
        assert detect_first_exciton_peak(x_flat, np.ones_like(x_flat), method=method) is None


def test_config_persists_first_peak_method(tmp_path):
    cfg_path = tmp_path / "config.json"
    cfg = AppConfig(first_peak_method=FIRST_PEAK_METHOD_D2_RED_EDGE_FIT)
    cfg.save_config(cfg_path)
    loaded = AppConfig.load(cfg_path)
    assert loaded.first_peak_method == FIRST_PEAK_METHOD_D2_RED_EDGE_FIT

    # 非法值自动回退默认 d2_multiscale
    cfg_path.write_text('{"first_peak_method": "bad_algo"}', encoding="utf-8")
    assert AppConfig.load(cfg_path).first_peak_method == FIRST_PEAK_METHOD_D2_MULTISCALE


def test_controller_persists_and_replays_first_peak_method(tmp_path):
    wl = np.arange(400.0, 800.0 + 1.0, 1.0)
    y = 0.05 + _gauss(wl, 560.0, 12.0, 0.9) + _gauss(wl, 460.0, 15.0, 1.8)
    data_path = tmp_path / "qd.txt"
    _write_two_col(data_path, wl, y)

    cfg = AppConfig()
    # 避免测试污染真实用户 config.json
    saved = []
    cfg.save_config = lambda: saved.append(cfg.first_peak_method)
    ctrl = AppController(cfg)
    ctrl.open_paths([str(data_path)])
    ctrl.select_all()

    ctrl.set_first_peak_method(FIRST_PEAK_METHOD_D2_RED_EDGE_FIT)
    assert saved == [FIRST_PEAK_METHOD_D2_RED_EDGE_FIT]
    assert ctrl.apply_first_peak()
    last = ctrl.undo_stack[-1]
    assert last.result.params.get("method") == FIRST_PEAK_METHOD_D2_RED_EDGE_FIT

    pipe_path = tmp_path / "qd_pipeline.json"
    assert ctrl.export_pipeline(str(pipe_path))
    report = ctrl.replay_log(str(pipe_path), cross_check=False)
    assert "1 / 1 步通过校验" in report or "1 / 1 steps passed validation" in report


def test_processing_panel_split_dropdown_light_and_dark():
    root = tk.Tk()
    root.withdraw()
    try:
        for pal_name in ("light", "dark"):
            theme = apply_theme(root, get_palette(pal_name))
            state = {"method": FIRST_PEAK_METHOD_D2_MULTISCALE}
            panel = ProcessingPanel(
                root,
                theme,
                callbacks={
                    "first_peak": lambda: None,
                    "get_first_peak_method": lambda st=state: st["method"],
                    "set_first_peak_method": lambda m, st=state: st.__setitem__("method", m),
                },
            )
            try:
                panel.pack(fill="both", expand=True)
                assert panel._first_peak_drop is not None
                panel._select_first_peak_method(FIRST_PEAK_METHOD_D2_RED_EDGE_FIT)
                assert state["method"] == FIRST_PEAK_METHOD_D2_RED_EDGE_FIT
            finally:
                panel.destroy()
    finally:
        root.destroy()
