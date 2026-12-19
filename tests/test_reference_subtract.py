"""参比背景扣除（operations + command + controller + repro）单元测试。"""

from __future__ import annotations

import subprocess
import sys

import numpy as np
from spectra.config import AppConfig
from spectra.core.commands import SubtractReference
from spectra.core.io import load_spectra
from spectra.core.model import Spectrum
from spectra.core.operations import apply_reference_subtract
from spectra.core.repro import build_repro_script, validate_repro
from spectra.ui.controller import AppController


def _write_two_col(path, wl, values) -> None:
    lines = ["Wavelength (nm)\tSignal"]
    for x, y in zip(wl, values):
        lines.append(f"{x:.6f}\t{y:.8f}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def test_apply_reference_subtract_matching_and_interpolated():
    wl = np.array([400.0, 500.0, 600.0, 700.0])
    sig = np.array([2.0, 5.0, 4.0, 1.0])
    ref = np.array([0.5, 1.0, 0.5, 0.2])
    out = apply_reference_subtract(wl, sig, wl, ref, scale=1.0)
    assert np.allclose(out, np.array([1.5, 4.0, 3.5, 0.8]))

    # 非对齐网格 + 降序参比 X + scale 系数
    ref_x = np.array([700.0, 500.0, 400.0])
    ref_y = np.array([0.2, 1.0, 0.5])
    out2 = apply_reference_subtract(wl, sig, ref_x, ref_y, scale=2.0)
    expected_interp = np.interp(wl, [400.0, 500.0, 700.0], [0.5, 1.0, 0.2])
    assert np.allclose(out2, sig - 2.0 * expected_interp)


def test_subtract_reference_command_skips_self_and_undo():
    wl = np.linspace(400.0, 800.0, 5)
    sample = Spectrum(name="sample", wl=wl, values=np.array([2.0, 3.0, 4.0, 2.0, 1.0]), path="a")
    blank = Spectrum(name="blank", wl=wl, values=np.array([0.2, 0.3, 0.4, 0.2, 0.1]), path="b")
    cmd = SubtractReference(
        reference_name="blank",
        reference_path="b",
        scale=1.0,
        ref_wl=tuple(float(v) for v in wl),
        ref_values=tuple(float(v) for v in blank.values),
    )
    snap = cmd.snapshot([sample, blank])
    orig_sample = sample.values.copy()
    orig_blank = blank.values.copy()

    res = cmd.apply([sample, blank])
    assert res.changed == [sample.id]
    assert np.allclose(sample.values, orig_sample - orig_blank)
    assert np.allclose(blank.values, orig_blank)

    cmd.undo([sample, blank], res, snap)
    assert np.allclose(sample.values, orig_sample)


def test_controller_reference_subtract_and_repro_script(tmp_path):
    wl = np.linspace(400.0, 800.0, 41)
    blank_y = 0.05 + 0.02 * np.exp(-(((wl - 450.0) / 40.0) ** 2))
    sample_y = blank_y + 0.8 * np.exp(-(((wl - 560.0) / 25.0) ** 2))

    sample_path = tmp_path / "sample.txt"
    blank_path = tmp_path / "blank.txt"
    _write_two_col(sample_path, wl, sample_y)
    _write_two_col(blank_path, wl, blank_y)

    ctrl = AppController(AppConfig())
    ctrl.open_paths([str(sample_path), str(blank_path)])
    ctrl.select_all()

    # 按已加载名称扣除（自动排除 blank 自身）
    assert ctrl.apply_reference_subtract("blank", scale=1.0)
    sp = next(s for s in ctrl.state.spectra if s.name == "sample")
    bl = next(s for s in ctrl.state.spectra if s.name == "blank")
    assert np.allclose(sp.values, sample_y - blank_y, atol=1e-6)
    assert np.allclose(bl.values, blank_y, atol=1e-6)

    # 撤销后再按外部文件路径扣除
    assert ctrl.undo()
    ctrl.set_selection([sp.id])
    assert ctrl.apply_reference_subtract(str(blank_path), scale=1.0)
    assert np.allclose(sp.values, sample_y - blank_y, atol=1e-6)

    # 生成自包含复现脚本并子进程对拍
    plan = ctrl.build_repro_plan()
    script_path = tmp_path / "repro.py"
    script_path.write_text(build_repro_script(plan, source_note="test"), encoding="utf-8")
    proc = subprocess.run(
        [sys.executable, str(script_path)],
        cwd=str(tmp_path),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=60,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr

    replayed_series = load_spectra(str(tmp_path / "reproduced" / "sample.txt"))
    assert replayed_series
    rows = validate_repro(
        {"sample": (sp.wl, sp.values)},
        {"sample": (replayed_series[0].wl, replayed_series[0].values)},
    )
    assert rows[0]["ok"], rows
