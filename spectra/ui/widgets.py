"""通用视觉控件（v3）。

Tk 没有圆角，所以"现代感"靠四件事实现：
1. 1px 发丝描边 + 卡片内留白分层，绝不用立体边框；
2. 统一的状态色（hover / pressed / active / disabled），所有可点控件都有反馈；
3. 清晰的字号层级（micro → aux → body → title → emphasis → display）；
4. 自绘矢量图标（ui/icons.py），不依赖图片资源。

所有颜色都来自 ThemeContext.palette，任何控件都不写死 hex（曲线颜色除外，取 palette.series）。
每个自定义控件都实现 on_theme()/refresh_theme()，换主题时原地重刷、不重建窗口。
"""

from __future__ import annotations

import math
import tkinter as tk
from collections.abc import Callable
from tkinter import font as tkfont

from . import icons
from .colors import DEFAULT_GRADIENT, preset_for, sample_gradient
from .theme import (
    FONT_AUX,
    FONT_BODY,
    FONT_DISPLAY,
    FONT_EMPHASIS,
    FONT_MICRO,
    ThemeContext,
    mix,
)

# ================================================================ 绘制基元


def round_rect_points(
    x1: float, y1: float, x2: float, y2: float, radius: float, steps: int = 5
) -> list[float]:
    """生成圆角矩形的多边形顶点（Canvas 没有圆角原语，只能用多边形逼近）。

    每个角采样 steps+1 个点，16~24 个点即可在白底上看起来足够圆滑，
    又不像 smooth=True 那样把直边也一起拉弯。
    """
    r = max(0.0, min(float(radius), (x2 - x1) / 2.0, (y2 - y1) / 2.0))
    if r < 0.4:
        return [x1, y1, x2, y1, x2, y2, x1, y2]
    points: list[float] = []
    corners = (
        (x1 + r, y1 + r, 180.0, 270.0),  # 左上
        (x2 - r, y1 + r, 270.0, 360.0),  # 右上
        (x2 - r, y2 - r, 0.0, 90.0),  # 右下
        (x1 + r, y2 - r, 90.0, 180.0),  # 左下
    )
    for cx, cy, start, end in corners:
        for index in range(steps + 1):
            angle = math.radians(start + (end - start) * index / steps)
            points.extend((cx + r * math.cos(angle), cy + r * math.sin(angle)))
    return points


def round_rect(
    canvas: tk.Canvas,
    x1: float,
    y1: float,
    x2: float,
    y2: float,
    radius: float,
    *,
    fill: str = "",
    outline: str = "",
    width: int = 1,
    tags: tuple[str, ...] = (),
    hole: str | None = None,
) -> int:
    """在 canvas 上画一个圆角矩形，返回主图元 id。

    描边不直接用 create_polygon(outline=…)：Tk 的多点多边形描边在 1px 宽、
    坐标带小数时会把圆弧画成一截一截的虚线状（实测在按钮边框上非常明显）。
    这里改成"外轮廓实心 + 内缩一圈的底色实心"两片叠加，边缘是干净的整数像素，
    发丝线也稳定。底色默认取 canvas 自身底色（自绘控件都是"假装透明"的），
    需要覆盖在别的底色上时传 hole=。
    """
    coords = [int(round(v)) for v in round_rect_points(x1, y1, x2, y2, radius)]
    if fill:
        main = canvas.create_polygon(coords, fill=fill, outline="", tags=tags)
    else:
        main = canvas.create_polygon(coords, fill="", outline="", tags=tags)
    if outline and width > 0:
        # 闭合折线画描边：整数坐标 + round join 在 1px 下也连续，不会像多边形
        # 描边那样在圆角处断成一截一截（Tk 的多边形描边对小数坐标很敏感）。
        closed = coords + coords[:2]
        canvas.create_line(
            closed,
            fill=outline,
            width=int(max(1, width)),
            joinstyle="round",
            capstyle="round",
            tags=tags,
        )
    return main


def ellipsize(font: tkfont.Font, text: str, max_width: float) -> str:
    """按像素宽度截断文字并补省略号（列表项/路径这类长度不可控的文字用）。"""
    text = str(text or "")
    if max_width <= 0:
        return ""
    if font.measure(text) <= max_width:
        return text
    ellipsis = "…"
    if font.measure(ellipsis) > max_width:
        return ""
    low, high = 0, len(text)
    while low < high:
        mid = (low + high + 1) // 2
        if font.measure(text[:mid] + ellipsis) <= max_width:
            low = mid
        else:
            high = mid - 1
    return text[:low] + ellipsis


def parent_bg(widget: tk.Misc, fallback: str = "#ffffff") -> str:
    """取父容器底色：Canvas 自绘控件要"假装透明"，底色必须和父容器一致。"""
    try:
        return str(widget.master.cget("bg"))
    except (tk.TclError, AttributeError):
        return fallback


# ================================================================ 按钮

_VARIANTS: dict[str, dict[str, str | None]] = {
    # 实心主按钮：只用于"最主要的那个动作"
    "primary": {
        "bg": "accent",
        "fg": "on_accent",
        "border": "accent",
        "hover": "accent_hover",
        "press": "accent_press",
        "active_bg": "accent_press",
        "active_fg": "on_accent",
        "active_border": "accent_press",
    },
    # 描边次按钮：取消/确认这类平行选择
    "secondary": {
        "bg": "surface",
        "fg": "text",
        "border": "border",
        "hover": "hover",
        "press": "pressed",
        "active_bg": "accent_soft",
        "active_fg": "accent",
        "active_border": "accent",
    },
    # 幽灵按钮：常驻在标题行里的低频动作
    "ghost": {
        "bg": None,
        "fg": "text_muted",
        "border": None,
        "hover": "hover",
        "press": "pressed",
        "active_bg": "accent_soft",
        "active_fg": "accent",
        "active_border": None,
    },
    # 工具栏按钮：图标+文字、左对齐，用于处理工具列
    "tool": {
        "bg": None,
        "fg": "text",
        "border": None,
        "hover": "hover",
        "press": "pressed",
        "active_bg": "accent_soft",
        "active_fg": "accent",
        "active_border": None,
    },
    # 危险动作（清空/删除）
    "danger": {
        "bg": None,
        "fg": "danger",
        "border": None,
        "hover": "danger_soft",
        "press": "danger_soft",
        "active_bg": "danger_soft",
        "active_fg": "danger",
        "active_border": None,
    },
    "danger-solid": {
        "bg": "danger",
        "fg": "on_accent",
        "border": "danger",
        "hover": "danger",
        "press": "danger",
        "active_bg": "danger",
        "active_fg": "on_accent",
        "active_border": "danger",
    },
    # 纯文字链接
    "link": {
        "bg": None,
        "fg": "accent",
        "border": None,
        "hover": None,
        "press": None,
        "active_bg": None,
        "active_fg": "accent",
        "active_border": None,
    },
}


