"""AppController 集成测试（无窗口：controller 本身不 import tkinter）。

覆盖：打开/选择/视图状态、命令执行与撤销重做、删除/清空、
导出日志/图片/Word（用假的 render 回调）。
"""

import os

import numpy as np
import pytest
from spectra.config import AppConfig
from spectra.core.model import Spectrum, XMode
from spectra.ui import exporters
from spectra.ui.controller import AppController


@pytest.fixture()
def ctrl(samples_dir):
    c = AppController(AppConfig())
    n, errors = c.open_paths([samples_dir / "sample_a.txt", samples_dir / "sample_b.csv"])
    assert n == 2 and not errors
    return c


def test_open_paths_populates_state(ctrl):
    assert len(ctrl.state.spectra) == 2
    assert ctrl.state.current() is not None
    assert [sp.name for sp in ctrl.state.spectra] == ["sample_a", "sample_b"]


def test_open_missing_file_returns_error(tmp_path):
    c = AppController(AppConfig())
    n, errors = c.open_paths([str(tmp_path / "nope.txt")])
    assert n == 0 and len(errors) == 1


def test_selection_api(ctrl):
    ctrl.select_all()
    assert len(ctrl.state.selected()) == 2
    sid = ctrl.state.spectra[0].id
    ctrl.set_selection([sid])
    assert [sp.id for sp in ctrl.state.selected()] == [sid]
    assert ctrl.state.current().id == sid
    ctrl.clear_selection()
    assert ctrl.state.selected() == []


def test_xmode_and_view_toggles(ctrl):
    assert ctrl.state.x_mode == XMode.NM
    ctrl.set_x_mode(XMode.EV)
    assert ctrl.state.x_mode == XMode.EV
    ctrl.toggle_x_mode()
    assert ctrl.state.x_mode == XMode.NM
    before = ctrl.state.y_log
    ctrl.toggle_y_log()
    assert ctrl.state.y_log is not before


def test_apply_command_and_undo_redo(ctrl):
    ctrl.select_all()
    ctrl.set_vline(520.0)
    original = {sp.id: np.array(sp.values, copy=True) for sp in ctrl.state.spectra}

    assert ctrl.apply_normalize() is True
    for sp in ctrl.state.spectra:
        assert abs(sp.value_at(520.0) - 1.0) < 1e-12
    assert ctrl.can_undo() is True

    assert ctrl.undo() is True
    for sp in ctrl.state.spectra:
        assert np.allclose(sp.values, original[sp.id])
    assert ctrl.can_redo() is True

    assert ctrl.redo() is True
    for sp in ctrl.state.spectra:
        assert abs(sp.value_at(520.0) - 1.0) < 1e-12


def test_apply_without_selection_returns_false(ctrl):
    ctrl.clear_selection()
    assert ctrl.apply_normalize() is False
    assert ctrl.apply_scale(2.0) is False


def test_remeasure_uses_original_curves_and_units_across_undo_redo():
    ctrl = AppController(AppConfig())
    measured = Spectrum("A", [440, 450, 460, 470, 480], [0, 1, 2, 1, 0])
    other = Spectrum("B", [440, 480], [0, 1])
    ctrl.state.spectra = [measured, other]
    ctrl.set_selection([measured.id])
    ctrl.set_x_mode(XMode.EV)
    lo, hi = 1240 / 480, 1240 / 440
    area = ctrl.measure_area(lo, hi)
    fwhm = ctrl.measure_fwhm(lo, hi)

    ctrl.set_selection([other.id])
    ctrl.apply_scale(2)
    assert not ctrl.measurement_is_stale(area)
    assert not ctrl.measurement_is_stale(fwhm)

    ctrl.set_selection([measured.id])
    ctrl.apply_drag_transform("scale", 2)
    assert ctrl.measurement_is_stale(ctrl.last_areas)
    assert ctrl.measurement_is_stale(ctrl.last_fwhm)
    ctrl.undo()
    assert not ctrl.measurement_is_stale(ctrl.last_areas)
    assert not ctrl.measurement_is_stale(ctrl.last_fwhm)
    ctrl.redo()
    assert ctrl.measurement_is_stale(ctrl.last_areas)
    assert ctrl.measurement_is_stale(ctrl.last_fwhm)

    ctrl.set_selection([other.id])
    ctrl.set_x_mode(XMode.NM)
    new_area = ctrl.remeasure("area")
    assert (new_area["x1"], new_area["x2"], new_area["unit"]) == (lo, hi, "eV")
    assert new_area["rows"][0]["spectrum_id"] == measured.id
    assert new_area["rows"][0]["net"] == pytest.approx(2 * area["rows"][0]["net"])
    assert not ctrl.measurement_is_stale(new_area)
    assert ctrl.measurement_is_stale(ctrl.last_fwhm)

    new_fwhm = ctrl.remeasure("fwhm")
    assert new_fwhm["x_mode"] == "ev"
    assert new_fwhm["rows"][0]["spectrum_id"] == measured.id
    assert new_fwhm["rows"][0]["half_y"] == pytest.approx(2 * fwhm["rows"][0]["half_y"])
    assert len(ctrl.state.fwhm_marks) == 1
    assert not ctrl.measurement_is_stale(new_fwhm)
    assert ctrl.state.selected_ids == {other.id}
    assert ctrl.state.x_mode == XMode.NM
    ctrl.undo()
    assert ctrl.measurement_is_stale(ctrl.last_fwhm)
    ctrl.redo()
    assert not ctrl.measurement_is_stale(ctrl.last_fwhm)


