"""设计令牌 + ttk 主题 + 高 DPI。

为什么要有这一层：v1 把 50 多个裸 hex 值散落在 3400 行 UI 代码里，换配色要全局
搜索替换，且暗色根本无法实现。这里把颜色收敛成 Palette 数据类，控件只读令牌，
换主题 = 换一个 Palette 实例；ttk 样式集中在 apply_theme 里配置一次。

v3 界面重做后新增的设计规则（控件必须遵守，否则视觉会散）：
- 字号只有六档：micro(8) / aux(9) / body(10) / title(11 bold) / emphasis(12 bold) / display(15)；
  层次靠字重 + 颜色 + 留白，不靠字号乱跳。
- 圆角只有三档（6 / 9 / 12 px）；边框一律 1px 发丝线，不用立体边框。
- 留白只用 spacing 令牌（4 / 6 / 10 / 14 / 18），控件里不出现随手写的魔法数字。
- 暗色不是简单反相：surface 抬升、border 压低、accent 提亮，保证正文 4.5:1 对比度。
"""

from __future__ import annotations

import tkinter as tk
from dataclasses import dataclass
from tkinter import font as tkfont
from tkinter import ttk

# Okabe-Ito 色盲友好配色：与 v1 完全一致，保证新旧版本曲线颜色可以对照
NATURE_COLORS: tuple[str, ...] = (
    "#0072B2",
    "#D55E00",
    "#009E73",
    "#E69F00",
    "#CC79A7",
    "#56B4E9",
    "#8C564B",
    "#F0E442",
)

# 暗色画布上的同一套 Okabe-Ito：只提亮明度、保留色相顺序，曲线/圆点与浅色版一一对应。
# 原始色在 #161b23 上只有 1.98~3.45:1（低于图形 3:1 底线），提亮后均 ≥5.5:1。
DARK_SERIES: tuple[str, ...] = (
    "#4C9BE8",
    "#FF8A5B",
    "#35D0A0",
    "#FFC24B",
    "#F08FC8",
    "#7FD3FF",
    "#C99A86",
    "#FFF06A",
)

# ---------------------------------------------------------------- 字号层级（pt）
FONT_MICRO = 8  # 角标、极小说明
FONT_AUX = 9  # 辅助文字、次要按钮
FONT_BODY = 10  # 正文、主按钮
FONT_TITLE = 11  # 区块标题（bold）
FONT_EMPHASIS = 12  # 面板主标题（bold）
FONT_DISPLAY = 15  # 大数字（测量结果）

# ---------------------------------------------------------------- 圆角与间距（px，未缩放）
RADIUS_SM = 6
RADIUS_MD = 9
RADIUS_LG = 12

GAP_XS = 4
GAP_SM = 6
GAP_MD = 10
GAP_LG = 14
GAP_XL = 18


def _hex_to_rgb(color: str) -> tuple[int, int, int]:
    """#rrggbb -> (r, g, b)；容忍 #rgb 简写。"""
    h = color.lstrip("#")
    if len(h) == 3:
        h = "".join(ch * 2 for ch in h)
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


def _rgb_to_hex(rgb: tuple[int, int, int]) -> str:
    r, g, b = (max(0, min(255, int(round(v)))) for v in rgb)
    return "#%02x%02x%02x" % (r, g, b)


def mix(color_a: str, color_b: str, t: float) -> str:
    """线性混色：t=0 取 a，t=1 取 b。用于从主色派生淡底色。"""
    if not color_a or not color_b:
        return color_a or color_b or "#000000"
    ra, ga, ba = _hex_to_rgb(color_a)
    rb, gb, bb = _hex_to_rgb(color_b)
    t = max(0.0, min(1.0, float(t)))
    return _rgb_to_hex((ra + (rb - ra) * t, ga + (gb - ga) * t, ba + (bb - ba) * t))


def shade(color: str, factor: float) -> str:
    """整体压暗/提亮（factor < 1 变暗，> 1 变亮）。"""
    r, g, b = _hex_to_rgb(color)
    return _rgb_to_hex((r * factor, g * factor, b * factor))


