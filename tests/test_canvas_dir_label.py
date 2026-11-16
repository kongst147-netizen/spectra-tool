"""画布右上角"数据目录"标注：去重、可见性过滤、开关与导出前的图元状态。"""

from __future__ import annotations

from matplotlib.figure import Figure
from spectra.ui.canvas_render import RenderMixin
from spectra.ui.theme import get_palette


class _Spectrum:
    def __init__(self, path: str, visible: bool = True):
        self.path = path
        self.visible = visible


class _Plot(RenderMixin):
    """只带渲染所需最小状态的假画布（不需要 Tk）。"""

    def __init__(self, spectra):
        self.fig = Figure(figsize=(5.6, 4.0))
        self.palette = get_palette("light")
        self._spectra = list(spectra)
        self._show_data_dir = False
        self._dir_label = None
        self._dir_text_cache = ""


def test_data_dirs_dedup_keeps_order():
    plot = _Plot(
        [
            _Spectrum(r"D:\exp\2024\a.txt"),
            _Spectrum(r"D:\exp\2024\b.txt"),
            _Spectrum(r"D:\exp\2025\c.txt"),
        ]
    )
    assert plot.data_dirs() == [r"D:\exp\2024", r"D:\exp\2025"]


def test_data_dirs_skips_hidden_and_empty_paths():
    plot = _Plot(
        [
            _Spectrum(r"D:\exp\2024\a.txt"),
            _Spectrum(r"D:\exp\2025\b.txt", visible=False),
            _Spectrum(""),
            _Spectrum(r"D:\exp\2026\c.txt"),
        ]
    )
    assert plot.data_dirs() == [r"D:\exp\2024", r"D:\exp\2026"]


def test_data_dirs_empty_without_paths():
    assert _Plot([_Spectrum("")]).data_dirs() == []


def test_label_created_hidden_by_toggle():
    plot = _Plot([_Spectrum(r"D:\exp\2024\a.txt"), _Spectrum(r"D:\exp\2025\b.txt")])
    # 关闭状态不画
    plot._update_data_dir_label(force=True)
    assert plot._dir_label is None

    plot._show_data_dir = True
    plot._update_data_dir_label(force=True)
    assert plot._dir_label is not None
    assert plot._dir_label in plot.fig.texts
    text = plot._dir_label.get_text()
    assert text.splitlines() == [r"D:\exp\2024", r"D:\exp\2025"]

    # 关闭后移除
    plot._show_data_dir = False
    plot._update_data_dir_label(force=True)
    assert plot._dir_label is None
    assert not plot.fig.texts


def test_label_refresh_is_idempotent():
    plot = _Plot([_Spectrum(r"D:\exp\2024\a.txt")])
    plot._show_data_dir = True
    plot._update_data_dir_label(force=True)
    first = plot._dir_label
    plot._update_data_dir_label()  # 文本没变，不应重建
    assert plot._dir_label is first
    assert len(plot.fig.texts) == 1