def test_failed_remeasurement_retains_previous_result():
    ctrl = AppController(AppConfig())
    sp = Spectrum("A", [440, 450, 460, 470, 480], [0, 1, 2, 1, 0])
    ctrl.state.spectra = [sp]
    ctrl.set_selection([sp.id])
    previous = ctrl.measure_fwhm(440, 480)
    ctrl.apply_scale(0)

    assert ctrl.remeasure("fwhm") is None
    assert ctrl.last_fwhm is previous
    assert ctrl.measurement_is_stale(previous)


def test_derivatives_preserve_signal_and_follow_processing_history():
    ctrl = AppController(AppConfig())
    wl = np.arange(440.0, 451.0)
    signal = (wl - 440.0) ** 2
    sp = Spectrum("A", wl, signal)
    ctrl.state.spectra = [sp]
    ctrl.set_selection([sp.id])
    measurement = ctrl.measure_area(440, 450)

    assert ctrl.apply_derivative()
    assert ctrl.state.display_order == 1
    assert not ctrl.measurement_is_stale(measurement)
    np.testing.assert_array_equal(sp.values, signal)
    assert ctrl.set_derivative_order(2)
    ctrl.set_x_mode(XMode.EV)
    assert "a.u./nm²" in ctrl.curves_clipboard_text().splitlines()[0]
    energy, d2 = sp.display_xy(XMode.EV, 2)
    assert np.all(np.diff(energy) > 0)
    np.testing.assert_allclose(d2, 2)

    assert ctrl.apply_scale(2)
    assert sp.derivatives is None and ctrl.state.display_order == 0
    assert ctrl.measurement_is_stale(measurement)
    assert ctrl.undo()
    np.testing.assert_allclose(sp.derivatives[1], 2)
    assert not ctrl.measurement_is_stale(measurement)
    assert ctrl.undo()
    assert sp.derivatives is None
    assert ctrl.redo()
    np.testing.assert_allclose(sp.derivatives[1], 2)
    assert ctrl.redo() and sp.derivatives is None