def text_shade(color: str) -> str:
    """把曲线颜色调成适合白底小字/圆点的深浅（与 v1 的 _text_shade 一致）。"""
    r, g, b = _hex_to_rgb(color)
    lum = (0.299 * r + 0.587 * g + 0.114 * b) / 255.0
    factor = 0.55 if lum > 0.60 else 0.85
    return _rgb_to_hex((r * factor, g * factor, b * factor))


def luminance(color: str) -> float:
    """相对亮度（0..1），用于判断该用深色还是浅色文字叠在某个底色上。"""
    r, g, b = _hex_to_rgb(color)
    channels = []
    for value in (r / 255.0, g / 255.0, b / 255.0):
        channels.append(value / 12.92 if value <= 0.04045 else ((value + 0.055) / 1.055) ** 2.4)
    return 0.2126 * channels[0] + 0.7152 * channels[1] + 0.0722 * channels[2]


def contrast_ratio(color_a: str, color_b: str) -> float:
    """WCAG 对比度，用来在测试里守住"暗色不能低于 4.5:1"的底线。"""
    la, lb = luminance(color_a), luminance(color_b)
    hi, lo = max(la, lb), min(la, lb)
    return (hi + 0.05) / (lo + 0.05)


def readable_on(background: str, light: str = "#ffffff", dark: str = "#0b1220") -> str:
    """在给定底色上挑一个对比度更高的文字色（自定义曲线色小标签会用）。"""
    return light if contrast_ratio(light, background) >= contrast_ratio(dark, background) else dark


def with_alpha(color: str, base: str, alpha: float) -> str:
    """把 color 以 alpha 叠在 base 上，得到不透明结果（Tk canvas 对 alpha 支持不一致）。"""
    return mix(base, color, alpha)


@dataclass(frozen=True)
class Palette:
    """一套完整配色。

    契约要求的 12 个字段在前；扩展字段都有默认值，缺省时由 __post_init__
    从主色/底色推导，这样新增一套主题（高对比度、投影大字版）只需要写核心字段。
    """

    bg: str
    surface: str
    surface_alt: str
    border: str
    text: str
    text_muted: str
    accent: str
    accent_hover: str
    danger: str
    success: str
    selection: str
    series: tuple[str, ...]

    # ---- 扩展令牌（不强制填写，缺省自动推导） ----
    name: str = "light"
    accent_press: str = ""
    accent_soft: str = ""
    danger_soft: str = ""
    warning: str = ""
    text_subtle: str = ""
    log_text: str = ""  # 处理日志正文色（比正文淡、比占位文字深，保证日志可读）
    on_accent: str = "#ffffff"
    canvas_bg: str = ""
    axis: str = "#111111"
    grid: str = "#9aa4ad"

    # ---- v3 新增：让控件状态、面板层次、滚动条都有令牌可用 ----
    surface_sunken: str = ""  # 列表/输入框/日志这类"凹陷"区域的底色
    hover: str = ""  # 通用悬停底色
    pressed: str = ""  # 通用按下底色
    border_strong: str = ""  # 悬停/聚焦时加重的描边
    header_bg: str = ""  # 顶部应用栏
    overlay_bg: str = ""  # 浮动工具条/浮层
    chip_bg: str = ""  # 中性 chip 底色
    chip_fg: str = ""  # 中性 chip 文字
    track: str = ""  # 滚动条槽
    thumb: str = ""  # 滚动条滑块
    grid_minor: str = ""  # 画布次级网格
    focus_ring: str = ""  # 键盘焦点环
    success_soft: str = ""
    warning_soft: str = ""
    info: str = ""  # 信息色（默认跟随强调色）
    shadow: str = ""  # 模拟投影的深色（浮层底部 1px 用）
    accent_faint: str = ""  # 强调色的极淡底色（激活行）

    def __post_init__(self) -> None:
        # frozen dataclass 只能用 object.__setattr__ 补默认值
        if not self.canvas_bg:
            object.__setattr__(self, "canvas_bg", self.surface)
        if not self.accent_press:
            object.__setattr__(self, "accent_press", shade(self.accent, 0.82))
        if not self.accent_soft:
            object.__setattr__(self, "accent_soft", mix(self.surface, self.accent, 0.10))
        if not self.danger_soft:
            object.__setattr__(self, "danger_soft", mix(self.surface, self.danger, 0.09))
        if not self.text_subtle:
            object.__setattr__(self, "text_subtle", mix(self.text_muted, self.bg, 0.35))
        if not self.log_text:
            object.__setattr__(self, "log_text", mix(self.text, self.text_muted, 0.55))
        if not self.warning:
            object.__setattr__(self, "warning", "#b45309" if self.name == "light" else "#f0a13a")

        if not self.surface_sunken:
            object.__setattr__(self, "surface_sunken", mix(self.surface, self.bg, 0.55))
        if not self.hover:
            object.__setattr__(self, "hover", mix(self.surface, self.text, 0.06))
        if not self.pressed:
            object.__setattr__(self, "pressed", mix(self.surface, self.text, 0.11))
        if not self.border_strong:
            object.__setattr__(self, "border_strong", mix(self.border, self.text_muted, 0.45))
        if not self.header_bg:
            object.__setattr__(self, "header_bg", self.surface)
        if not self.overlay_bg:
            object.__setattr__(self, "overlay_bg", self.surface)
        if not self.chip_bg:
            object.__setattr__(self, "chip_bg", mix(self.surface, self.text, 0.055))
        if not self.chip_fg:
            object.__setattr__(self, "chip_fg", self.text_muted)
        if not self.track:
            object.__setattr__(self, "track", self.surface_alt)
        if not self.thumb:
            object.__setattr__(self, "thumb", mix(self.border, self.text_muted, 0.45))
        if not self.grid_minor:
            object.__setattr__(self, "grid_minor", mix(self.canvas_bg, self.grid, 0.45))
        if not self.focus_ring:
            object.__setattr__(self, "focus_ring", mix(self.accent, self.surface, 0.45))
        if not self.success_soft:
            object.__setattr__(self, "success_soft", mix(self.surface, self.success, 0.12))
        if not self.warning_soft:
            object.__setattr__(self, "warning_soft", mix(self.surface, self.warning, 0.14))
        if not self.info:
            object.__setattr__(self, "info", self.accent)
        if not self.shadow:
            object.__setattr__(self, "shadow", mix(self.bg, "#000000", 0.10))
        if not self.accent_faint:
            object.__setattr__(self, "accent_faint", mix(self.surface, self.accent, 0.055))


