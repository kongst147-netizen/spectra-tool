"""命令模式测试：数值与 v1 一致、undo 用快照恢复、action 名精确、复现步骤结构。"""

import numpy as np
import pytest
from spectra.core import operations as ops
from spectra.core.analysis import detect_first_exciton_peak
from spectra.core.commands import (
    FirstPeakNormalize,
    FixJump800,
    NormalizeByWavelength,
    OffsetBy,
    ScaleByFactor,
    SubtractBaseline,
)
from spectra.core.model import Spectrum


def make_spectrum(x=None, y=None, name="s", path=None):
    if x is None:
        x = np.array([400.0, 500.0, 600.0])
    if y is None:
        y = np.array([1.0, 2.0, 4.0])
    return Spectrum(
        name=name, wl=np.asarray(x, dtype=float), values=np.asarray(y, dtype=float), path=path
    )


def test_action_names_match_v1():
    # 这些中文名同时进日志与复现脚本，必须与 v1 日志字符串完全一致
    assert NormalizeByWavelength(500.0).action == "按波长归一化"
    assert ScaleByFactor(2.0).action == "按波长缩放"
    assert SubtractBaseline(500.0).action == "扣基线"
    assert OffsetBy(0.5).action == "上下平移"
    assert FixJump800().action == "800nm 突跃矫正"
    assert FirstPeakNormalize().action == "按第一激子峰归一化"


def test_normalize_apply_and_undo():
    sp = make_spectrum()
    cmd = NormalizeByWavelength(500.0)
    snap = cmd.snapshot([sp])
    res = cmd.apply([sp])
    assert res.changed == [sp.id]
    assert np.array_equal(sp.values, np.array([0.5, 1.0, 2.0]))
    assert res.per_spectrum["refs"] == {"s": 2.0}
    assert cmd.detail(res) == "以 500.0000 nm 处强度为 1"
    cmd.undo([sp], res, snap)
    assert np.array_equal(sp.values, np.array([1.0, 2.0, 4.0]))


def test_normalize_skips_zero_reference():
    sp = make_spectrum(y=np.array([0.0, 0.0, 0.0]))
    res = NormalizeByWavelength(500.0).apply([sp])
    assert res.changed == []
    assert np.array_equal(sp.values, np.zeros(3))


def test_scale_baseline_offset_match_operations():
    sp = make_spectrum()
    expected = ops.apply_scale(sp.wl, sp.values, 2.5)
    res = ScaleByFactor(2.5).apply([sp])
    assert res.changed == [sp.id]
    assert np.array_equal(sp.values, expected)
    assert res.params == {"factor": 2.5}

    sp = make_spectrum()
    expected = ops.apply_baseline(sp.wl, sp.values, 500.0)
    res = SubtractBaseline(500.0).apply([sp])
    assert np.array_equal(sp.values, expected)
    assert res.per_spectrum["bases"] == {"s": 2.0}

    sp = make_spectrum()
    expected = ops.apply_offset(sp.wl, sp.values, -0.25)
    res = OffsetBy(-0.25).apply([sp])
    assert np.array_equal(sp.values, expected)
    assert res.params == {"delta": -0.25}


def _jump_spectrum():
    x = np.arange(300.0, 801.0)
    y = 0.5 + 0.001 * (x - 300.0)
    y[x >= 800.0] += 2.0
    return make_spectrum(x, y), x, y


def test_fix_jump800_applies_and_reports_offsets():
    sp, x, y = _jump_spectrum()
    cmd = FixJump800()
    snap = cmd.snapshot([sp])
    res = cmd.apply([sp])
    assert res.changed == [sp.id]
    assert res.params == {"fixed": 1, "skipped": 0}
    assert np.array_equal(sp.values, ops.apply_jump_fix(x, y))
    expected_offset = (0.5 + 0.001 * 499.0) - (0.5 + 0.001 * 500.0 + 2.0)
    assert res.per_spectrum["offsets"]["s"] == pytest.approx(expected_offset)
    assert "已矫正 800nm 突跃：1 条光谱" in cmd.detail(res)
    cmd.undo([sp], res, snap)
    assert np.array_equal(sp.values, y)


def test_fix_jump800_skips_spectra_without_coverage():
    sp = make_spectrum(np.arange(300.0, 701.0), np.linspace(0.0, 1.0, 401))
    res = FixJump800().apply([sp])
    assert res.changed == []
    assert res.params == {"fixed": 0, "skipped": 1}
    assert "未矫正" in FixJump800().detail(res)


def test_first_peak_normalize_uses_detected_reference():
    x = np.arange(400.0, 700.0 + 0.5, 0.5)
    y = 2.0 * np.exp(-0.5 * ((x - 550.0) / 12.0) ** 2)
    sp = make_spectrum(x, y)
    det = detect_first_exciton_peak(x, y)
    assert det is not None

    cmd = FirstPeakNormalize()
    snap = cmd.snapshot([sp])
    res = cmd.apply([sp])
    assert res.changed == [sp.id]
    assert res.params["peaks"]["s"] == pytest.approx(det.peak_nm)
    assert res.params["refs"]["s"] == det.ref_value
    assert np.array_equal(sp.values, y / det.ref_value)
    assert "@" in cmd.detail(res)
    cmd.undo([sp], res, snap)
    assert np.array_equal(sp.values, y)


def test_first_peak_normalize_skips_unrecognized_spectrum():
    x = np.arange(400.0, 700.0, 0.5)
    sp = make_spectrum(x, np.ones_like(x))
    res = FirstPeakNormalize().apply([sp])
    assert res.changed == []
    assert res.per_spectrum["failed"] == ["s"]


def test_snapshot_is_independent_copy():
    sp = make_spectrum()
    snap = NormalizeByWavelength(500.0).snapshot([sp])
    sp.values[0] = 123.0
    assert snap[sp.id][0] == 1.0


def test_repro_steps_structure():
    sp = make_spectrum(name="a", path="C:/data/a.txt")
    cmd = OffsetBy(0.5)
    res = cmd.apply([sp])
    steps = cmd.repro_steps(res, [sp])
    assert steps == [
        {
            "action": "上下平移",
            "targets": [{"name": "a", "path": "C:/data/a.txt"}],
            "params": {"delta": 0.5},
        }
    ]


def test_undo_only_touches_changed_spectra():
    sp1 = make_spectrum(name="a")
    sp2 = make_spectrum(name="b", y=np.array([0.0, 0.0, 0.0]))
    cmd = NormalizeByWavelength(500.0)
    snap = cmd.snapshot([sp1, sp2])
    res = cmd.apply([sp1, sp2])
    assert res.changed == [sp1.id]  # sp2 参考值为 0，被跳过
    cmd.undo([sp1, sp2], res, snap)
    assert np.array_equal(sp1.values, np.array([1.0, 2.0, 4.0]))
    assert np.array_equal(sp2.values, np.zeros(3))
