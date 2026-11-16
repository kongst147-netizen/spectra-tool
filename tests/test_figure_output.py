"""当前视图图片输出与 Windows 图片剪贴板。"""

import ctypes
import os
import tkinter as tk
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pytest
from PIL import Image
from spectra.config import AppConfig
from spectra.core.model import Spectrum, XMode
from spectra.ui import actions
from spectra.ui.clipboard import copy_image_to_clipboard
from spectra.ui.main_window import MainWindow
from spectra.ui.theme import LIGHT


@pytest.fixture(scope="module")
def app(tmp_path_factory):
    try:
        root = tk.Tk()
    except tk.TclError as exc:
        pytest.skip(f"没有可用的图形环境：{exc}")
    root.withdraw()
    app = MainWindow(root, AppConfig(language="zh", show_data_dir=True), LIGHT)
    app._toast.show = Mock()
    app._show_error = Mock()
    wl = np.linspace(400, 800, 401)
    values = np.exp(-(((wl - 550) / 70) ** 2)) + 0.1
    sp = Spectrum("peak", wl, values, path=str(tmp_path_factory.mktemp("input") / "source.txt"))
    sp.derivatives = np.array([np.gradient(values), np.gradient(np.gradient(values))])
    app.controller.state.spectra = [sp]
    app.controller.set_derivative_order(2)
    app.controller.set_x_mode(XMode.EV)
    app.controller.set_y_log(True)
    app.canvas.apply_zoom(2.15, 2.55, 0.2, 1.1)
    _, derivative = app._visible_plots()
    derivative.set_ylim(-0.001, 0.001)
    yield app
    root.destroy()


@pytest.mark.parametrize("index", [0, 1], ids=["original", "derivative"])
def test_plot_menu_outputs_clicked_zoomed_view(app, monkeypatch, tmp_path, index):
    plot = app._visible_plots()[index]
    limits = plot.get_xlim(), plot.get_ylim()
    assert limits == ((2.15, 2.55), [(0.2, 1.1), (-0.001, 0.001)][index])
    label_before = plot.ax.get_xlabel()
    size_before = plot.fig.get_size_inches().tolist()
    drawn = []
    plot.canvas.mpl_connect(
        "draw_event",
        lambda _event: drawn.append((plot.get_xlim(), plot.get_ylim(), plot.ax.get_xlabel())),
    )
    output = tmp_path / "zoomed.png"
    app._asksave = Mock(return_value=str(output))
    menu = Mock()
    copied = []

    def capture_clipboard(owner, png):
        assert owner == app.root.winfo_id()
        copied.append(png.getvalue())

    monkeypatch.setattr(actions, "show_context_menu", menu)
    monkeypatch.setattr(actions, "copy_image_to_clipboard", capture_clipboard)
    plot._on_press(SimpleNamespace(button=3, inaxes=None, guiEvent=None))
    entries = {entry.label: entry for entry in menu.call_args.args[2]}
    entries["保存当前视图图片…"].command()
    log_count = len(app.controller.log.entries)
    entries["复制图片到剪贴板"].command()

    app._show_error.assert_not_called()
    assert len(app.controller.log.entries) == log_count
    assert drawn and all((xlim, ylim) == limits and "eV" in label for xlim, ylim, label in drawn)
    with Image.open(output) as saved, Image.open(BytesIO(copied[0])) as clipboard:
        assert saved.size == clipboard.size
        assert saved.tobytes() == clipboard.tobytes()
    assert (plot.get_xlim(), plot.get_ylim()) == limits
    assert plot.is_view_locked()
    assert plot.ax.get_xlabel() == label_before
    assert plot.fig.get_size_inches().tolist() == size_before


@pytest.mark.skipif(os.name != "nt", reason="Windows clipboard API")
@pytest.mark.parametrize("success", [True, False])
def test_clipboard_writes_dib_and_releases_memory(monkeypatch, success):
    user32 = Mock()
    user32.SetClipboardData.return_value = 1 if success else None
    kernel32 = Mock()
    memory = ctypes.create_string_buffer(1024)
    kernel32.GlobalAlloc.return_value = 42
    kernel32.GlobalLock.return_value = ctypes.addressof(memory)
    monkeypatch.setattr(
        ctypes, "WinDLL", lambda name, **_kwargs: {"user32": user32, "kernel32": kernel32}[name]
    )
    with BytesIO() as png:
        Image.new("RGB", (3, 2), (10, 20, 30)).save(png, format="PNG", dpi=(300, 300))
        if success:
            copy_image_to_clipboard(5, png)
        else:
            with pytest.raises(OSError):
                copy_image_to_clipboard(5, png)
    user32.OpenClipboard.assert_called_once_with(5)
    user32.SetClipboardData.assert_called_once_with(8, 42)
    user32.CloseClipboard.assert_called_once()
    kernel32.GlobalUnlock.assert_called_once_with(42)
    if success:
        kernel32.GlobalFree.assert_not_called()
        size = kernel32.GlobalAlloc.call_args.args[1]
        with Image.open(BytesIO(memory.raw[:size]), formats=["DIB"]) as dib:
            assert dib.size == (3, 2)
            assert dib.getpixel((0, 0)) == (10, 20, 30)
            assert dib.info["dpi"] == pytest.approx((300, 300), abs=0.02)
    else:
        kernel32.GlobalFree.assert_called_once_with(42)
