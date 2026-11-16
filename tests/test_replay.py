"""日志重放增强（P1）：写出 reproduced 文件 + 与生成的复现脚本逐点对拍。"""

import json
import os

import numpy as np
import pytest
from spectra.config import AppConfig
from spectra.core.io import load_spectra
from spectra.core.model import Spectrum, XMode
from spectra.ui import exporters
from spectra.ui.controller import AppController


@pytest.fixture()
def controller(samples_dir):
    ctrl = AppController(AppConfig())
    ctrl.open_paths([samples_dir / "sample_a.txt", samples_dir / "sample_b.csv"])
    assert len(ctrl.state.spectra) == 2
    return ctrl


def _run_session(ctrl):
    ctrl.select_all()
    ctrl.set_vline(520.0)
    assert ctrl.apply_normalize()
    assert ctrl.apply_scale(1.5)
    assert ctrl.apply_offset(0.05)
    assert ctrl.apply_first_peak()  # 依赖记录 refs 才能精确复现


def _expected(ctrl):
    return {sp.name: np.asarray(sp.values, dtype=float) for sp in ctrl.state.spectra}


def test_replay_writes_files_and_cross_checks(controller, tmp_path):
    _run_session(controller)
    log_path = str(tmp_path / "session.json")
    assert controller.export_log(log_path)

    out_dir = str(tmp_path / "reproduced")
    report = controller.replay_log(log_path, out_dir=out_dir)

    # 1) 报告包含两层校验，且全部通过
    assert "脚本逐点对拍" in report
    assert "脚本对拍：" in report
    assert "偏差（" not in report
    assert any("重放完成：" in line and "步通过校验" in line for line in report.splitlines())
    assert "步通过校验" in report

    # 2) reproduced 文件确实写出了，且数值与"当时处理完"的数组一致
    expected = _expected(controller)
    written = sorted(f for f in os.listdir(out_dir) if f.endswith(".txt"))
    assert len(written) == len(expected)
    for filename in written:
        name = filename[:-4]
        series = load_spectra(os.path.join(out_dir, filename))
        assert series, name
        got = np.asarray(series[0].values, dtype=float)
        # 输出用 %.8g，所以按 8 位有效数字的精度比较（不是逐位二进制相等）
        assert np.allclose(got, expected[name], rtol=1e-6, atol=1e-9), name


def test_replay_uses_recorded_first_peak_refs(controller, tmp_path):
    """首峰归一化必须用日志里的 refs 复原，而不是重新检测。"""
    _run_session(controller)
    log_path = str(tmp_path / "session.json")
    controller.export_log(log_path)
    entries = json.loads(open(log_path, encoding="utf-8").read())["entries"]
    step = [e for e in entries if e["action"] == "按第一激子峰归一化"]
    assert step and step[0]["params"].get("refs"), "日志应记录首峰参考值"

    out_dir = str(tmp_path / "out2")
    report = controller.replay_log(log_path, out_dir=out_dir, cross_check=False)
    assert "偏差（" not in report

    # 手工改动记录值后重放，结果必须跟着变（证明 replay 真的在用 refs）
    entries2 = json.loads(json.dumps(entries))
    for e in entries2:
        if e["action"] == "按第一激子峰归一化":
            e["params"]["refs"] = {k: float(v) * 2.0 for k, v in e["params"]["refs"].items()}
    log2 = str(tmp_path / "session_twice.json")
    with open(log2, "w", encoding="utf-8") as f:
        json.dump({"entries": entries2}, f, ensure_ascii=False)
    controller.replay_log(log2, out_dir=str(tmp_path / "out3"), cross_check=False)
    series = load_spectra(os.path.join(str(tmp_path / "out3"), "sample_a.txt"))
    expected = _expected(controller)["sample_a"]
    # refs 翻倍 => 归一化后的值减半（按 %.8g 输出精度比较）
    assert np.allclose(
        np.asarray(series[0].values, dtype=float), expected * 0.5, rtol=1e-6, atol=1e-9
    )


def test_saved_pipeline_replays_and_clear_keeps_processed_curves(controller, tmp_path):
    controller.select_all()
    assert controller.apply_scale(2)
    assert controller.apply_offset(1)
    assert controller.undo()
    expected = _expected(controller)
    path = tmp_path / "pipeline.json"
    assert controller.export_pipeline(str(path))
    assert len(controller.plan_from_log_file(str(path)).steps) == 1

    controller.clear_log()
    assert not controller.build_repro_plan().steps
    for name, values in _expected(controller).items():
        np.testing.assert_array_equal(values, expected[name])

    out = tmp_path / "replay"
    controller.replay_log(str(path), out_dir=str(out), cross_check=False)
    for name, values in expected.items():
        result = load_spectra(out / f"{name}.txt")[0]
        np.testing.assert_allclose(result.values, values, rtol=1e-6)

    assert controller.apply_offset(1)
    incomplete = tmp_path / "incomplete.json"
    assert not controller.export_pipeline(str(incomplete))
    assert not incomplete.exists()