LIGHT = Palette(
    bg="#f2f4f9",
    surface="#ffffff",
    surface_alt="#f7f9fc",
    border="#e3e8f1",
    text="#131a24",
    text_muted="#5d6d84",
    accent="#2f6fed",
    accent_hover="#4480f7",
    danger="#d92d20",
    success="#0f9d6b",
    selection="#e2ecff",
    series=NATURE_COLORS,
    name="light",
    accent_press="#2159c9",
    accent_soft="#eaf1ff",
    danger_soft="#fff0ee",
    warning="#b45309",
    # P3-8：占位/提示文字原来只有 2.8:1，小字号看起来很虚；提到 ~3.8:1
    text_subtle="#7d8b9f",
    log_text="#3c4a5c",
    on_accent="#ffffff",
    canvas_bg="#ffffff",
    axis="#1b2532",
    grid="#cbd5e2",
    surface_sunken="#f5f7fb",
    hover="#eef2f8",
    pressed="#e5ebf4",
    border_strong="#c6d1e0",
    header_bg="#ffffff",
    overlay_bg="#ffffff",
    chip_bg="#eef1f6",
    chip_fg="#5d6d84",
    track="#eef1f6",
    thumb="#c6d1e0",
    grid_minor="#e6ecf4",
    focus_ring="#a8c3fb",
    info="#2f6fed",
    shadow="#e8edf5",
)

DARK = Palette(
    bg="#0e1218",
    surface="#161b23",
    surface_alt="#1c222b",
    border="#29313d",
    text="#e8eef7",
    text_muted="#94a2b6",
    accent="#5b98ff",
    accent_hover="#7caeff",
    danger="#ff6f63",
    success="#33d17a",
    selection="#20344f",
    series=DARK_SERIES,
    name="dark",
    accent_press="#3d7ae8",
    accent_soft="#1a2a44",
    danger_soft="#3a1d1b",
    warning="#f0a13a",
    # P3-8：占位文字 3.5→4.5:1；网格线 1.65→2.4:1（暗色下原来几乎看不见）
    text_subtle="#78869b",
    log_text="#b6c2d2",
    on_accent="#08101d",
    canvas_bg="#161b23",
    axis="#cdd7e4",
    grid="#3f4b60",
    surface_sunken="#12171e",
    hover="#212832",
    pressed="#29313c",
    border_strong="#3b4757",
    header_bg="#12171e",
    overlay_bg="#1c222b",
    chip_bg="#222934",
    chip_fg="#a3b0c2",
    track="#151a21",
    thumb="#39434f",
    grid_minor="#222a35",
    focus_ring="#2b4f86",
    info="#5b98ff",
    shadow="#080b10",
)