def test_drag_transform_targets_the_plot_and_tracks_both_sets_of_data():
    ctrl = AppController(AppConfig())
    wl = np.arange(440.0, 451.0)
    signal = 10 + (wl - 445) ** 2
    sp = Spectrum("Derived", wl, signal)
    other = Spectrum("Original only", wl, signal.copy())
    ctrl.state.spectra = [sp, other]
    ctrl.set_selection([sp.id])
    measurement = ctrl.measure_area(440, 450)
    assert ctrl.apply_derivative("finite_difference")
    assert ctrl.set_derivative_order(2)
    before = sp.derivatives.copy()
    ctrl.select_all()

    assert ctrl.apply_drag_transform("shift", -1, order=2)
    assert ctrl.apply_drag_transform("scale", 3, order=2)
    np.testing.assert_allclose(sp.derivatives[1], (before[1] - 1) * 3)
    np.testing.assert_array_equal(sp.derivatives[0], before[0])
    np.testing.assert_array_equal(sp.values, signal)
    np.testing.assert_array_equal(other.values, signal)
    assert other.derivatives is None
    assert ctrl.state.display_order == 2
    assert not ctrl.measurement_is_stale(measurement)
    assert ctrl.undo()
    np.testing.assert_allclose(sp.derivatives[1], before[1] - 1)
    assert ctrl.redo()
    dragged = sp.derivatives.copy()

    ctrl.set_selection([sp.id])
    assert ctrl.apply_drag_transform("shift", 4)
    np.testing.assert_array_equal(sp.values, signal + 4)
    np.testing.assert_array_equal(sp.derivatives, dragged)
    assert ctrl.measurement_is_stale(measurement)
    assert ctrl.undo()
    np.testing.assert_array_equal(sp.values, signal)
    np.testing.assert_array_equal(sp.derivatives, dragged)
    assert not ctrl.measurement_is_stale(measurement)
    assert ctrl.redo()
    np.testing.assert_array_equal(sp.derivatives, dragged)

    assert ctrl.apply_drag_transform("scale", 2)
    np.testing.assert_array_equal(sp.values, (signal + 4) * 2)
    np.testing.assert_array_equal(sp.derivatives, dragged * 2)
    assert ctrl.state.display_order == 2
    assert ctrl.undo()
    np.testing.assert_array_equal(sp.derivatives, dragged)


def test_invalid_curve_does_not_partially_replace_batch_derivatives():
    ctrl = AppController(AppConfig())
    wl = np.arange(440.0, 451.0)
    valid = Spectrum("Valid", wl, wl**2)
    duplicate = Spectrum("Duplicate", [440, 441, 441, 442, 443], [1, 2, 3, 4, 5])
    ctrl.state.spectra = [valid, duplicate]
    errors = []
    ctrl.on_error = lambda _title, message, _detail: errors.append(message)
    ctrl.set_selection([valid.id])
    assert ctrl.apply_derivative()
    before = valid.derivatives
    ctrl.select_all()

    assert not ctrl.apply_derivative("finite_difference")
    assert valid.derivatives is before and duplicate.derivatives is None
    assert len(ctrl.history_items()) == 1
    assert "Duplicate" in errors[0]


def test_smoothing_updates_selected_signal_and_supports_undo():
    ctrl = AppController(AppConfig())
    wl = np.arange(440.0, 447.0)
    signal = np.array([1, 1, 1, 10, 1, 1, 1], dtype=float)
    selected = Spectrum("Selected", wl, signal)
    other = Spectrum("Other", wl, signal.copy())
    ctrl.state.spectra = [selected, other]
    ctrl.set_selection([selected.id])
    measurement = ctrl.measure_area(440, 446)
    assert ctrl.apply_derivative("finite_difference")
    previous_derivatives = selected.derivatives

    assert ctrl.apply_smooth("median", 3)
    np.testing.assert_array_equal(selected.wl, wl)
    np.testing.assert_array_equal(selected.values, np.ones(wl.size))
    np.testing.assert_array_equal(other.values, signal)
    assert selected.derivatives is None and ctrl.state.display_order == 0
    assert ctrl.measurement_is_stale(measurement)
    assert ctrl.undo()
    np.testing.assert_array_equal(selected.values, signal)
    assert selected.derivatives is previous_derivatives
    assert not ctrl.measurement_is_stale(measurement)
    assert ctrl.redo()
    np.testing.assert_array_equal(selected.values, np.ones(wl.size))


def test_invalid_smoothing_window_does_not_partially_modify_batch():
    ctrl = AppController(AppConfig())
    valid = Spectrum("Valid", np.arange(5.0), [1, 0, 5, 0, 1])
    short = Spectrum("Short", np.arange(3.0), [1, 0, 1])
    ctrl.state.spectra = [valid, short]
    ctrl.select_all()

    assert not ctrl.apply_smooth("moving_average", 5)
    np.testing.assert_array_equal(valid.values, [1, 0, 5, 0, 1])
    np.testing.assert_array_equal(short.values, [1, 0, 1])
    assert not ctrl.can_undo()


def test_delete_and_clear(ctrl):
    ctrl.set_selection([ctrl.state.spectra[0].id])
    assert ctrl.remove_selected() is True
    assert len(ctrl.state.spectra) == 1
    assert ctrl.clear_all() is True
    assert ctrl.state.spectra == []


def test_set_vline(ctrl):
    ctrl.set_vline(520.0)
    assert ctrl.state.vline_nm == 520.0
    assert ctrl.effective_vline() == 520.0


