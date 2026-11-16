"""v3 设计系统护栏：颜色令牌对比度、图标可绘制、控件可实例化。

这些测试不验证"好不好看"（那要靠人看截图），而是守住几条一旦破坏就会
让界面变脏的硬指标：
- 明/暗两套调色板必须字段齐全，正文/次要文字对比度不能低于 WCAG 下限；
- 61 个矢量图标在任意尺寸下都能画出来且不抛异常（按钮里到处都是它们）；
- 通用控件能在两个主题下实例化、换主题、改文案而不炸。

Tk 不可用（无显示环境）时整体 skip，不阻塞 core 的纯逻辑测试。
"""

from __future__ import annotations

import pytest
from spectra.ui.theme import DARK, LIGHT, contrast_ratio

PALETTES = (LIGHT, DARK)

REQUIRED_TOKENS = (
    "bg",
    "surface",
    "surface_alt",
    "surface_sunken",
    "border",
    "border_strong",
    "text",
    "text_muted",
    "text_subtle",
    "accent",
    "accent_hover",
    "accent_press",
    "accent_soft",
    "danger",
    "success",
    "warning",
    "selection",
    "hover",
    "pressed",
    "header_bg",
    "overlay_bg",
    "chip_bg",
    "chip_fg",
    "track",
    "thumb",
    "focus_ring",
    "canvas_bg",
    "axis",
    "grid",
    "grid_minor",
    "log_text",
    "on_accent",
    "series",
)


@pytest.mark.parametrize("palette", PALETTES, ids=["light", "dark"])
def test_palette_has_all_tokens(palette):
    for token in REQUIRED_TOKENS:
        value = getattr(palette, token)
        assert value, "%s 缺少令牌 %s" % (palette.name, token)
    assert len(palette.series) >= 6


@pytest.mark.parametrize("palette", PALETTES, ids=["light", "dark"])
def test_primary_text_contrast(palette):
    """正文在两套主题的背景与卡片底上都必须 ≥ 7:1（AAA 正文标准）。"""
    for surface in (palette.bg, palette.surface, palette.surface_sunken, palette.surface_alt):
        ratio = contrast_ratio(palette.text, surface)
        assert ratio >= 7.0, "%s: text on %s 只有 %.2f:1" % (palette.name, surface, ratio)


@pytest.mark.parametrize("palette", PALETTES, ids=["light", "dark"])
def test_muted_text_contrast(palette):
    """次要文字（说明/标签）≥ 4.5:1；提示文字（placeholder 类）≥ 3:1。"""
    for surface in (palette.bg, palette.surface, palette.surface_sunken):
        muted = contrast_ratio(palette.text_muted, surface)
        assert muted >= 4.5, "%s: text_muted on %s = %.2f:1" % (palette.name, surface, muted)
        subtle = contrast_ratio(palette.text_subtle, surface)
        assert subtle >= 3.0, "%s: text_subtle on %s = %.2f:1" % (palette.name, surface, subtle)


@pytest.mark.parametrize("palette", PALETTES, ids=["light", "dark"])
def test_chip_and_emphasis_contrast(palette):
    assert contrast_ratio(palette.chip_fg, palette.chip_bg) >= 4.5
    assert contrast_ratio(palette.accent, palette.surface) >= 3.0
    assert contrast_ratio(palette.danger, palette.surface) >= 3.0
    assert contrast_ratio(palette.success, palette.surface) >= 3.0
    # 强调色按钮上的文字（暗色主题故意用深色字，浅色主题用白字）
    assert contrast_ratio(palette.on_accent, palette.accent) >= 4.0
    # 画布：坐标轴与曲线必须能从底色里跳出来
    assert contrast_ratio(palette.axis, palette.canvas_bg) >= 4.5


@pytest.mark.parametrize("palette", PALETTES, ids=["light", "dark"])
def test_series_colors_visible_on_canvas(palette):
    """曲线颜色只需"不是隐形的"：Okabe-Ito 的黄色 (#F0E442) 在白底上天生偏低
    （1.32:1），但它是色盲友好研究配色的标准成员、且只用于 1.6px 以上的曲线。
    这里守住下限，同时要求相邻配色不重复，避免改色时把两条曲线弄成一样。"""
    for color in palette.series:
        assert contrast_ratio(color, palette.canvas_bg) >= 1.25
    assert len(set(palette.series)) == len(palette.series)