PALETTES: dict[str, Palette] = {"light": LIGHT, "dark": DARK}


def get_palette(name: str) -> Palette:
    """按名字取配色；未知名字回退浅色，保证配置损坏也能启动。"""
    return PALETTES.get(str(name or "").lower(), LIGHT)


class ThemeBindings:
    """「控件 + 颜色角色」注册表：换主题时原地把新 Palette 的颜色刷回去。

    P3-5 之前换主题是"销毁整个视图层重建"，窗口会闪一下。改成原地重刷后，
    每个自定义控件在自己的 on_theme 里重算派生色，而那些零散的 tk.Label /
    tk.Frame 用这张表按角色（bg="surface" / fg="text_muted" …）统一重配。

    角色写 tkinter configure 的选项名，值写 Palette 的字段名；字段不存在或
    控件已销毁时静默跳过，绝不让换主题把窗口打崩。
    """

    def __init__(self) -> None:
        self._items: list[tuple[tk.Misc, dict[str, str]]] = []

    def add(self, widget: tk.Misc, **roles: str):
        """登记一个控件；返回控件本身，方便链式创建。"""
        self._items.append((widget, dict(roles)))
        return widget

    def clear(self) -> None:
        self._items = [(w, r) for w, r in self._items if _widget_alive(w)]

    def apply(self, palette: Palette) -> None:
        """把表里所有控件重配成 palette 的对应颜色（失效控件自动剔除）。"""
        self.clear()
        for widget, roles in self._items:
            options = {}
            for option, token in roles.items():
                value = getattr(palette, token, None)
                if value:
                    options[option] = value
            if not options:
                continue
            try:
                widget.configure(**options)
            except tk.TclError:
                pass


def _widget_alive(widget: tk.Misc) -> bool:
    try:
        return bool(widget.winfo_exists())
    except (tk.TclError, AttributeError):
        return False


@dataclass
class ThemeContext:
    """主题上下文：控件从这里拿颜色、字体、DPI 缩放后的尺寸。"""

    root: tk.Misc
    palette: Palette
    name: str
    scale: float
    font_family: str
    mono_family: str
    style: ttk.Style

    def __post_init__(self) -> None:
        self._fonts: dict[tuple, tkfont.Font] = {}

    # ---------------------------------------------------------------- 尺寸
    def S(self, px: float) -> int:
        """按显示器 DPI 缩放像素值（字体字号由 tk scaling 负责，不在这里放大）。"""
        return max(1, int(round(float(px) * self.scale)))

    @property
    def hairline(self) -> int:
        """1px 发丝线（高 DPI 下也不会消失）。"""
        return max(1, self.S(1))

    @property
    def radius_sm(self) -> int:
        return self.S(RADIUS_SM)

    @property
    def radius_md(self) -> int:
        return self.S(RADIUS_MD)

    @property
    def radius_lg(self) -> int:
        return self.S(RADIUS_LG)

    @property
    def is_dark(self) -> bool:
        return self.palette.name == "dark"

    # ---------------------------------------------------------------- 字体
    def font(self, size: int = FONT_BODY, bold: bool = False, mono: bool = False) -> tuple:
        """生成 tk 字体元组；标题/正文/辅助只靠 size+bold 两档组合。"""
        family = self.mono_family if mono else self.font_family
        return (family, int(size), "bold") if bold else (family, int(size))

    def font_obj(self, size: int = FONT_BODY, bold: bool = False, mono: bool = False):
        """带缓存的真实 Font 对象（需要 measure/metrics 时用，避免反复建字体）。"""
        key = (int(size), bool(bold), bool(mono))
        cached = self._fonts.get(key)
        if cached is None:
            cached = tkfont.Font(root=self.root, font=self.font(*key))
            self._fonts[key] = cached
        return cached

    def micro_font(self) -> tuple:
        return self.font(FONT_MICRO)

    def aux_font(self) -> tuple:
        return self.font(FONT_AUX)

    def body_font(self) -> tuple:
        return self.font(FONT_BODY)

    def title_font(self) -> tuple:
        return self.font(FONT_TITLE, True)

    def emphasis_font(self) -> tuple:
        return self.font(FONT_EMPHASIS, True)

    def display_font(self, mono: bool = True) -> tuple:
        return self.font(FONT_DISPLAY, False, mono)

    # ---------------------------------------------------------------- 颜色
    def color(self, token: str) -> str:
        """按令牌名取色（菜单等只能用字符串的地方用）。"""
        return str(getattr(self.palette, token, self.palette.text))