class ToolButton(tk.Canvas):
    """统一按钮：主/次/幽灵/工具/危险五种角色 + 圆角 + 图标 + 紧凑尺寸 + 激活态。

    尺寸、内边距、圆角都按 DPI 计算；hover / press / active / disabled / 键盘焦点
    五种状态各有配色；文字过长时按给定宽度省略，不会把布局撑破。
    """

    VARIANTS = tuple(_VARIANTS)

    def __init__(
        self,
        parent,
        text: str,
        command: Callable[[], None] | None,
        theme: ThemeContext,
        *,
        variant: str = "secondary",
        compact: bool = False,
        active: bool = False,
        width: int | None = None,
        icon: str | None = None,
        icon_only: bool = False,
        align: str = "center",
        height: int | None = None,
        tooltip: str | None = None,
        padx: int | None = None,
        pady: int | None = None,
    ):
        self.theme = theme
        self.palette = palette = theme.palette
        self.variant = variant if variant in _VARIANTS else "secondary"
        self._active = bool(active)
        self._enabled = True
        self._focused = False
        self._hovered = False
        self._pressed = False
        self._text = str(text or "")
        self._command = command
        self._width_chars = width
        self._compact = bool(compact)
        self._icon = icon
        self._icon_only = bool(icon_only) or (icon is not None and not self._text)
        self._align = "left" if align == "left" else "center"
        self._height_override = height
        self._padx_override = padx
        self._pady_override = pady
        self._tooltip_text = tooltip
        self._tooltip = None
        self._last_cfg_size: tuple[int, int] | None = None

        self._bg = parent_bg(parent, palette.surface)
        super().__init__(
            parent,
            bg=self._bg,
            bd=0,
            highlightthickness=0,
            takefocus=1,
            cursor="hand2",
        )
        self._apply_metrics()
        self.bind("<Enter>", self._on_enter, add="+")
        self.bind("<Leave>", self._on_leave, add="+")
        self.bind("<ButtonPress-1>", self._on_press, add="+")
        self.bind("<ButtonRelease-1>", self._on_release, add="+")
        self.bind("<FocusIn>", self._on_focus_in, add="+")
        self.bind("<FocusOut>", self._on_focus_out, add="+")
        self.bind("<Return>", self._on_key_activate, add="+")
        self.bind("<KP_Enter>", self._on_key_activate, add="+")
        self.bind("<space>", self._on_key_activate, add="+")
        self.bind("<Configure>", self._on_configure, add="+")
        self._redraw()

    # ---------------------------------------------------------------- 尺寸
    def _apply_metrics(self) -> None:
        """按当前字体和 DPI 重算请求尺寸，保证文字/图标不会被圆角裁掉。"""
        theme = self.theme
        size = FONT_AUX if self._compact else FONT_BODY
        self._font_tuple = theme.font(size, bold=(self.variant == "primary"))
        self._font = theme.font_obj(size, bold=(self.variant == "primary"))
        self._edge = theme.hairline
        self._radius = theme.S(6 if self._compact else 8)
        self._icon_size = float(theme.S(14 if self._compact else 16))
        self._gap = float(theme.S(6)) if (self._icon and self._text) else 0.0
        default_pad_x = 7 if self._icon_only else (8 if self._compact else 12)
        self._pad_x = theme.S(
            self._padx_override if self._padx_override is not None else default_pad_x
        )
        self._pad_y = theme.S(
            self._pady_override if self._pady_override is not None else (4 if self._compact else 6)
        )
        text_w = self._font.measure(self._text) if self._text else 0
        text_h = self._font.metrics("linespace")
        content_w = (self._icon_size if self._icon else 0.0) + self._gap + text_w
        self._content_w = float(content_w)
        req_w = content_w + 2 * (self._pad_x + self._edge)
        if self._width_chars:
            req_w = max(req_w, self._width_chars * self._font.measure("0") + 2 * self._pad_x)
        self._req_w = int(max(req_w, theme.S(26)))
        base_h = max(text_h, self._icon_size if self._icon else 0) + 2 * (self._pad_y + self._edge)
        if self._height_override is not None:
            base_h = max(base_h, theme.S(self._height_override))
        self._req_h = int(base_h)
        try:
            self.configure(width=self._req_w, height=self._req_h)
        except tk.TclError:
            pass

    @property
    def text(self) -> str:
        return self._text

    def _rgb(self, token: str | None, fallback: str | None = None) -> str | None:
        if token is None:
            return fallback
        value = getattr(self.palette, token, None)
        return str(value) if value else fallback

    def _state_colors(self) -> tuple[str, str, str | None]:
        """按 状态 > 变体 的优先级算出 (背景, 文字, 描边)。"""
        spec = _VARIANTS[self.variant]
        base_bg = self._rgb(spec["bg"], self._bg)
        base_fg = self._rgb(spec["fg"], self.palette.text) or self.palette.text
        base_border = self._rgb(spec["border"])
        if not self._enabled:
            return base_bg, self.palette.text_subtle, base_border
        if self._pressed and self._hovered:
            return (
                self._rgb(spec["press"], base_bg) or base_bg,
                base_fg,
                base_border,
            )
        if self._active:
            return (
                self._rgb(spec["active_bg"], base_bg) or base_bg,
                self._rgb(spec["active_fg"], base_fg) or base_fg,
                self._rgb(spec["active_border"], base_border),
            )
        if self._hovered:
            hover_bg = self._rgb(spec["hover"])
            hover_fg = self.palette.text if self.variant in ("ghost", "tool") else base_fg
            return (hover_bg or base_bg), hover_fg, self._rgb(spec["border"], base_border)
        return base_bg, base_fg, base_border

    # ---------------------------------------------------------------- 绘制
    def _round_points(
        x1: float, y1: float, x2: float, y2: float, r: float
    ) -> list[float]:  # noqa: N805 - 保留旧签名（类内调用）
        return round_rect_points(x1, y1, x2, y2, r)

    def _redraw(self) -> None:
        try:
            self.delete("all")
            width = self.winfo_width()
            height = self.winfo_height()
            if width <= 1:
                width = self._req_w
            if height <= 1:
                height = self._req_h
            if width < 4 or height < 4:
                return
            bg, fg, border = self._state_colors()
            radius = min(self._radius, (height - 2) / 2.0)
            if bg and bg != self._bg:
                round_rect(self, 0, 0, width, height, radius, fill=bg)
            if border and self.variant in ("secondary", "primary", "danger-solid"):
                round_rect(
                    self,
                    self._edge / 2,
                    self._edge / 2,
                    width - self._edge / 2,
                    height - self._edge / 2,
                    radius,
                    fill="",
                    outline=border,
                    width=self._edge,
                )
            start_x = self._pad_x if self._align == "left" else (width - self._content_w) / 2.0
            center_y = height / 2.0
            cursor = start_x
            if self._icon:
                icons.draw_icon(
                    self,
                    self._icon,
                    cursor + self._icon_size / 2.0,
                    center_y,
                    self._icon_size,
                    fg,
                )
                cursor += self._icon_size + self._gap
            if self._text:
                self.create_text(
                    cursor,
                    center_y,
                    text=self._text,
                    fill=fg,
                    font=self._font_tuple,
                    anchor="w",
                )
            if self._focused and self._enabled:
                round_rect(
                    self,
                    1,
                    1,
                    width - 1,
                    height - 1,
                    max(radius - 1, 2),
                    fill="",
                    outline=self.palette.focus_ring,
                    width=self.theme.S(1),
                )
        except tk.TclError:
            pass

    # ---------------------------------------------------------------- 接口
    def set_active(self, value: bool) -> None:
        value = bool(value)
        if value == self._active:
            return
        self._active = value
        self._redraw()

    def is_active(self) -> bool:
        return self._active

    def set_enabled(self, value: bool) -> None:
        value = bool(value)
        if value == self._enabled:
            return
        self._enabled = value
        try:
            self.configure(cursor="hand2" if value else "")
        except tk.TclError:
            pass
        if not value:
            self._hovered = self._pressed = False
        self._redraw()

    def is_enabled(self) -> bool:
        return self._enabled

    def set_text(self, text: str) -> None:
        text = str(text or "")
        if text == self._text:
            return
        self._text = text
        self._apply_metrics()
        self._redraw()

    def set_icon(self, icon: str | None) -> None:
        if icon == self._icon:
            return
        self._icon = icon
        self._apply_metrics()
        self._redraw()

    def set_tooltip(self, text: str | None) -> None:
        self._tooltip_text = text
        if not text and self._tooltip is not None:
            self._tooltip.hide()

    def invoke(self) -> None:
        if self._enabled and self._command is not None:
            self._command()

    def refresh_theme(self, theme: ThemeContext) -> None:
        """原地换主题：重算字体/尺寸/底色，再重绘。"""
        self.theme = theme
        self.palette = theme.palette
        self._bg = parent_bg(self, theme.palette.surface)
        try:
            self.configure(bg=self._bg)
        except tk.TclError:
            pass
        self._apply_metrics()
        self._redraw()

    # ---------------------------------------------------------------- 事件
    def _on_configure(self, event=None) -> None:
        if event is not None:
            try:
                size = (int(event.width), int(event.height))
            except (AttributeError, TypeError, ValueError):
                size = None
            if size is not None:
                if size == getattr(self, "_last_cfg_size", None):
                    return
                self._last_cfg_size = size
        self._redraw()

    def _on_enter(self, event=None) -> None:
        self._hovered = True
        self._redraw()
        if self._tooltip_text:
            if self._tooltip is None:
                self._tooltip = Tooltip(self, self.theme)
            x_root = y_root = 0
            if event is not None:
                x_root, y_root = event.x_root, event.y_root
            self._tooltip.show_after(self._tooltip_text, x_root, y_root, delay=650)

    def _on_leave(self, _event=None) -> None:
        self._hovered = False
        self._pressed = False
        self._redraw()
        if self._tooltip is not None:
            self._tooltip.hide()

    def _on_focus_in(self, _event=None) -> None:
        self._focused = True
        self._redraw()

    def _on_focus_out(self, _event=None) -> None:
        self._focused = False
        self._redraw()

    def _on_key_activate(self, _event=None):
        self.invoke()
        return "break"

    def _on_press(self, _event=None) -> None:
        if not self._enabled:
            return
        try:
            self.focus_set()
        except tk.TclError:
            pass
        self._pressed = True
        self._redraw()

    def _on_release(self, event=None) -> None:
        was_pressed = self._pressed
        self._pressed = False
        self._redraw()
        if was_pressed and self._enabled and self._inside(event):
            self.invoke()

    def _inside(self, event=None) -> bool:
        if event is None:
            return True
        try:
            return 0 <= event.x <= self.winfo_width() and 0 <= event.y <= self.winfo_height()
        except tk.TclError:
            return False


class IconButton(ToolButton):
    """只有图标的方按钮：尺寸固定、hover 有底、active 高亮，必须带 tooltip。"""

    def __init__(
        self,
        parent,
        theme: ThemeContext,
        icon: str,
        command: Callable[[], None] | None,
        *,
        variant: str = "ghost",
        size: str = "md",
        active: bool = False,
        tooltip: str | None = None,
        square: bool = True,
    ):
        self._size_kind = size if size in ("xs", "sm", "md", "lg") else "md"
        pad = {"xs": 4, "sm": 5, "md": 6, "lg": 8}[self._size_kind]
        super().__init__(
            parent,
            "",
            command,
            theme,
            variant=variant,
            compact=self._size_kind in ("xs", "sm"),
            active=active,
            icon=icon,
            icon_only=True,
            padx=pad,
            pady=pad,
            tooltip=tooltip,
        )
        if square:
            try:
                self.configure(width=self._req_h, height=self._req_h)
                self._req_w = self._req_h
            except tk.TclError:
                pass

    def _apply_metrics(self) -> None:
        super()._apply_metrics()
        if getattr(self, "_size_kind", None) and getattr(self, "_req_h", None):
            if self._icon_size:
                self._req_w = max(self._req_h, self._req_w)