def test_derivative_pipeline_replays_both_orders_and_methods(controller, tmp_path):
    controller.select_all()
    assert controller.apply_scale(1.5)
    assert controller.apply_derivative("local_polynomial", 7)
    second_curve = controller.state.spectra[1]
    controller.set_selection([second_curve.id])
    assert controller.apply_offset(0.25)
    assert controller.apply_derivative("finite_difference")

    path = str(tmp_path / "derivative.json")
    assert controller.export_pipeline(path)
    plan = controller.plan_from_log_file(path)
    polynomial, difference = [step["params"] for step in plan.steps if step["action"] == "光谱微分"]
    assert (polynomial["method"], polynomial["window"]) == ("local_polynomial", 7)
    assert (difference["method"], difference["window"]) == ("finite_difference", 3)
    assert polynomial["x_unit"] == "nm" and polynomial["orders"] == [1, 2]

    out = tmp_path / "replayed_derivatives"
    report = controller.replay_log(path, out_dir=str(out))
    assert "脚本对拍：6 / 6 通过。" in report
    for sp in controller.state.spectra:
        for order, expected in enumerate(sp.derivatives, 1):
            result = load_spectra(out / f"d{order}" / f"{sp.name}.txt")[0]
            np.testing.assert_allclose(result.values, expected, rtol=1e-6, atol=1e-9)


def test_pipeline_replays_drags_in_both_plots(controller, tmp_path):
    controller.select_all()
    assert controller.apply_derivative("finite_difference")
    first = controller.state.spectra[0]
    controller.set_selection([first.id])
    assert controller.apply_drag_transform("shift", 0.125, order=1)
    assert controller.apply_drag_transform("scale", 1.5, order=2)
    assert controller.apply_drag_transform("shift", 0.25)
    assert controller.apply_drag_transform("scale", 2)

    path = str(tmp_path / "drag.json")
    assert controller.export_pipeline(path)
    plan = controller.plan_from_log_file(path)
    assert plan.steps[1]["params"] == {"order": 1, "tool": "shift", "value": 0.125}
    assert plan.steps[2]["params"] == {"order": 2, "tool": "scale", "value": 1.5}
    assert all(step["params"]["keep_derivatives"] for step in plan.steps[3:])

    out = tmp_path / "drag_replay"
    report = controller.replay_log(path, out_dir=str(out))
    assert "重放完成：5 / 5 步通过校验。" in report
    assert "脚本对拍：6 / 6 通过。" in report
    for sp in controller.state.spectra:
        for folder, expected in zip(("", "d1", "d2"), (sp.values, *sp.derivatives)):
            result = load_spectra(out / folder / f"{sp.name}.txt")[0]
            np.testing.assert_allclose(result.values, expected, rtol=1e-6, atol=1e-9)


def test_smoothing_pipeline_replays_methods_and_parameters(controller, tmp_path):
    first, second = controller.state.spectra
    controller.set_selection([first.id])
    assert controller.apply_smooth("local_polynomial", 7, 4)
    controller.set_selection([second.id])
    assert controller.apply_smooth("moving_average", 5)
    controller.select_all()
    assert controller.apply_smooth("median", 3)

    path = str(tmp_path / "smoothing.json")
    assert controller.export_pipeline(path)
    plan = controller.plan_from_log_file(path)
    assert [step["params"] for step in plan.steps] == [
        {"method": "local_polynomial", "window": 7, "degree": 4},
        {"method": "moving_average", "window": 5},
        {"method": "median", "window": 3},
    ]
    out = tmp_path / "replayed_spectra"
    report = controller.replay_log(path, out_dir=str(out))
    assert "重放完成：3 / 3 步通过校验。" in report
    assert "脚本对拍：2 / 2 通过。" in report
    for sp in controller.state.spectra:
        result = load_spectra(out / f"{sp.name}.txt")[0]
        np.testing.assert_allclose(result.values, sp.values, rtol=1e-6, atol=1e-9)


def test_replay_pairwise_uses_safe_distinct_filenames(tmp_path):
    source = tmp_path / "pair.csv"
    spectra = [
        Spectrum("../escaped", [400, 500], [1, 2]),
        Spectrum(".._escaped", [450, 550, 650], [3, 4, 5]),
    ]
    exporters.write_pairwise(str(source), spectra, XMode.EV)
    ctrl = AppController(AppConfig())
    assert ctrl.open_paths([source])[0] == 2
    assert [sp.name for sp in ctrl.state.spectra] == [sp.name for sp in spectra]
    ctrl.select_all()
    assert ctrl.apply_scale(2)
    log_path = tmp_path / "session.json"
    assert ctrl.export_log(str(log_path))

    report = ctrl.replay_log(str(log_path))
    assert "脚本对拍：2 / 2 通过。" in report
    out_dir = tmp_path / "reproduced"
    assert sorted(p.name for p in out_dir.iterdir()) == [".._escaped.txt", ".._escaped_2.txt"]
    assert not (tmp_path / "escaped.txt").exists()
    assert load_spectra(out_dir / ".._escaped.txt")[0].values.tolist() == [2, 4]
    assert load_spectra(out_dir / ".._escaped_2.txt")[0].values.tolist() == [6, 8, 10]


def test_replay_skips_cross_check_when_no_steps(controller, tmp_path):
    log_path = str(tmp_path / "empty.json")
    controller.export_log(log_path)
    report = controller.replay_log(log_path, out_dir=str(tmp_path / "out"), cross_check=True)
    assert "复现校验报告" in report