def _pick_font(root: tk.Misc, candidates: list[str]) -> str:
    """从候选字体里挑系统真正装了的第一个（Windows / macOS / Linux 各不同）。"""
    try:
        available = set(tkfont.families(root))
    except tk.TclError:
        available = set()
    for name in candidates:
        if name in available:
            return name
    try:
        fallback = tkfont.nametofont("TkDefaultFont").actual("family")
        if fallback:
            return str(fallback)
    except tk.TclError:
        pass
    return candidates[-1]


def _safe_configure(style: ttk.Style, name: str, **options) -> None:
    """逐个样式配置：某个 ttk 主题不支持该选项时跳过，不让整个主题崩掉。"""
    try:
        style.configure(name, **options)
    except tk.TclError:
        pass


def _safe_map(style: ttk.Style, name: str, **options) -> None:
    try:
        style.map(name, **options)
    except tk.TclError:
        pass


def _safe_layout(style: ttk.Style, name: str, layout: list) -> None:
    try:
        style.layout(name, layout)
    except tk.TclError:
        pass


def _configure_styles(ctx: ThemeContext) -> None:
    """一次性配置全部 ttk 样式（浅色/暗色只换 Palette，样式代码不分叉）。"""
    p = ctx.palette
    style = ctx.style
    S = ctx.S

    _safe_configure(
        style,
        ".",
        background=p.bg,
        foreground=p.text,
        font=ctx.font(FONT_BODY),
        bordercolor=p.border,
        darkcolor=p.border,
        lightcolor=p.surface,
        troughcolor=p.track,
        focuscolor=p.accent,
        selectbackground=p.selection,
        selectforeground=p.text,
        fieldbackground=p.surface,
        insertcolor=p.text,
    )

    # ---------------- 容器 ----------------
    _safe_configure(style, "TFrame", background=p.bg)
    _safe_configure(style, "Surface.TFrame", background=p.surface)
    _safe_configure(style, "Sunken.TFrame", background=p.surface_sunken)
    _safe_configure(style, "Panel.TFrame", background=p.surface_alt)
    _safe_configure(style, "Header.TFrame", background=p.header_bg)
    _safe_configure(style, "Overlay.TFrame", background=p.overlay_bg)
    _safe_configure(style, "Toolbar.TFrame", background=p.surface)
    _safe_configure(style, "Divider.TFrame", background=p.border)
    _safe_configure(style, "Hairline.TFrame", background=p.border)

    # ---------------- 文本 ----------------
    _safe_configure(style, "TLabel", background=p.bg, foreground=p.text)
    _safe_configure(style, "Surface.TLabel", background=p.surface, foreground=p.text)
    _safe_configure(
        style, "Title.TLabel", background=p.surface, foreground=p.text, font=ctx.title_font()
    )
    _safe_configure(
        style,
        "Emphasis.TLabel",
        background=p.surface,
        foreground=p.text,
        font=ctx.emphasis_font(),
    )
    _safe_configure(
        style, "Body.TLabel", background=p.surface, foreground=p.text, font=ctx.body_font()
    )
    _safe_configure(
        style, "Muted.TLabel", background=p.bg, foreground=p.text_muted, font=ctx.aux_font()
    )
    _safe_configure(
        style,
        "MutedSurface.TLabel",
        background=p.surface,
        foreground=p.text_muted,
        font=ctx.aux_font(),
    )
    _safe_configure(
        style,
        "Caption.TLabel",
        background=p.surface,
        foreground=p.text_subtle,
        font=ctx.micro_font(),
    )
    _safe_configure(
        style,
        "Badge.TLabel",
        background=p.accent_soft,
        foreground=p.accent,
        font=ctx.font(FONT_MICRO, True),
        padding=(S(6), S(1)),
    )

    # ---------------- 按钮（对话框里仍用 ttk；主界面用 Canvas 自绘按钮） ----------------
    _safe_configure(
        style,
        "TButton",
        background=p.surface_alt,
        foreground=p.text,
        bordercolor=p.border,
        lightcolor=p.surface_alt,
        darkcolor=p.surface_alt,
        padding=(S(12), S(7)),
        relief="flat",
        font=ctx.font(FONT_BODY),
    )
    _safe_map(
        style,
        "TButton",
        background=[("disabled", p.surface_alt), ("pressed", p.pressed), ("active", p.hover)],
        foreground=[("disabled", p.text_subtle)],
        bordercolor=[("active", p.border_strong)],
    )
    _safe_configure(
        style,
        "Accent.TButton",
        background=p.accent,
        foreground=p.on_accent,
        bordercolor=p.accent,
        lightcolor=p.accent,
        darkcolor=p.accent,
        padding=(S(14), S(8)),
        font=ctx.font(FONT_BODY, True),
    )
    _safe_map(
        style,
        "Accent.TButton",
        background=[
            ("disabled", p.border),
            ("pressed", p.accent_press),
            ("active", p.accent_hover),
        ],
        foreground=[("disabled", p.text_subtle)],
    )

    # ---------------- 输入控件 ----------------
    _safe_configure(
        style,
        "TEntry",
        fieldbackground=p.surface_sunken,
        foreground=p.text,
        bordercolor=p.border,
        lightcolor=p.border,
        darkcolor=p.border,
        insertcolor=p.text,
        padding=(S(8), S(5)),
    )
    _safe_map(
        style,
        "TEntry",
        bordercolor=[("focus", p.accent)],
        lightcolor=[("focus", p.accent)],
        darkcolor=[("focus", p.accent)],
    )
    _safe_configure(
        style,
        "TCombobox",
        fieldbackground=p.surface_sunken,
        background=p.surface_alt,
        foreground=p.text,
        arrowcolor=p.text_muted,
        bordercolor=p.border,
        padding=(S(6), S(4)),
    )

    _safe_configure(
        style,
        "TCheckbutton",
        background=p.bg,
        foreground=p.text,
        indicatorcolor=p.surface,
        font=ctx.font(FONT_BODY),
    )
    _safe_map(
        style,
        "TCheckbutton",
        background=[("active", p.bg)],
        indicatorcolor=[("selected", p.accent)],
        foreground=[("disabled", p.text_subtle)],
    )
    _safe_configure(
        style,
        "TRadiobutton",
        background=p.bg,
        foreground=p.text,
        indicatorcolor=p.surface,
        font=ctx.font(FONT_BODY),
    )
    _safe_map(
        style,
        "TRadiobutton",
        background=[("active", p.bg)],
        indicatorcolor=[("selected", p.accent)],
    )

    _safe_configure(style, "TSeparator", background=p.border)

    # ---------------- 滚动条：去掉箭头，只留一根细滑块（现代桌面观感） ----------------
    for orient, axis in (("Vertical", "vertical"), ("Horizontal", "horizontal")):
        _safe_layout(
            style,
            "Slim.%s.TScrollbar" % orient,
            [
                (
                    "%s.Scrollbar.trough" % orient,
                    {
                        "children": [
                            ("%s.Scrollbar.thumb" % orient, {"expand": "1", "sticky": "nswe"})
                        ],
                        "sticky": "ns" if axis == "vertical" else "ew",
                    },
                )
            ],
        )
        _safe_configure(
            style,
            "Slim.%s.TScrollbar" % orient,
            background=p.thumb,
            troughcolor=p.track,
            bordercolor=p.track,
            lightcolor=p.thumb,
            darkcolor=p.thumb,
            gripcount=0,
            arrowsize=S(1),
            relief="flat",
            borderwidth=0,
        )
        _safe_map(
            style,
            "Slim.%s.TScrollbar" % orient,
            background=[("active", p.border_strong), ("pressed", p.border_strong)],
            lightcolor=[("active", p.border_strong)],
            darkcolor=[("active", p.border_strong)],
        )
        # 兼容旧名字，避免遗漏未迁移的控件
        _safe_configure(
            style,
            "%s.TScrollbar" % orient,
            background=p.thumb,
            troughcolor=p.track,
            bordercolor=p.track,
            arrowcolor=p.text_muted,
            lightcolor=p.thumb,
            darkcolor=p.thumb,
            gripcount=0,
            arrowsize=S(12),
            relief="flat",
        )
        _safe_map(
            style,
            "%s.TScrollbar" % orient,
            background=[("active", p.border_strong), ("pressed", p.border_strong)],
            arrowcolor=[("active", p.text)],
        )

    _safe_configure(
        style,
        "Treeview",
        background=p.surface,
        fieldbackground=p.surface,
        foreground=p.text,
        bordercolor=p.border,
        rowheight=S(26),
        font=ctx.font(FONT_BODY),
        borderwidth=0,
    )
    _safe_map(
        style, "Treeview", background=[("selected", p.selection)], foreground=[("selected", p.text)]
    )
    _safe_configure(
        style,
        "Treeview.Heading",
        background=p.surface_alt,
        foreground=p.text_muted,
        font=ctx.font(FONT_AUX, True),
        relief="flat",
        borderwidth=0,
    )

    _safe_configure(style, "TPanedwindow", background=p.bg)
    _safe_configure(style, "Sash", background=p.bg, sashthickness=S(6), gripcount=0)

    _safe_configure(style, "TNotebook", background=p.bg, borderwidth=0)
    _safe_configure(
        style, "TNotebook.Tab", background=p.bg, foreground=p.text_muted, padding=(S(10), S(6))
    )
    _safe_map(
        style,
        "TNotebook.Tab",
        background=[("selected", p.surface)],
        foreground=[("selected", p.text)],
    )

    _safe_configure(
        style,
        "Vertical.TProgressbar",
        background=p.accent,
        troughcolor=p.surface_alt,
        bordercolor=p.border,
        lightcolor=p.accent,
        darkcolor=p.accent,
    )