# ---------------------------------------------------------------- 需要 Tk 的部分


@pytest.fixture(scope="module")
def tk_root():
    tk = pytest.importorskip("tkinter")
    try:
        root = tk.Tk()
    except tk.TclError:
        pytest.skip("没有可用的图形环境")
    root.withdraw()
    yield root
    try:
        root.destroy()
    except tk.TclError:
        pass


@pytest.fixture(scope="module")
def theme(tk_root):
    from spectra.ui.theme import apply_theme

    return apply_theme(tk_root, LIGHT)


def test_every_icon_draws_at_every_size(tk_root, theme):
    """61 个图标 × 4 个尺寸：都必须至少画出一个图元，未知名字安静返回空。"""
    tk = pytest.importorskip("tkinter")
    from spectra.ui import icons

    canvas = tk.Canvas(tk_root, width=200, height=200)
    for name in sorted(icons.ICON_NAMES):
        for size in (14.0, 18.0, 28.0, 64.0):
            canvas.delete("all")
            items = icons.draw_icon(canvas, name, 100, 100, size, "#2563eb")
            assert items, "图标 %s 在 %spx 没画出任何图元" % (name, size)
    canvas.delete("all")
    assert icons.draw_icon(canvas, "不存在的图标", 100, 100, 20, "#000000") == []
    assert icons.icon_exists("spectrum") and not icons.icon_exists("nope")
    canvas.destroy()


def test_widgets_construct_and_retint(tk_root, theme):
    """关键控件能创建、改状态、换主题；换主题后不抛异常。"""
    import tkinter as tk

    from spectra.ui.theme import apply_theme
    from spectra.ui.widgets import (
        Chip,
        EmptyState,
        Kbd,
        ScrollFrame,
        SectionHeader,
        SegmentedControl,
        StatTile,
        ToolButton,
    )

    frame = tk.Frame(tk_root, bg=theme.palette.surface)
    frame.pack()
    widgets = [
        ToolButton(frame, "按钮", lambda: None, theme, variant="primary", icon="open"),
        ToolButton(frame, "工具", lambda: None, theme, variant="tool", icon="wave", align="left"),
        ToolButton(frame, "危险", lambda: None, theme, variant="danger", icon="trash"),
        Chip(frame, theme, "6 条", tone="accent", icon="success"),
        Kbd(frame, theme, "Ctrl+O"),
        SegmentedControl(frame, theme, [("nm", "nm"), ("ev", "eV")], value="nm"),
        StatTile(frame, theme, "积分面积", "11.96", "a.u."),
        SectionHeader(frame, theme, "数据处理", icon="wave", count=4),
        EmptyState(frame, theme, icon="folder", title="空", hint="提示"),
        ScrollFrame(frame, theme),
    ]
    for widget in widgets:
        widget.pack()
    tk_root.update_idletasks()

    dark = apply_theme(tk_root, DARK)
    for widget in widgets:
        if hasattr(widget, "refresh_theme"):
            widget.refresh_theme(dark)
        elif hasattr(widget, "on_theme"):
            widget.on_theme(dark)
    buttons = [w for w in widgets if isinstance(w, ToolButton)]
    buttons[0].set_active(True)
    buttons[0].set_enabled(False)
    buttons[1].set_text("新文案")
    buttons[1].set_icon("baseline")
    tk_root.update_idletasks()
    for widget in widgets:
        widget.destroy()
    frame.destroy()


def test_menu_entries_measure_without_showing(tk_root, theme):
    """菜单只测排版宽度，不真的弹窗（CI/无桌面环境下也不会卡住）。"""
    from spectra.ui.menu import MenuEntry, check, item, sep, submenu

    entry = item("打开光谱文件…", lambda: None, accelerator="Ctrl+O", icon="open")
    assert isinstance(entry, MenuEntry) and entry.kind == "item"
    assert sep().kind == "sep"
    assert check("网格", None, checked=lambda: True).kind == "check"
    assert submenu("配色", [item("a")]).kind == "sub"