def _fake_render(path, dpi=300):
    """用 matplotlib 生成一张真实 PNG（不依赖 GUI）。"""
    from matplotlib.figure import Figure

    fig = Figure(figsize=(2, 2))
    ax = fig.add_subplot(111)
    ax.plot([0, 1], [0, 1])
    fig.savefig(path, dpi=dpi)
    return path


def test_export_figure_log_and_word(ctrl, tmp_path):
    png = str(tmp_path / "fig.png")
    assert ctrl.export_figure(png, _fake_render) is True
    assert os.path.isfile(png)
    assert os.path.isfile(str(tmp_path / "fig_处理日志.txt"))

    docx = str(tmp_path / "report.docx")
    assert ctrl.export_word(docx, _fake_render) is True
    assert os.path.isfile(docx) and os.path.getsize(docx) > 5000

    log_json = str(tmp_path / "log.json")
    assert ctrl.export_log(log_json) is True
    assert "entries" in open(log_json, encoding="utf-8").read()


def test_save_current_and_pairwise(ctrl, tmp_path):
    ctrl.set_selection([ctrl.state.spectra[0].id])
    source = ctrl.state.current().path
    out = str(tmp_path / "one.csv")
    assert ctrl.save_current(out) is True
    assert open(out, encoding="utf-8").readline().startswith("Wavelength (nm)")
    assert ctrl.state.current().path == source
    assert ctrl.log.entries[-1].detail == out
    assert ctrl.apply_scale(2)
    plan = ctrl.build_repro_plan()
    assert plan.files["sample_a"] == plan.steps[-1]["targets"][0]["path"] == source

    pair = str(tmp_path / "pair.txt")
    assert ctrl.save_all_pairwise(pair) is True
    header = open(pair, encoding="utf-8").readline()
    assert header.count("Wavelength (nm)") == 2


def test_data_exports_protect_loaded_sources(tmp_path):
    raw = "400,1\n500,2\n"
    source = tmp_path / "out_b.csv"
    source.write_text(raw, encoding="utf-8")
    other = tmp_path / "a.csv"
    other.write_text(raw, encoding="utf-8")
    ctrl = AppController(AppConfig())
    assert ctrl.open_paths([source, other])[0] == 2
    ctrl.rename_spectrum(ctrl.state.spectra[0].id, "b")
    assert ctrl.apply_scale(2)

    for save in (ctrl.save_current, ctrl.save_all_pairwise, ctrl.save_selected_pairwise):
        with pytest.raises(exporters.SourceOverwriteError):
            save(str(source))
    with pytest.raises(exporters.SourceOverwriteError):
        ctrl.save_all_separate(str(tmp_path / "out.csv"))
    assert source.read_text(encoding="utf-8") == raw
    assert not (tmp_path / "out_a.csv").exists()


# ---------------------------------------------------------------- 复制曲线数据
def test_curves_clipboard_text_is_tab_separated(ctrl):
    ctrl.select_all()
    text = ctrl.curves_clipboard_text()
    assert text is not None
    lines = text.splitlines()
    headers = lines[0].split("\t")
    # 每条光谱一对 X/Y 列
    assert headers == [
        "Wavelength (nm) (sample_a)",
        "sample_a",
        "Wavelength (nm) (sample_b)",
        "sample_b",
    ]
    assert len(lines) == 1 + max(len(sp.wl) for sp in ctrl.state.spectra)
    first = lines[1].split("\t")
    assert len(first) == 4
    sp = ctrl.state.spectra[0]
    assert abs(float(first[0]) - float(sp.wl[0])) < 1e-6
    assert abs(float(first[1]) - float(sp.values[0])) < 1e-6


def test_curves_clipboard_text_uses_ev_mode(ctrl):
    ctrl.select_all()
    ctrl.set_x_mode(XMode.EV)
    text = ctrl.curves_clipboard_text()
    assert text.splitlines()[0].startswith("Energy (eV)")


def test_curves_clipboard_text_falls_back_to_visible(ctrl):
    ctrl.clear_selection()
    text = ctrl.curves_clipboard_text()
    assert text is not None
    assert "sample_a" in text.splitlines()[0]


def test_curves_clipboard_text_none_without_spectra():
    c = AppController(AppConfig())
    assert c.curves_clipboard_text() is None