def style_menu(menu: tk.Menu, palette: Palette) -> None:
    """把 tk.Menu 调成与主题一致（保留给原生菜单/右键兜底用）。"""
    try:
        menu.configure(
            bg=palette.surface,
            fg=palette.text,
            activebackground=palette.selection,
            activeforeground=palette.text,
            selectcolor=palette.accent,
            relief="flat",
            bd=0,
            activeborderwidth=0,
        )
    except tk.TclError:
        pass


def apply_theme(root: tk.Misc, palette: Palette) -> ThemeContext:
    """应用主题并返回上下文：tk scaling、字体、ttk 样式、根窗口底色都在这处理。"""
    try:
        dpi = float(root.winfo_fpixels("1i"))
    except (tk.TclError, ValueError):
        dpi = 96.0
    # 只放大不缩小：低于 96 DPI 的老屏保持 1.0，避免界面缩得像邮票
    scale = min(max(dpi / 96.0, 1.0), 3.0)
    try:
        root.tk.call("tk", "scaling", dpi / 72.0)
    except tk.TclError:
        pass

    family = _pick_font(
        root,
        [
            "Microsoft YaHei UI",
            "Microsoft YaHei",
            "PingFang SC",
            "Noto Sans SC",
            "Segoe UI",
            "DejaVu Sans",
            "Arial",
        ],
    )
    mono = _pick_font(
        root,
        [
            "Cascadia Mono",
            "Consolas",
            "JetBrains Mono",
            "Courier New",
            "DejaVu Sans Mono",
        ],
    )

    style = ttk.Style(root)
    try:
        style.theme_use("clam")  # clam 对颜色/边框的控制最完整，且各平台都有
    except tk.TclError:
        pass

    ctx = ThemeContext(
        root=root,
        palette=palette,
        name=palette.name,
        scale=scale,
        font_family=family,
        mono_family=mono,
        style=style,
    )
    _configure_styles(ctx)
    try:
        root.configure(bg=palette.bg)
    except tk.TclError:
        pass
    return ctx