class Kbd(tk.Canvas):
    """键盘快捷键标签：圆角小方块里写键名（状态栏 / 快捷键表用）。"""

    def __init__(self, parent, theme: ThemeContext, text: str, *, tone: str = "neutral"):
        self.theme = theme
        self.palette = p = theme.palette
        self._text = str(text)
        self._tone = tone
        self._font = theme.font_obj(FONT_MICRO, True, mono=True)
        self._edge = theme.hairline
        self._pad_x = theme.S(5)
        self._pad_y = theme.S(1)
        self._radius = theme.S(4)
        width = self._font.measure(self._text) + 2 * (self._pad_x + self._edge)
        height = self._font.metrics("linespace") + 2 * (self._pad_y + self._edge)
        self._bg = parent_bg(parent, p.surface)
        super().__init__(
            parent,
            width=width,
            height=height,
            bg=self._bg,
            bd=0,
            highlightthickness=0,
            takefocus=0,
        )
        self._last_cfg_size: tuple[int, int] | None = None
        self.bind("<Configure>", self._on_configure, add="+")
        self._redraw()

    def _on_configure(self, event=None) -> None:
        if event is not None:
            try:
                size = (int(event.width), int(event.height))
            except (AttributeError, TypeError, ValueError):
                size = None
            if size is not None:
                if size == self._last_cfg_size:
                    return
                self._last_cfg_size = size
        self._redraw()

    def _colors(self) -> tuple[str, str, str | None]:
        p = self.palette
        if self._tone == "accent":
            return p.accent_soft, p.accent, p.accent
        if self._tone == "on_surface":
            return p.surface, p.text_muted, p.border
        return p.chip_bg, p.chip_fg, None

    def _redraw(self) -> None:
        try:
            self.delete("all")
            width = self.winfo_width() or int(self.cget("width"))
            height = self.winfo_height() or int(self.cget("height"))
            bg, fg, border = self._colors()
            round_rect(
                self,
                self._edge / 2,
                self._edge / 2,
                width - self._edge / 2,
                height - self._edge / 2,
                self._radius,
                fill=bg,
                outline=border or "",
                width=self._edge,
            )
            self.create_text(
                width / 2.0,
                height / 2.0,
                text=self._text,
                fill=fg,
                font=self.theme.font(FONT_MICRO, True, mono=True),
            )
        except tk.TclError:
            pass

    def on_theme(self, theme: ThemeContext) -> None:
        self.theme = theme
        self.palette = theme.palette
        self._bg = parent_bg(self, theme.palette.surface)
        self._font = theme.font_obj(FONT_MICRO, True, mono=True)
        try:
            self.configure(bg=self._bg)
        except tk.TclError:
            pass
        self._redraw()


# ================================================================ 容器


class Card(tk.Frame):
    """1px 描边 + 卡片底的内容卡片；可选标题行（左侧图标、右侧操作按钮）。"""

    def __init__(
        self,
        parent,
        theme: ThemeContext,
        *,
        title: str | None = None,
        subtitle: str | None = None,
        icon: str | None = None,
        padding: int = 12,
        background: str | None = None,
        border: bool = True,
    ):
        p = theme.palette
        self._background = background
        self._bg = background or p.surface
        self._border = bool(border)
        super().__init__(
            parent,
            bg=self._bg,
            highlightbackground=p.border if border else self._bg,
            highlightthickness=theme.hairline if border else 0,
            bd=0,
        )
        self.theme = theme
        self.palette = p
        self._padding = padding
        self.pad = theme.S(padding)
        self.header: tk.Frame | None = None
        self.header_right: tk.Frame | None = None
        self.title_label: tk.Label | None = None
        self.subtitle_label: tk.Label | None = None
        self._icon_name = icon
        self._icon_canvas: tk.Canvas | None = None

        if title:
            self.header = tk.Frame(self, bg=self._bg)
            self.header.pack(fill="x", padx=self.pad, pady=(self.pad, 0))
            if icon:
                size = theme.S(16)
                self._icon_canvas = tk.Canvas(
                    self.header,
                    width=size,
                    height=size,
                    bg=self._bg,
                    bd=0,
                    highlightthickness=0,
                )
                self._icon_canvas.pack(side="left", padx=(0, theme.S(6)))
                icons.draw_icon(
                    self._icon_canvas, icon, size / 2.0, size / 2.0, float(size), p.accent
                )
            self.title_label = tk.Label(
                self.header,
                text=title,
                bg=self._bg,
                fg=p.text,
                font=theme.font(FONT_EMPHASIS, True),
                anchor="w",
            )
            self.title_label.pack(side="left")
            self.header_right = tk.Frame(self.header, bg=self._bg)
            self.header_right.pack(side="right")
            if subtitle:
                self.subtitle_label = tk.Label(
                    self,
                    text=subtitle,
                    bg=self._bg,
                    fg=p.text_muted,
                    font=theme.font(FONT_AUX),
                    anchor="w",
                )
                self.subtitle_label.pack(fill="x", padx=self.pad, pady=(theme.S(2), 0))

        self.body = tk.Frame(self, bg=self._bg)
        self.body.pack(
            fill="both",
            expand=True,
            padx=self.pad,
            pady=(theme.S(10) if title else self.pad, self.pad),
        )

    def on_theme(self, theme: ThemeContext) -> None:
        """原地换主题：卡片底色/描边/标题字号全部重配（子控件由各自 on_theme 负责）。"""
        old_surface = self.palette.surface
        self.theme = theme
        self.palette = p = theme.palette
        self.pad = theme.S(self._padding)
        self._bg = (
            p.surface
            if self._background is None or self._background == old_surface
            else self._background
        )
        try:
            self.configure(
                bg=self._bg,
                highlightbackground=p.border if self._border else self._bg,
                highlightthickness=theme.hairline if self._border else 0,
            )
            if self.header is not None:
                self.header.configure(bg=self._bg)
                self.header.pack_configure(padx=self.pad, pady=(self.pad, 0))
            if self.header_right is not None:
                self.header_right.configure(bg=self._bg)
            if self._icon_canvas is not None and self._icon_name:
                self._icon_canvas.configure(bg=self._bg)
                self._icon_canvas.delete("all")
                size = self._icon_canvas.winfo_reqwidth()
                icons.draw_icon(
                    self._icon_canvas,
                    self._icon_name,
                    size / 2.0,
                    size / 2.0,
                    float(size),
                    p.accent,
                )
            if self.title_label is not None:
                self.title_label.configure(
                    bg=self._bg, fg=p.text, font=theme.font(FONT_EMPHASIS, True)
                )
            if self.subtitle_label is not None:
                self.subtitle_label.configure(
                    bg=self._bg, fg=p.text_muted, font=theme.font(FONT_AUX)
                )
                self.subtitle_label.pack_configure(padx=self.pad)
            has_title = self.title_label is not None
            self.body.configure(bg=self._bg)
            self.body.pack_configure(
                padx=self.pad, pady=(theme.S(10) if has_title else self.pad, self.pad)
            )
        except tk.TclError:
            pass


class Divider(tk.Frame):
    """1px 分隔线（用留白+细线分层，替代 Tk 默认的立体边框）。"""

    def __init__(
        self,
        parent,
        theme: ThemeContext,
        *,
        background: str | None = None,
        orient: str = "horizontal",
    ):
        self._background = background
        self._orient = orient
        thickness = theme.hairline
        if orient == "vertical":
            super().__init__(parent, bg=background or theme.palette.border, width=thickness, bd=0)
        else:
            super().__init__(parent, bg=background or theme.palette.border, height=thickness, bd=0)

    def on_theme(self, theme: ThemeContext) -> None:
        try:
            self.configure(bg=self._background or theme.palette.border)
        except tk.TclError:
            pass


class SectionHeader(tk.Frame):
    """区块标题：小号大写感标签 + 可选计数 + 右侧插槽 + 下方发丝线。

    处理面板把工具分成了"数据处理 / 平移缩放 / 测量"三组，靠这个标题分层，
    比 v2 里直接用灰色小字清楚得多。
    """

    def __init__(
        self,
        parent,
        theme: ThemeContext,
        text: str,
        *,
        icon: str | None = None,
        count: int | None = None,
        background: str | None = None,
        hairline: bool = True,
        pad_top: int = 0,
    ):
        p = theme.palette
        self._explicit_bg = background
        self._bg = background or p.surface
        super().__init__(parent, bg=self._bg)
        self.theme = theme
        self.palette = p
        self._icon = icon
        self._text = text
        self._count = count

        self.row = tk.Frame(self, bg=self._bg)
        self.row.pack(fill="x", pady=(theme.S(pad_top), 0))
        self._icon_canvas: tk.Canvas | None = None
        if icon:
            size = theme.S(13)
            self._icon_canvas = tk.Canvas(
                self.row, width=size, height=size, bg=self._bg, bd=0, highlightthickness=0
            )
            self._icon_canvas.pack(side="left", padx=(0, theme.S(5)))
            icons.draw_icon(
                self._icon_canvas, icon, size / 2.0, size / 2.0, float(size), p.text_muted
            )
        self.label = tk.Label(
            self.row,
            text=text,
            bg=self._bg,
            fg=p.text_muted,
            font=theme.font(FONT_MICRO, True),
            anchor="w",
        )
        self.label.pack(side="left")
        self.count_label = tk.Label(
            self.row,
            text="" if count is None else str(count),
            bg=self._bg,
            fg=p.text_subtle,
            font=theme.font(FONT_MICRO),
            anchor="w",
        )
        if count is not None:
            self.count_label.pack(side="left", padx=(theme.S(5), 0))
        self.right = tk.Frame(self.row, bg=self._bg)
        self.right.pack(side="right")
        self._hairline = None
        if hairline:
            self._hairline = tk.Frame(self, bg=p.border, height=theme.hairline)
            self._hairline.pack(fill="x", pady=(theme.S(5), 0))

    def set_text(self, text: str) -> None:
        self._text = text
        try:
            self.label.configure(text=text)
        except tk.TclError:
            pass

    def set_count(self, count: int | None) -> None:
        self._count = count
        try:
            self.count_label.configure(text="" if count is None else str(count))
        except tk.TclError:
            pass

    def set_icon(self, icon: str | None) -> None:
        self._icon = icon

    def on_theme(self, theme: ThemeContext) -> None:
        old_surface = self.palette.surface
        self.theme = theme
        self.palette = p = theme.palette
        self._bg = (
            p.surface
            if self._explicit_bg is None or self._explicit_bg == old_surface
            else self._explicit_bg
        )
        try:
            self.configure(bg=self._bg)
            self.row.configure(bg=self._bg)
            self.label.configure(bg=self._bg, fg=p.text_muted, font=theme.font(FONT_MICRO, True))
            self.count_label.configure(bg=self._bg, fg=p.text_subtle)
            self.right.configure(bg=self._bg)
            if self._icon_canvas is not None and self._icon:
                self._icon_canvas.configure(bg=self._bg)
                self._icon_canvas.delete("all")
                size = self._icon_canvas.winfo_reqwidth()
                icons.draw_icon(
                    self._icon_canvas, self._icon, size / 2.0, size / 2.0, float(size), p.text_muted
                )
            if self._hairline is not None:
                self._hairline.configure(bg=p.border, height=theme.hairline)
        except tk.TclError:
            pass


