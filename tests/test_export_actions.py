"""从界面动作验证导出和复制曲线数据，无需打开窗口。"""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from spectra.config import AppConfig
from spectra.core.io import load_spectra
from spectra.core.model import Spectrum, XMode
from spectra.ui import actions as actions_module
from spectra.ui.actions import ActionsMixin
from spectra.ui.canvas_interaction import InteractionMixin
from spectra.ui.controller import AppController


@pytest.fixture()
def actions():
    actions = ActionsMixin()
    actions._toast = Mock()
    actions._show_error = Mock()
    actions._asksave = Mock(return_value=None)
    actions.controller = AppController(AppConfig())
    spectra = [Spectrum(name, [400, 500], [1, 2]) for name in ("A", "B", "C")]
    spectra[-1].visible = False
    actions.controller.state.spectra = spectra
    actions.controller.set_selection([sp.id for sp in spectra[:2]])
    actions.controller.set_x_mode(XMode.EV)
    return actions


@pytest.mark.parametrize(
    "action,count,unit",
    [
        ("_save_current", 1, "nm"),
        ("_save_all_separate", 3, "nm"),
        ("_save_all_pairwise", 3, "eV"),
        ("_save_selected", 2, "eV"),
    ],
)
def test_save_title_shows_curve_count_and_x_unit(actions, action, count, unit):
    getattr(actions, action)()
    title = actions._asksave.call_args.args[0]
    assert title.endswith(f"· {count} 条曲线 · 横轴 {unit}")


def test_export_selected_writes_only_selected_curves(actions, tmp_path):
    path = tmp_path / "selected.csv"
    actions._asksave.return_value = str(path)
    actions._save_selected()
    actions._show_error.assert_not_called()
    assert path.read_text(encoding="utf-8").startswith("Energy (eV) (A),A,Energy (eV) (B),B")
    assert [sp.name for sp in load_spectra(path)] == ["A", "B"]
    assert actions.controller.log.entries[-1].detail == str(path)


def test_export_selected_does_not_open_dialog_without_selection(actions):
    actions.controller.clear_selection()
    actions._save_selected()
    actions._asksave.assert_not_called()
    actions._toast.show.assert_called_once()


def test_clear_pipeline_requires_confirmation(actions, monkeypatch):
    actions.root = Mock()
    actions.theme = Mock()
    ctrl = actions.controller
    assert ctrl.apply_scale(2)
    confirm = Mock(return_value=False)
    monkeypatch.setattr(actions_module.dialogs, "confirm", confirm)

    actions._clear_pipeline()
    assert len(ctrl.build_repro_plan().steps) == 1
    confirm.return_value = True
    actions._clear_pipeline()
    assert not ctrl.build_repro_plan().steps
    assert len(ctrl.state.spectra) == 3


@pytest.mark.parametrize("kind", ["area", "fwhm"])
def test_export_previous_measurements_requires_confirmation(actions, monkeypatch, kind):
    actions.root = Mock()
    actions.theme = Mock()
    ctrl = actions.controller
    sp = Spectrum("A", [440, 450, 460, 470, 480], [0, 1, 2, 1, 0])
    ctrl.state.spectra = [sp]
    ctrl.set_selection([sp.id])
    ctrl.set_x_mode(XMode.NM)
    getattr(ctrl, f"measure_{kind}")(440, 480)
    export = getattr(actions, f"_export_{kind}_csv")
    confirm = Mock(return_value=False)
    monkeypatch.setattr(actions_module.dialogs, "confirm", confirm)

    export()
    confirm.assert_not_called()
    actions._asksave.assert_called_once()
    actions._asksave.reset_mock()

    ctrl.apply_offset(1)
    export()
    confirm.assert_called_once()
    actions._asksave.assert_not_called()

    confirm.return_value = True
    export()
    actions._asksave.assert_called_once()


@pytest.mark.parametrize("selection,expected_names", [(True, ["B"]), (False, ["A", "B"])])
def test_copy_curve_data_from_plot_margin(actions, monkeypatch, selection, expected_names):
    actions.root = Mock()
    actions.theme = Mock()
    actions._set_status = Mock()
    if selection:
        actions.controller.set_selection([actions.controller.state.spectra[1].id])
    else:
        actions.controller.clear_selection()
    show_menu = Mock()
    monkeypatch.setattr(actions_module, "show_context_menu", show_menu)
    canvas = InteractionMixin()
    canvas.ax = object()
    canvas.on_context_menu = actions._show_canvas_menu
    event = SimpleNamespace(button=3, inaxes=None, guiEvent=SimpleNamespace(x_root=20, y_root=40))

    canvas._on_press(event)

    show_menu.assert_called_once()
    entries = show_menu.call_args.args[2]
    assert entries[0].label == "复制曲线数据到剪贴板"
    entries[0].command()
    actions.root.clipboard_clear.assert_called_once()
    actions.root.clipboard_append.assert_called_once()
    header, *rows = actions.root.clipboard_append.call_args.args[0].splitlines()
    assert header.split("\t")[1::2] == expected_names
    assert header.startswith("Energy (eV)")
    assert len(rows) == 2 and all(len(row.split("\t")) == 2 * len(expected_names) for row in rows)
    assert f"已复制 {len(expected_names)} 条曲线" in actions._toast.show.call_args.args[0]