class ScrollBar(tk.Canvas):
    """极细的自绘滚动条：只有一根圆角滑块，没有箭头、没有槽线。

    ttk 的 clam 滚动条带箭头和立体槽，放在卡片界面里非常"上世纪"；
    Tk 又不能改原生滚动条的样式，所以这里自绘一个，并接管目标控件的
    yscrollcommand / xscrollcommand。
    """

    def __init__(
        self,
        parent,
        theme: ThemeContext,
        *,
        orient: str = "vertical",
        thickness: int = 8,
        background: str | None = None,
    ):
        self.theme = theme
        self.palette = p = theme.palette
        self._orient = "horizontal" if orient == "horizontal" else "vertical"
        self._thickness = theme.S(thickness)
        self._bg = background or parent_bg(parent, p.surface)
        width = self._thickness if self._orient == "vertical" else 40
        height = 40 if self._orient == "vertical" else self._thickness
        super().__init__(
            parent,
            width=width,
            height=height,
            bg=self._bg,
            bd=0,
            highlightthickness=0,
            takefocus=0,
            cursor="arrow",
        )
        self._first = 0.0
        self._last = 1.0
        self._hover = False
        self._drag: dict | None = None
        self._target = None
        self._last_cfg_size: tuple[int, int] | None = None
        self.bind("<Enter>", self._on_enter, add="+")
        self.bind("<Leave>", self._on_leave, add="+")
        self.bind("<ButtonPress-1>", self._on_press, add="+")
        self.bind("<B1-Motion>", self._on_drag, add="+")
        self.bind("<ButtonRelease-1>", self._on_release, add="+")
        self.bind("<Configure>", self._on_configure, add="+")
        self.bind("<MouseWheel>", self._on_wheel, add="+")

    def _on_configure(self, event=None) -> None:
        if event is not None:
            try:
                size = (int(event.width), int(event.height))
            except (AttributeError, TypeError, ValueError):
                size = None
            if size is not None:
                if size == self._last_cfg_size:
                    return
                self._last_cfg_size = size
        self._redraw()

    # ---------------------------------------------------------------- 接口
    def attach(self, widget) -> ScrollBar:
        """接管目标控件的滚动命令（Text / Listbox / Canvas 都适用）。"""
        self._target = widget
        try:
            if self._orient == "vertical":
                widget.configure(yscrollcommand=self.set)
            else:
                widget.configure(xscrollcommand=self.set)
        except tk.TclError:
            pass
        return self

    def set(self, first, last) -> None:
        """供目标控件的 yscrollcommand 调用。"""
        try:
            self._first = float(first)
            self._last = float(last)
        except (TypeError, ValueError):
            self._first, self._last = 0.0, 1.0
        self._redraw()

    # ---------------------------------------------------------------- 交互
    def _on_enter(self, _event=None) -> None:
        self._hover = True
        self._redraw()

    def _on_leave(self, _event=None) -> None:
        self._hover = False
        self._redraw()

    def _length(self) -> float:
        return float(self.winfo_height() if self._orient == "vertical" else self.winfo_width())

    def _thumb_range(self) -> tuple[float, float]:
        total = max(self._length(), 1.0)
        start = self._first * total
        end = self._last * total
        return start, end

    def _on_press(self, event) -> None:
        start, end = self._thumb_range()
        pos = float(event.y if self._orient == "vertical" else event.x)
        if start <= pos <= end:
            self._drag = {"offset": pos - start}
        else:
            # 点空白处：滑块中心跟到指针位置
            span = max(end - start, 1.0)
            self._scroll_to_fraction((pos - span / 2.0) / max(self._length(), 1.0))
            self._drag = {"offset": span / 2.0}

    def _on_drag(self, event) -> None:
        if self._drag is None:
            return
        pos = float(event.y if self._orient == "vertical" else event.x)
        self._scroll_to_fraction((pos - self._drag["offset"]) / max(self._length(), 1.0))

    def _on_release(self, _event=None) -> None:
        self._drag = None

    def _on_wheel(self, event) -> None:
        if self._target is not None:
            try:
                if self._orient == "vertical":
                    self._target.yview_scroll(-1 if event.delta > 0 else 1, "units")
                else:
                    self._target.xview_scroll(-1 if event.delta > 0 else 1, "units")
            except tk.TclError:
                pass

    def _scroll_to_fraction(self, fraction: float) -> None:
        fraction = max(0.0, min(1.0, float(fraction)))
        if self._target is None:
            return
        try:
            if self._orient == "vertical":
                self._target.yview_moveto(fraction)
            else:
                self._target.xview_moveto(fraction)
        except tk.TclError:
            pass

    # ---------------------------------------------------------------- 绘制
    def on_theme(self, theme: ThemeContext) -> None:
        self.theme = theme
        self.palette = theme.palette
        self._thickness = theme.S(8)
        self._bg = parent_bg(self, theme.palette.surface)
        try:
            if self._orient == "vertical":
                self.configure(bg=self._bg, width=self._thickness)
            else:
                self.configure(bg=self._bg, height=self._thickness)
        except tk.TclError:
            pass
        self._redraw()

    def _redraw(self) -> None:
        try:
            self.delete("all")
            p = self.palette
            length = self._length()
            if length <= 4:
                return
            start, end = self._thumb_range()
            size = length * max(self._last - self._first, 0.06)
            start = min(max(start, 0.0), max(length - size, 0.0))
            end = start + size
            if self._last - self._first >= 0.999:
                start, end = 0.0, length
            color = p.border_strong if self._hover or self._drag else p.thumb
            thickness = self._thickness
            pad = max(1, thickness // 4)
            if self._orient == "vertical":
                x1 = self.winfo_width() - thickness + pad
                round_rect(
                    self,
                    x1,
                    start + pad,
                    x1 + thickness - 2 * pad,
                    end - pad,
                    (thickness - 2 * pad) / 2.0,
                    fill=color,
                )
            else:
                y1 = self.winfo_height() - thickness + pad
                round_rect(
                    self,
                    start + pad,
                    y1,
                    end - pad,
                    y1 + thickness - 2 * pad,
                    (thickness - 2 * pad) / 2.0,
                    fill=color,
                )
        except tk.TclError:
            pass


class ScrollFrame(tk.Frame):
    """可滚动容器：内部 body 是一个普通 Frame，放不下时出现细滚动条。

    左栏在 768 高的小屏上放不下全部处理工具，右栏的日志也可能很长；
    统一用这个容器，避免"底部按钮被窗口裁掉"。
    """

    def __init__(
        self,
        parent,
        theme: ThemeContext,
        *,
        background: str | None = None,
        scrollbar: bool = True,
        padding: int = 0,
    ):
        self.theme = theme
        p = theme.palette
        self._bg = background or parent_bg(parent, p.surface)
        self._pad = theme.S(padding)
        super().__init__(parent, bg=self._bg, bd=0, highlightthickness=0)
        self.canvas = tk.Canvas(
            self, bg=self._bg, bd=0, highlightthickness=0, takefocus=0, yscrollincrement=0
        )
        self.canvas.pack(side="left", fill="both", expand=True)
        self.bar = ScrollBar(self, theme, orient="vertical", background=self._bg)
        if scrollbar:
            self.bar.pack(side="right", fill="y")
        self.bar.attach(self.canvas)
        self.body = tk.Frame(self.canvas, bg=self._bg)
        self._window = self.canvas.create_window(0, 0, window=self.body, anchor="nw")
        self.body.bind("<Configure>", self._on_body_configure, add="+")
        self.canvas.bind("<Configure>", self._on_canvas_configure, add="+")
        self._bind_wheel(self.canvas)
        self._bind_wheel(self.body)

    # ---------------------------------------------------------------- 内部
    def _bind_wheel(self, widget) -> None:
        widget.bind("<MouseWheel>", self._on_wheel, add="+")
        widget.bind("<Button-4>", lambda _e: self._scroll(-1), add="+")
        widget.bind("<Button-5>", lambda _e: self._scroll(1), add="+")

    def bind_wheel_recursive(self) -> None:
        """新加进 body 的子控件也要能滚（面板构建完成后调用一次）。"""
        stack = [self.body]
        while stack:
            widget = stack.pop()
            self._bind_wheel(widget)
            try:
                stack.extend(widget.winfo_children())
            except tk.TclError:
                continue

    def _on_wheel(self, event):
        step = -1 if getattr(event, "delta", 0) > 0 else 1
        self._scroll(step)
        return "break"

    def _scroll(self, units: int) -> None:
        try:
            if self.body.winfo_height() > self.canvas.winfo_height():
                self.canvas.yview_scroll(units, "units")
        except tk.TclError:
            pass

    def _on_body_configure(self, _event=None) -> None:
        try:
            self.canvas.configure(scrollregion=self.canvas.bbox("all"))
        except tk.TclError:
            pass

    def _on_canvas_configure(self, event) -> None:
        try:
            self.canvas.itemconfigure(self._window, width=max(event.width, 1))
        except tk.TclError:
            pass

    def scroll_to(self, fraction: float) -> None:
        try:
            self.canvas.yview_moveto(max(0.0, min(1.0, float(fraction))))
        except tk.TclError:
            pass

    def on_theme(self, theme: ThemeContext) -> None:
        self.theme = theme
        self._bg = parent_bg(self, theme.palette.surface)
        try:
            self.configure(bg=self._bg)
            self.canvas.configure(bg=self._bg)
            self.body.configure(bg=self._bg)
        except tk.TclError:
            pass
        self.bar.on_theme(theme)


# ================================================================ 展示型控件

_TONES: dict[str, tuple[str, str, str | None]] = {
    "neutral": ("chip_bg", "chip_fg", None),
    "accent": ("accent_soft", "accent", None),
    "success": ("success_soft", "success", None),
    "warning": ("warning_soft", "warning", None),
    "danger": ("danger_soft", "danger", None),
    "outline": (None, "text_muted", "border"),
}


class Chip(tk.Canvas):
    """圆角小标签：计数、状态、锁定提示都用它（比纯文字更容易扫读）。"""

    def __init__(
        self,
        parent,
        theme: ThemeContext,
        text: str = "",
        *,
        icon: str | None = None,
        tone: str = "neutral",
        background: str | None = None,
        clickable: bool = False,
        command: Callable[[], None] | None = None,
    ):
        self.theme = theme
        self.palette = p = theme.palette
        self._text = str(text)
        self._icon = icon
        self._tone = tone if tone in _TONES else "neutral"
        self._bg = background or parent_bg(parent, p.surface)
        self._command = command
        self._font = theme.font_obj(FONT_MICRO, True)
        self._icon_size = float(theme.S(11))
        self._radius = theme.S(7)
        self._pad_x = theme.S(6)
        self._pad_y = theme.S(2)
        self._edge = theme.hairline
        super().__init__(
            parent,
            bg=self._bg,
            bd=0,
            highlightthickness=0,
            takefocus=1 if clickable else 0,
            cursor="hand2" if clickable or command else "",
        )
        self._hover = False
        self._last_cfg_size: tuple[int, int] | None = None
        self._apply_metrics()
        if command or clickable:
            self.bind("<Button-1>", lambda _e: self._invoke(), add="+")
            self.bind("<Enter>", lambda _e: self._set_hover(True), add="+")
            self.bind("<Leave>", lambda _e: self._set_hover(False), add="+")
        self.bind("<Configure>", self._on_configure, add="+")
        self._redraw()

    def _on_configure(self, event=None) -> None:
        if event is not None:
            try:
                size = (int(event.width), int(event.height))
            except (AttributeError, TypeError, ValueError):
                size = None
            if size is not None:
                if size == self._last_cfg_size:
                    return
                self._last_cfg_size = size
        self._redraw()

    def _apply_metrics(self) -> None:
        text_w = self._font.measure(self._text) if self._text else 0
        gap = self.theme.S(4) if (self._icon and self._text) else 0
        width = (
            (self._icon_size if self._icon else 0) + gap + text_w + 2 * (self._pad_x + self._edge)
        )
        height = max(self._font.metrics("linespace"), self._icon_size if self._icon else 0) + 2 * (
            self._pad_y + self._edge
        )
        self._req_w = max(int(width), self.theme.S(18))
        self._req_h = max(int(height), self.theme.S(16))
        try:
            self.configure(width=self._req_w, height=self._req_h)
        except tk.TclError:
            pass

    def _colors(self) -> tuple[str, str, str | None]:
        bg_token, fg_token, border_token = _TONES[self._tone]
        bg = getattr(self.palette, bg_token) if bg_token else self._bg
        fg = getattr(self.palette, fg_token, self.palette.text)
        border = getattr(self.palette, border_token) if border_token else None
        if self._hover and self._tone == "outline":
            bg = self.palette.hover
        return bg, fg, border

    def _redraw(self) -> None:
        try:
            self.delete("all")
            width = self.winfo_width()
            height = self.winfo_height()
            if width <= 1:
                width = self._req_w
            if height <= 1:
                height = self._req_h
            if width < 4 or height < 4:
                return
            bg, fg, border = self._colors()
            radius = height / 2.0
            round_rect(
                self,
                self._edge / 2,
                self._edge / 2,
                width - self._edge / 2,
                height - self._edge / 2,
                radius,
                fill=bg,
                outline=border or "",
                width=self._edge,
            )
            cursor = self._pad_x
            center_y = height / 2.0
            if self._icon:
                icons.draw_icon(
                    self, self._icon, cursor + self._icon_size / 2.0, center_y, self._icon_size, fg
                )
                cursor += self._icon_size + self.theme.S(4)
            if self._text:
                self.create_text(
                    cursor,
                    center_y,
                    text=self._text,
                    fill=fg,
                    font=self.theme.font(FONT_MICRO, True),
                    anchor="w",
                )
        except tk.TclError:
            pass

    def _set_hover(self, value: bool) -> None:
        self._hover = value
        self._redraw()

    def _invoke(self) -> None:
        if self._command is not None:
            self._command()

    def set_text(self, text: str) -> None:
        text = str(text)
        if text == self._text:
            return
        self._text = text
        self._apply_metrics()
        self._redraw()

    def set_tone(self, tone: str) -> None:
        tone = tone if tone in _TONES else "neutral"
        if tone == self._tone:
            return
        self._tone = tone
        self._redraw()

    def set_icon(self, icon: str | None) -> None:
        if icon == self._icon:
            return
        self._icon = icon
        self._apply_metrics()
        self._redraw()

    def on_theme(self, theme: ThemeContext) -> None:
        self.theme = theme
        self.palette = theme.palette
        self._bg = parent_bg(self, theme.palette.surface)
        self._font = theme.font_obj(FONT_MICRO, True)
        self._icon_size = float(theme.S(11))
        self._radius = theme.S(7)
        self._pad_x = theme.S(6)
        self._pad_y = theme.S(2)
        self._edge = theme.hairline
        try:
            self.configure(bg=self._bg)
        except tk.TclError:
            pass
        self._apply_metrics()
        self._redraw()


class StatTile(tk.Canvas):
    """测量结果小卡片：一行说明 + 一行大数字（单位小字跟在后面）。

    右栏的"最近结果"以前是一段等宽文本，数值和名称混在一起很难扫读；
    改成指标卡片后，用户一眼能看到"积分面积 11.96""FWHM 17.638 nm"。
    """

    def __init__(
        self,
        parent,
        theme: ThemeContext,
        caption: str = "",
        value: str = "—",
        unit: str = "",
        *,
        footnote: str = "",
        height: int = 64,
        tone: str = "neutral",
        background: str | None = None,
    ):
        self.theme = theme
        self.palette = p = theme.palette
        self._caption = caption
        self._value = value
        self._unit = unit
        self._footnote = footnote
        self._tone = tone
        self._base_height = height
        self._bg = background or parent_bg(parent, p.surface)
        super().__init__(
            parent,
            bg=self._bg,
            height=theme.S(height),
            bd=0,
            highlightthickness=0,
            takefocus=0,
        )
        self._cap_font = theme.font_obj(FONT_MICRO, True)
        self._val_font = theme.font_obj(FONT_DISPLAY, False, mono=True)
        self._unit_font = theme.font_obj(FONT_AUX)
        self._note_font = theme.font_obj(FONT_MICRO)
        self._last_cfg_size: tuple[int, int] | None = None
        self.bind("<Configure>", self._on_configure, add="+")

    def _on_configure(self, event=None) -> None:
        if event is not None:
            try:
                size = (int(event.width), int(event.height))
            except (AttributeError, TypeError, ValueError):
                size = None
            if size is not None:
                if size == self._last_cfg_size:
                    return
                self._last_cfg_size = size
        self._redraw()

    def set_data(
        self,
        *,
        caption: str | None = None,
        value: str | None = None,
        unit: str | None = None,
        footnote: str | None = None,
        tone: str | None = None,
    ) -> None:
        if caption is not None:
            self._caption = caption
        if value is not None:
            self._value = value
        if unit is not None:
            self._unit = unit
        if footnote is not None:
            self._footnote = footnote
        if tone is not None:
            self._tone = tone
        self._redraw()

    def _accent(self) -> str:
        p = self.palette
        return {
            "accent": p.accent,
            "success": p.success,
            "warning": p.warning,
            "danger": p.danger,
        }.get(self._tone, p.text)

    def _redraw(self) -> None:
        try:
            self.delete("all")
            p = self.palette
            width = self.winfo_width()
            if width <= 1:
                width = self.winfo_reqwidth()
            height = self.winfo_height()
            if height <= 1:
                height = self.theme.S(self._base_height)
            if width < 8 or height < 8:
                return
            edge = self.theme.hairline
            round_rect(
                self,
                edge / 2,
                edge / 2,
                width - edge / 2,
                height - edge / 2,
                self.theme.S(8),
                fill=p.surface_sunken,
                outline=p.border,
                width=edge,
            )
            pad_x = self.theme.S(10)
            self.create_text(
                pad_x,
                self.theme.S(9),
                text=self._caption,
                fill=p.text_muted,
                font=self.theme.font(FONT_MICRO, True),
                anchor="nw",
            )
            if self._footnote:
                self.create_text(
                    width - pad_x,
                    self.theme.S(10),
                    text=self._footnote,
                    fill=p.text_subtle,
                    font=self.theme.font(FONT_MICRO),
                    anchor="ne",
                )
            value_y = height - self.theme.S(9)
            item = self.create_text(
                pad_x,
                value_y,
                text=self._value,
                fill=self._accent(),
                font=self.theme.font(FONT_DISPLAY, False, mono=True),
                anchor="sw",
            )
            if self._unit:
                bbox = self.bbox(item)
                if bbox:
                    self.create_text(
                        bbox[2] + self.theme.S(4),
                        value_y,
                        text=self._unit,
                        fill=p.text_muted,
                        font=self.theme.font(FONT_AUX),
                        anchor="sw",
                    )
        except tk.TclError:
            pass

    def on_theme(self, theme: ThemeContext) -> None:
        self.theme = theme
        self.palette = theme.palette
        self._bg = parent_bg(self, theme.palette.surface)
        try:
            self.configure(bg=self._bg, height=theme.S(self._base_height))
        except tk.TclError:
            pass
        self._redraw()


class EmptyState(tk.Frame):
    """空状态占位：图标 + 标题 + 一句提示（可选一个行动按钮）。

    "没有数据"不该只是一片空白：告诉用户下一步能做什么。
    """

    def __init__(
        self,
        parent,
        theme: ThemeContext,
        *,
        icon: str = "spectrum",
        title: str = "",
        hint: str = "",
        action: str | None = None,
        action_command: Callable[[], None] | None = None,
        background: str | None = None,
        icon_size: int = 28,
        compact: bool = False,
    ):
        p = theme.palette
        self._explicit_bg = background
        self._bg = background or parent_bg(parent, p.surface)
        super().__init__(parent, bg=self._bg)
        self.theme = theme
        self.palette = p
        self._icon = icon
        self._icon_size = theme.S(icon_size)
        self._compact = compact

        self._icon_canvas = tk.Canvas(
            self,
            width=self._icon_size,
            height=self._icon_size,
            bg=self._bg,
            bd=0,
            highlightthickness=0,
        )
        self._icon_canvas.pack(pady=(theme.S(6 if compact else 18), theme.S(8)))
        self.title_label = tk.Label(
            self,
            text=title,
            bg=self._bg,
            fg=p.text,
            font=theme.font(FONT_BODY, True),
            anchor="center",
            justify="center",
        )
        self.title_label.pack()
        self.hint_label = tk.Label(
            self,
            text=hint,
            bg=self._bg,
            fg=p.text_muted,
            font=theme.font(FONT_AUX),
            anchor="center",
            justify="center",
            wraplength=theme.S(210),
        )
        self.hint_label.pack(pady=(theme.S(4), 0))
        self.bind("<Configure>", self._on_configure, add="+")
        self.action_button: ToolButton | None = None
        if action and action_command is not None:
            self.action_button = ToolButton(
                self, action, action_command, theme, variant="secondary", compact=True
            )
            self.action_button.pack(pady=(theme.S(12), 0))
        self._paint_icon()

    def _on_configure(self, event) -> None:
        """提示文字的折行宽度跟随可用宽度，避免窄栏里出现"一个字一行"。"""
        try:
            wrap = max(self.theme.S(150), int(event.width) - self.theme.S(28))
            if int(self.hint_label.cget("wraplength")) != wrap:
                self.hint_label.configure(wraplength=wrap)
        except (tk.TclError, AttributeError):
            pass

    def _paint_icon(self) -> None:
        try:
            self._icon_canvas.delete("all")
            color = mix(self.palette.text_subtle, self.palette.surface, 0.15)
            icons.draw_icon(
                self._icon_canvas,
                self._icon,
                self._icon_size / 2.0,
                self._icon_size / 2.0,
                float(self._icon_size),
                color,
            )
        except tk.TclError:
            pass

    def set_texts(self, *, title: str | None = None, hint: str | None = None) -> None:
        try:
            if title is not None:
                self.title_label.configure(text=title)
            if hint is not None:
                self.hint_label.configure(text=hint)
        except tk.TclError:
            pass

    def set_icon(self, icon: str) -> None:
        self._icon = icon
        self._paint_icon()

    def on_theme(self, theme: ThemeContext) -> None:
        old_surface = self.palette.surface
        self.theme = theme
        self.palette = p = theme.palette
        self._bg = (
            p.surface
            if self._explicit_bg is None or self._explicit_bg == old_surface
            else self._explicit_bg
        )
        try:
            self.configure(bg=self._bg)
            self._icon_canvas.configure(bg=self._bg)
            self.title_label.configure(bg=self._bg, fg=p.text, font=theme.font(FONT_BODY, True))
            self.hint_label.configure(
                bg=self._bg,
                fg=p.text_muted,
                font=theme.font(FONT_AUX),
                wraplength=theme.S(210),
            )
            if self.action_button is not None:
                self.action_button.refresh_theme(theme)
        except tk.TclError:
            pass
        self._paint_icon()


class ColorDot(tk.Canvas):
    """颜色圆点：让列表项与画布曲线的颜色一眼对应。"""

    def __init__(
        self,
        parent,
        theme: ThemeContext,
        color: str,
        *,
        size: int = 8,
        background: str | None = None,
        ring: bool = False,
    ):
        self._size = theme.S(size)
        pad = theme.S(3)
        self._ring = ring
        super().__init__(
            parent,
            width=self._size + pad * 2,
            height=self._size + pad * 2,
            bg=background or parent_bg(parent, theme.palette.surface),
            highlightthickness=0,
            bd=0,
        )
        self._pad = pad
        self._item = self.create_oval(
            pad, pad, pad + self._size, pad + self._size, fill=color, outline=""
        )
        self._color = color

    def set_color(self, color: str) -> None:
        self._color = color
        try:
            self.itemconfigure(self._item, fill=color)
        except tk.TclError:
            pass


class CollapsibleSection(tk.Frame):
    """可折叠分组：标题行常驻，正文随箭头展开/收起。"""

    def __init__(
        self,
        parent,
        theme: ThemeContext,
        title: str,
        *,
        expanded: bool = True,
        on_toggle: Callable[[bool], None] | None = None,
        background: str | None = None,
    ):
        p = theme.palette
        self._explicit_bg = background
        self._bg = background or p.surface
        super().__init__(parent, bg=self._bg)
        self.theme = theme
        self.palette = p
        self._expanded = True
        self._on_toggle = on_toggle

        self.header = tk.Frame(self, bg=self._bg)
        self.header.pack(fill="x")
        self._chevron = tk.Canvas(
            self.header,
            width=theme.S(14),
            height=theme.S(16),
            bg=self._bg,
            bd=0,
            highlightthickness=0,
        )
        self._chevron.pack(side="left")
        self.title_label = tk.Label(
            self.header,
            text=title,
            bg=self._bg,
            fg=p.text,
            font=theme.font(FONT_BODY, True),
            anchor="w",
        )
        self.title_label.pack(side="left")
        self.header_right = tk.Frame(self.header, bg=self._bg)
        self.header_right.pack(side="right")

        self.body = tk.Frame(self, bg=self._bg)
        for widget in (self.header, self.title_label):
            widget.bind("<Button-1>", lambda _e: self.toggle())
            widget.configure(cursor="hand2")
        self._chevron.bind("<Button-1>", lambda _e: self.toggle())
        self._chevron.configure(cursor="hand2")
        self.set_expanded(expanded)

    def _paint_chevron(self) -> None:
        try:
            self._chevron.delete("all")
            size = float(self._chevron.winfo_reqwidth())
            icons.draw_icon(
                self._chevron,
                "chevron-down" if self._expanded else "chevron-right",
                size / 2.0,
                self._chevron.winfo_reqheight() / 2.0,
                float(self.theme.S(13)),
                self.palette.text_muted,
            )
        except tk.TclError:
            pass

    def set_expanded(self, expanded: bool) -> None:
        expanded = bool(expanded)
        changed = expanded != self._expanded
        self._expanded = expanded
        self._paint_chevron()
        if expanded:
            self.body.pack(fill="both", expand=True, pady=(self.theme.S(6), 0))
        else:
            self.body.pack_forget()
        if changed and self._on_toggle:
            self._on_toggle(expanded)

    def is_expanded(self) -> bool:
        return self._expanded

    def on_theme(self, theme: ThemeContext) -> None:
        old_surface = self.palette.surface
        self.theme = theme
        self.palette = p = theme.palette
        self._bg = (
            p.surface
            if self._explicit_bg is None or self._explicit_bg == old_surface
            else self._explicit_bg
        )
        try:
            self.configure(bg=self._bg)
            self.header.configure(bg=self._bg)
            self.header_right.configure(bg=self._bg)
            self.body.configure(bg=self._bg)
            self._chevron.configure(bg=self._bg)
            self.title_label.configure(bg=self._bg, fg=p.text, font=theme.font(FONT_BODY, True))
        except tk.TclError:
            pass
        self._paint_chevron()

    def toggle(self) -> None:
        self.set_expanded(not self._expanded)


# ================================================================ 分段控件


class SegmentedControl(tk.Canvas):
    """圆角分段选择器（nm/eV 等互斥选项），与 ToolButton 同一套配色。

    现代做法是"灰槽 + 白色滑块"，比整块填强调色更克制，也不抢画布的注意力。
    """

    def __init__(
        self,
        parent,
        theme: ThemeContext,
        options: list[tuple[str, str]],
        value: str | None = None,
        command: Callable[[str], None] | None = None,
        *,
        compact: bool = True,
    ):
        self.theme = theme
        self.palette = p = theme.palette
        self._command = command
        self._value = value if value is not None else (options[0][0] if options else "")
        self._segments = list(options)
        self._compact = compact
        self._buttons: dict[str, int] = {
            val: index for index, (val, _label) in enumerate(self._segments)
        }
        self._hover: str | None = None
        self._font_size = FONT_AUX if compact else FONT_BODY
        self._bg = parent_bg(parent, p.surface)
        super().__init__(
            parent,
            bg=self._bg,
            bd=0,
            highlightthickness=0,
            takefocus=0,
            cursor="hand2",
        )
        self._apply_metrics()
        self.bind("<Button-1>", self._on_click)
        self.bind("<Motion>", self._on_motion)
        self.bind("<Leave>", self._on_leave)
        self.bind("<Configure>", self._on_configure)
        self._redraw()

    def _apply_metrics(self) -> None:
        theme = self.theme
        self._pad_x = theme.S(10 if self._compact else 14)
        self._edge = theme.hairline
        self._radius = theme.S(7)
        self._font = theme.font_obj(self._font_size)
        self._bold = theme.font_obj(self._font_size, True)
        self._widths = [
            max(self._font.measure(label), self._bold.measure(label)) + 2 * self._pad_x
            for _val, label in self._segments
        ]
        self._req_w = max(sum(self._widths) + 2 * self._edge, theme.S(40))
        self._req_h = max(
            self._font.metrics("linespace") + 2 * (theme.S(3 if self._compact else 5) + self._edge),
            theme.S(24),
        )
        try:
            self.configure(width=self._req_w, height=self._req_h)
        except tk.TclError:
            pass

    def _segment_at(self, x: float) -> str | None:
        cursor = self._edge
        for value, width in zip((val for val, _ in self._segments), self._widths):
            if cursor <= x < cursor + width:
                return value
            cursor += width
        return None

    def _on_click(self, event) -> None:
        value = self._segment_at(float(event.x))
        if value is None or value == self._value:
            return
        self._value = value
        self._redraw()
        if self._command:
            self._command(value)

    def _on_motion(self, event) -> None:
        value = self._segment_at(float(event.x))
        if value == self._value:
            value = None
        if value != self._hover:
            self._hover = value
            self._redraw()

    def _on_leave(self, _event=None) -> None:
        if self._hover is not None:
            self._hover = None
            self._redraw()

    def _on_configure(self, event=None) -> None:
        if event is not None:
            try:
                size = (int(event.width), int(event.height))
            except (AttributeError, TypeError, ValueError):
                size = None
            if size is not None:
                if size == getattr(self, "_last_cfg_size", None):
                    return
                self._last_cfg_size = size
        self._redraw()

    def _redraw(self) -> None:
        try:
            self.delete("all")
            p = self.palette
            width = self.winfo_width()
            height = self.winfo_height()
            if width <= 1:
                width = self._req_w
            if height <= 1:
                height = self._req_h
            if width < 4 or height < 4:
                return
            edge = self._edge
            radius = height / 2.0
            round_rect(
                self,
                edge / 2,
                edge / 2,
                width - edge / 2,
                height - edge / 2,
                radius,
                fill=p.chip_bg,
                outline=p.border,
                width=edge,
            )
            cursor = edge
            inner = edge + max(1, self.theme.S(1))
            for value, seg_width in zip((val for val, _ in self._segments), self._widths):
                selected = value == self._value
                hovered = value == self._hover
                if selected or hovered:
                    fill = p.accent_soft if selected else p.hover
                    round_rect(
                        self,
                        cursor + inner,
                        inner,
                        cursor + seg_width - inner,
                        height - inner,
                        max(radius - inner, 2),
                        fill=fill,
                        outline="",
                    )
                label = next(lbl for val, lbl in self._segments if val == value)
                self.create_text(
                    cursor + seg_width / 2.0,
                    height / 2.0,
                    text=label,
                    fill=p.accent if selected else p.text_muted,
                    font=(
                        self.theme.font(self._font_size, True)
                        if selected
                        else self.theme.font(self._font_size)
                    ),
                )
                cursor += seg_width
        except tk.TclError:
            pass

    def on_theme(self, theme: ThemeContext) -> None:
        """原地换主题：重算字体、内边距、背景与配色。"""
        self.theme = theme
        self.palette = theme.palette
        self._bg = parent_bg(self, theme.palette.surface)
        try:
            self.configure(bg=self._bg)
        except (tk.TclError, AttributeError):
            pass
        self._apply_metrics()
        self._redraw()

    def get(self) -> str:
        return self._value

    def set(self, value: str, notify: bool = False) -> None:
        if value not in self._buttons or value == self._value:
            return
        self._value = value
        self._redraw()
        if notify and self._command:
            self._command(value)


# ================================================================ 浮层


class Toast:
    """非模态提示：右下角浮层，2.3s 后淡出。

    用独立 Toplevel 而不是画在窗口内：不占布局、不会把状态栏挤走；
    用 -alpha 做淡出（Tk 唯一稳定的透明度通道）。
    """

    ICONS = {"success": "success", "danger": "error", "warning": "warning", "info": "info"}

    def __init__(self, root: tk.Misc, theme: ThemeContext):
        self.root = root
        self.theme = theme
        self._win: tk.Toplevel | None = None
        self._fade_job: str | None = None
        self._alpha_ok = True  # 远程桌面 / 部分窗口管理器不支持 -alpha 时退化为实心

    def set_theme(self, theme: ThemeContext) -> None:
        """原地换主题：Toast 是每次 show 现建的，换主题只需要更新配色引用。"""
        self.theme = theme

    def show(self, message: str, kind: str = "success", duration: int = 2300) -> None:
        if not message:
            return
        p = self.theme.palette
        theme = self.theme
        accent = {
            "success": p.success,
            "danger": p.danger,
            "warning": p.warning,
            "info": p.accent,
        }.get(kind, p.accent)
        fg = p.text
        self._destroy()
        try:
            font = theme.font_obj(FONT_AUX, True)
            text_width = font.measure(message)
            wrap = theme.S(420)
            pad_x = theme.S(14)
            icon_size = float(theme.S(15))
            gap = theme.S(9)
            max_text = min(text_width, wrap)
            width = int(pad_x * 2 + icon_size + gap + max_text) + theme.S(4)
            height = int(font.metrics("linespace") + theme.S(20))
            win = tk.Toplevel(self.root)
            win.overrideredirect(True)
            try:
                win.attributes("-topmost", True)
            except tk.TclError:
                pass
            # 没有 alpha 通道时别硬设：Toast 就实心显示，到点直接销毁（不发虚、不闪）
            self._alpha_ok = self._enable_alpha(win, 0.97)
            canvas = tk.Canvas(
                win,
                width=width,
                height=height,
                bg=p.surface,
                bd=0,
                highlightthickness=0,
            )
            canvas.pack(fill="both", expand=True)
            radius = theme.S(9)
            round_rect(
                canvas,
                0,
                0,
                width,
                height,
                radius,
                fill=p.surface,
                outline=(p.border if self._alpha_ok else p.border_strong),
                width=theme.hairline,
            )
            # 左侧一条 3px 状态色，作为"这是哪类提示"的色标
            round_rect(
                canvas,
                0,
                height * 0.28,
                theme.S(3),
                height * 0.72,
                1,
                fill=accent,
            )
            icons.draw_icon(
                canvas,
                self.ICONS.get(kind, "info"),
                pad_x + icon_size / 2.0,
                height / 2.0,
                icon_size,
                accent,
            )
            canvas.create_text(
                pad_x + icon_size + gap,
                height / 2.0,
                text=message,
                fill=fg,
                font=theme.font(FONT_AUX, True),
                anchor="w",
            )
            win.update_idletasks()
            self._position(win)
            self._win = win
            if self._alpha_ok:
                self._fade_job = win.after(max(600, int(duration)), self._fade, 0)
            else:
                # 实心 Toast：停留 duration 后直接关掉
                self._fade_job = win.after(max(600, int(duration)), self._finish_solid)
        except tk.TclError:
            self._win = None

    @staticmethod
    def _enable_alpha(win: tk.Toplevel, value: float) -> bool:
        """尝试打开窗口透明度；不支持时返回 False（远程桌面常见）。"""
        try:
            win.attributes("-alpha", value)
            return True
        except tk.TclError:
            return False

    def _finish_solid(self) -> None:
        """无 alpha 环境：不做淡出，停留时间到了直接销毁。"""
        self._fade_job = None
        self._destroy()

    def _position(self, win: tk.Toplevel) -> None:
        try:
            self.root.update_idletasks()
            rx, ry = self.root.winfo_rootx(), self.root.winfo_rooty()
            rw, rh = self.root.winfo_width(), self.root.winfo_height()
            w, h = win.winfo_reqwidth(), win.winfo_reqheight()
            x = rx + max(rw - w - self.theme.S(24), self.theme.S(12))
            y = ry + max(rh - h - self.theme.S(44), self.theme.S(12))
            win.geometry("+%d+%d" % (int(x), int(y)))
        except tk.TclError:
            pass

    def _fade(self, step: int) -> None:
        if self._win is None:
            return
        if not self._alpha_ok:
            self._destroy()
            return
        steps = 8
        if step >= steps:
            self._destroy()
            return
        try:
            self._win.attributes("-alpha", max(0.03, 0.97 * (1.0 - (step + 1) / steps)))
            self._fade_job = self._win.after(30, self._fade, step + 1)
        except tk.TclError:
            self._destroy()

    def _destroy(self) -> None:
        if self._fade_job is not None and self._win is not None:
            try:
                self._win.after_cancel(self._fade_job)
            except tk.TclError:
                pass
            self._fade_job = None
        if self._win is not None:
            try:
                self._win.destroy()
            except tk.TclError:
                pass
            self._win = None


class Tooltip:
    """轻量悬停提示：延迟出现、不抢焦点，只用于补全被截断的名称或解释图标。"""

    def __init__(self, widget, theme: ThemeContext):
        self.widget = widget
        self.theme = theme
        self._job = None
        self._win = None
        self._text = ""
        self._pos = (0, 0)

    def show_after(self, text: str, x_root: int, y_root: int, delay: int = 500) -> None:
        if not text:
            self.hide()
            return
        if self._text == text and (self._win is not None or self._job is not None):
            return
        self.hide()
        self._text = text
        self._pos = (int(x_root), int(y_root))
        try:
            self._job = self.widget.after(delay, self._show)
        except tk.TclError:
            self._job = None

    def hide(self) -> None:
        if self._job is not None:
            try:
                self.widget.after_cancel(self._job)
            except tk.TclError:
                pass
            self._job = None
        self._text = ""
        self._destroy()

    def on_theme(self, theme: ThemeContext) -> None:
        self.theme = theme
        self._destroy()

    def _show(self) -> None:
        self._job = None
        if self._win is not None or not self._text:
            return
        p = self.theme.palette
        theme = self.theme
        try:
            font = theme.font_obj(FONT_AUX)
            text_w = font.measure(self._text)
            wrap = theme.S(360)
            display = self._text
            if text_w > wrap:
                # 太长的提示按宽度折行（Tooltip 不滚动）
                display = self._wrap(self._text, font, wrap)
                text_w = min(wrap, max(font.measure(line) for line in display.splitlines()))
            pad_x, pad_y = theme.S(9), theme.S(6)
            width = int(text_w) + 2 * pad_x
            lines = display.count("\n") + 1
            height = int(font.metrics("linespace") * lines + 2 * pad_y)
            win = tk.Toplevel(self.widget)
            win.overrideredirect(True)
            try:
                win.attributes("-topmost", True)
            except tk.TclError:
                pass
            canvas = tk.Canvas(
                win, width=width, height=height, bg=p.overlay_bg, bd=0, highlightthickness=0
            )
            canvas.pack()
            round_rect(
                canvas,
                0,
                0,
                width,
                height,
                theme.S(6),
                fill=p.overlay_bg,
                outline=p.border_strong,
                width=theme.hairline,
            )
            canvas.create_text(
                pad_x,
                height / 2.0,
                text=display,
                fill=p.text,
                font=theme.font(FONT_AUX),
                anchor="w",
                justify="left",
            )
            win.update_idletasks()
            x, y = self._pos
            x += theme.S(12)
            y += theme.S(20)
            sw, sh = win.winfo_screenwidth(), win.winfo_screenheight()
            x = min(max(0, x), max(0, sw - width - 4))
            y = min(max(0, y), max(0, sh - height - 4))
            win.geometry("+%d+%d" % (x, y))
            self._win = win
        except tk.TclError:
            self._win = None

    @staticmethod
    def _wrap(text: str, font: tkfont.Font, width: int) -> str:
        lines, current = [], ""
        for char in str(text):
            if font.measure(current + char) > width and current:
                lines.append(current)
                current = char
            else:
                current += char
        if current:
            lines.append(current)
        return "\n".join(lines)

    def _destroy(self) -> None:
        if self._win is not None:
            try:
                self._win.destroy()
            except tk.TclError:
                pass
            self._win = None


# ================================================================ 渐变取色条


class GradientStrip(tk.Canvas):
    """渐变取色条：点击/拖动/方向键选择位置。

    只读展示时传 interactive=False；在预设卡片中再关闭游标
    show_marker=False，避免与 ui.colors 的卡片边框重叠。
    """

    def __init__(
        self,
        parent,
        theme: ThemeContext,
        preset: str = DEFAULT_GRADIENT,
        *,
        height: int = 28,
        interactive: bool = True,
        show_marker: bool = True,
        reverse: bool = False,
        value: float = 0.5,
        on_change: Callable[[float], None] | None = None,
    ):
        self.theme = theme
        self.palette = p = theme.palette
        self._preset = preset_for(preset).key
        self._interactive = bool(interactive)
        self._show_marker = bool(show_marker)
        self._reverse = bool(reverse)
        self._value = max(0.0, min(1.0, float(value)))
        self._on_change = on_change
        self._base_height = height
        self._height = theme.S(height)
        try:
            canvas_bg = parent.cget("bg")
        except tk.TclError:
            canvas_bg = p.surface
        super().__init__(
            parent,
            bg=canvas_bg,
            height=self._height,
            bd=0,
            highlightthickness=1,
            highlightbackground=p.border,
            highlightcolor=p.accent,
            takefocus=1 if self._interactive else 0,
            cursor="hand2" if self._interactive else "",
        )
        self.bind("<Configure>", self._on_configure)
        if self._interactive:
            self.bind("<Button-1>", self._on_click)
            self.bind("<B1-Motion>", self._on_drag)
            self.bind("<Left>", lambda _e: self._nudge(-1))
            self.bind("<Right>", lambda _e: self._nudge(1))
            self.bind("<Home>", lambda _e: self._nudge(-999))
            self.bind("<End>", lambda _e: self._nudge(999))
        self.after_idle(self._redraw)

    # ---------------------------------------------------------------- 接口
    def get(self) -> float:
        return self._value

    def color(self) -> str:
        position = 1.0 - self._value if self._reverse else self._value
        return sample_gradient(self._preset, position)

    def set_value(self, value: float, notify: bool = False) -> None:
        self._value = max(0.0, min(1.0, float(value)))
        self._draw_marker()
        if notify and self._on_change is not None:
            self._on_change(self._value)

    def set_preset(self, preset: str) -> None:
        key = preset_for(preset).key
        if key == self._preset:
            return
        self._preset = key
        self._draw_gradient()
        self._draw_marker()

    def set_reverse(self, reverse: bool) -> None:
        reverse = bool(reverse)
        if reverse == self._reverse:
            return
        self._reverse = reverse
        self._draw_gradient()
        self._draw_marker()

    def on_theme(self, theme: ThemeContext) -> None:
        self.theme = theme
        self.palette = p = theme.palette
        self._height = theme.S(self._base_height)
        try:
            self.configure(
                bg=self.master.cget("bg"),
                height=self._height,
                highlightbackground=p.border,
                highlightcolor=p.accent,
            )
        except tk.TclError:
            pass
        self._redraw()

    # ---------------------------------------------------------------- 绘制
    def _on_configure(self, event=None) -> None:
        if event is not None:
            try:
                size = (int(event.width), int(event.height))
            except (AttributeError, TypeError, ValueError):
                size = None
            if size is not None:
                if size == getattr(self, "_last_cfg_size", None):
                    return
                self._last_cfg_size = size
        self._redraw()

    def _redraw(self) -> None:
        self._draw_gradient()
        self._draw_marker()

    def _draw_gradient(self) -> None:
        try:
            self.delete("grad")
            w = self.winfo_width()
            h = self.winfo_height()
            if w <= 2 or h <= 2:
                w = max(self.winfo_reqwidth(), 40)
                h = max(self.winfo_reqheight(), 16)
            bands = max(48, min(160, int(w)))
            for index in range(bands):
                x1 = w * index / bands
                x2 = w * (index + 1) / bands + 0.6
                position = index / max(bands - 1, 1)
                if self._reverse:
                    position = 1.0 - position
                color = sample_gradient(self._preset, position)
                self.create_rectangle(x1, 0, x2, h, fill=color, outline="", tags=("grad",))
        except tk.TclError:
            pass

    def _draw_marker(self) -> None:
        try:
            self.delete("marker")
            if not self._show_marker:
                return
            w = self.winfo_width()
            h = self.winfo_height()
            if w <= 2:
                w = max(self.winfo_reqwidth(), 40)
            if h <= 2:
                h = max(self.winfo_reqheight(), 16)
            x = self._x_for_t(self._value)
            self.create_line(x, 1, x, h - 1, fill="#0b1220", width=3, tags=("marker",))
            self.create_line(x, 1, x, h - 1, fill="#ffffff", width=1, tags=("marker",))
            self.create_polygon(
                x - 4,
                h - 7,
                x + 4,
                h - 7,
                x,
                h - 2,
                fill="#ffffff",
                outline="#0b1220",
                width=1,
                tags=("marker",),
            )
        except tk.TclError:
            pass

    def _x_for_t(self, value: float) -> float:
        w = self.winfo_width()
        if w <= 2:
            w = max(self.winfo_reqwidth(), 40)
        value = max(0.0, min(1.0, float(value)))
        if self._reverse:
            value = 1.0 - value
        return 2.0 + value * max(w - 4.0, 1.0)

    def _t_for_x(self, x: float) -> float:
        w = self.winfo_width()
        if w <= 4:
            w = max(self.winfo_reqwidth(), 40)
        return max(0.0, min(1.0, (float(x) - 2.0) / max(w - 4.0, 1.0)))

    # ---------------------------------------------------------------- 事件
    def _on_click(self, event) -> None:
        try:
            self.focus_set()
        except tk.TclError:
            pass
        self.set_value(self._t_for_x(event.x), notify=True)

    def _on_drag(self, event) -> None:
        self.set_value(self._t_for_x(event.x), notify=True)

    def _nudge(self, direction: int) -> str:
        step = 0.025 if abs(direction) == 1 else 1.0
        self.set_value(self._value + (step if direction > 0 else -step), notify=True)
        return "break"
