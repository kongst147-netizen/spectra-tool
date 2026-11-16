"""模态对话框统一入口（v3）。

为什么只有这几个：v1 有 62 处 messagebox，保存成功、已复制、无选中都要点确定，
这是"不流畅"的最大来源。新界面里成功反馈一律用 Toast；这里只保留两类真正需要
用户决策的模态框——破坏性确认、错误详情；另外数值输入/坐标范围这类
"必须输入才能继续"的也集中放在这里，保证全应用只有一个模态入口、可统一测试。

v3 统一视觉语言（Sheet）：
- 自绘标题区：左侧 S(18) 图标 + FONT_EMPHASIS 标题，右侧 IconButton("x") 关闭；
- 标题区下方 1px 发丝线；内容区 padding S(16)；底部发丝线 + 右对齐按钮区；
- 主按钮在右（primary / danger-solid），次按钮 secondary，破坏性动作用 danger 色；
- Esc 关闭、Enter 触发主按钮、居中对齐父窗口、模态 transient + grab_set。
"""

from __future__ import annotations

import tkinter as tk
from collections.abc import Callable
from tkinter import ttk

import numpy as np

from . import i18n, icons
from .colors import (
    DEFAULT_GRADIENT,
    GRADIENT_PRESETS,
    gradient_colors,
    nearest_gradient_t,
    normalize_hex,
    preset_for,
    sample_gradient,
)
from .theme import FONT_AUX, FONT_BODY, FONT_EMPHASIS, FONT_MICRO, ThemeContext
from .widgets import (
    GradientStrip,
    IconButton,
    Kbd,
    ScrollBar,
    ToolButton,
    ellipsize,
    round_rect,
)

# 调用方（actions.py）传进来的标题是中文常量；这里补一份局部英文对照，
# 不改 i18n.py（那是 Lead 的文件），也不改变任何调用签名。
_CALLER_EN = {
    "删除光谱": "Delete spectra",
    "清空全部光谱": "Clear all spectra",
    "读取失败": "Failed to read",
    "保存失败": "Failed to save",
    "缺少依赖": "Missing dependency",
    "导出失败": "Export failed",
    "无法写入": "Cannot write",
    "复现失败": "Replay failed",
    "生成失败": "Generation failed",
    "复现校验结果": "Replay validation",
    "导入 Origin": "Import to Origin",
    "导入 Origin（已回退）": "Import to Origin (fallback)",
    "按波长缩放": "Scale at wavelength",
    "上下平移": "Shift vertically",
    "积分面积": "Area",
    "半高全宽": "FWHM",
    "调整坐标范围": "Set axis range",
    "输入缩放倍数（整体乘以该数值）：": "Enter the scale factor (multiply every value):",
    "输入平移量（正数向上、负数向下，Y 轴单位）：": (
        "Enter the shift (positive up, negative down; Y units):"
    ),
    "选择导出格式（矢量格式更适合论文排版）：": (
        "Choose an export format (vector formats are better for papers):"
    ),
    "选择导出格式": "Choose export format",
    "说明": "Description",
    "无法读取所选文件。": "The selected files could not be read.",
    "无法写入文件。": "The file could not be written.",
    "图片保存失败。": "The figure could not be saved.",
    "Word 报告生成失败。": "The Word report could not be generated.",
    "无法写入日志文件。": "The log file could not be written.",
    "无法写入复现脚本。": "The repro script could not be written.",
    "读取日志或重放时出错。": "An error occurred while reading or replaying the log.",
    "无法根据日志生成复现脚本。": "The repro script could not be generated from the log.",
    "无法创建日志文件。": "The log file could not be created.",
    "未处理的异常": "Unhandled exception",
    "后台线程异常": "Background thread error",
    "界面回调异常": "UI callback error",
    "程序遇到一个未预期的错误。": "An unexpected error occurred.",
}

# ask_range 的上下限标签由调用方拼接单位，这里按语言换掉固定前缀。
_RANGE_LABELS_EN = {
    "下限（nm）": "Lower (nm)",
    "上限（nm）": "Upper (nm)",
    "下限（eV）": "Lower (eV)",
    "上限（eV）": "Upper (eV)",
}


def _localized_label(text: str) -> str:
    if not i18n.is_en():
        return str(text)
    return _RANGE_LABELS_EN.get(str(text), str(text))


def _localized(text: str) -> str:
    """把调用方传进来的中文标题按当前语言换成英文；没有词条时保持原样。"""
    value = str(text or "")
    if not i18n.is_en():
        return value
    return _CALLER_EN.get(value) or i18n.t(value)


def _tr(zh: str, en: str) -> str:
    """本模块自己写的文案：中英成对给出，切换语言后新建的对话框直接正确。"""
    return i18n.tr(zh, en)


def _icon_canvas(parent, theme: ThemeContext, name: str, size: int, color: str) -> tk.Canvas:
    """内联矢量图标画布（图标库统一走 icons.draw_icon，不用 emoji）。"""
    px = theme.S(size)
    canvas = tk.Canvas(
        parent, width=px, height=px, bg=theme.palette.surface, bd=0, highlightthickness=0
    )
    icons.draw_icon(canvas, name, px / 2.0, px / 2.0, float(px), color)
    return canvas


def _error_label(parent, theme: ThemeContext) -> tk.Label:
    """表单内联校验提示：固定一行，避免出现/消失导致内容跳动。"""
    p = theme.palette
    return tk.Label(
        parent,
        text="",
        bg=p.surface,
        fg=p.danger,
        font=theme.font(FONT_AUX),
        anchor="w",
        justify="left",
    )


def _style_sheet_controls(theme: ThemeContext) -> None:
    """给放在 surface 上的 ttk 复选框/单选框/输入框补一套"对话框内"样式。

    theme.py 里的 TCheckbutton/TRadiobutton 底色是 p.bg（面板底），放在白底 sheet
    上会露出一块灰底；这里按 Sheet.* 派生样式覆盖，不修改 theme.py 本身。
    """
    p = theme.palette
    style = theme.style

    def configure(name: str, **options) -> None:
        # 不同 ttk 主题支持的选项名不同；逐个配置，某个不支持也不影响其他项
        try:
            style.configure(name, **options)
        except tk.TclError:
            pass

    def map_states(name: str, **options) -> None:
        try:
            style.map(name, **options)
        except tk.TclError:
            pass

    for name in ("Sheet.TRadiobutton", "Sheet.TCheckbutton"):
        configure(
            name,
            background=p.surface,
            foreground=p.text,
            bordercolor=p.border,
            focuscolor=p.accent,
            font=theme.font(FONT_BODY),
        )
        # clam 主题的圆点/方块用 indicatorforeground；部分主题只认 indicatorcolor
        configure(name, indicatorforeground=p.text)
        configure(name, indicatorcolor=p.surface_sunken)
        configure(name, indicatorbackground=p.surface_sunken)
        configure(name, upperbordercolor=p.border)
        configure(name, lowerbordercolor=p.border)
        map_states(
            name,
            background=[("active", p.surface)],
            foreground=[
                ("selected", p.accent),
                ("disabled", p.text_subtle),
                ("!selected", p.text),
            ],
            indicatorforeground=[
                ("selected", p.accent),
                ("disabled", p.text_subtle),
                ("!selected", p.text_muted),
            ],
            indicatorcolor=[("selected", p.accent), ("active", p.accent_soft)],
            indicatorbackground=[("selected", p.surface_sunken)],
            upperbordercolor=[("focus", p.accent)],
            lowerbordercolor=[("focus", p.accent)],
        )
    map_states(
        "Sheet.TCombobox",
        fieldbackground=[("disabled", p.surface_alt), ("readonly", p.surface_sunken)],
        foreground=[("disabled", p.text_subtle), ("readonly", p.text)],
        bordercolor=[("focus", p.accent)],
    )


def _text_panel(
    parent,
    theme: ThemeContext,
    text: str,
    *,
    height: int | None = None,
    wrap: str = "word",
) -> tuple[tk.Frame, tk.Text]:
    """只读文本框：surface_sunken 底 + 细滚动条 + 等宽字体，可选中复制。"""
    p = theme.palette
    box = tk.Frame(
        parent,
        bg=p.surface_sunken,
        bd=0,
        highlightthickness=theme.hairline,
        highlightbackground=p.border,
    )
    widget = tk.Text(
        box,
        width=1,
        wrap=wrap,
        bg=p.surface_sunken,
        fg=p.log_text,
        relief="flat",
        bd=0,
        highlightthickness=0,
        font=theme.font(FONT_AUX, mono=True),
        padx=theme.S(10),
        pady=theme.S(8),
        insertbackground=p.text,
        selectbackground=p.selection,
        selectforeground=p.text,
        spacing1=theme.S(1),
        spacing3=theme.S(1),
    )
    if height is not None:
        widget.configure(height=int(height))
    widget.pack(side="left", fill="both", expand=True)
    bar = ScrollBar(box, theme, orient="vertical", thickness=8, background=p.surface_sunken)
    bar.pack(side="right", fill="y", padx=(0, theme.S(3)), pady=theme.S(3))
    bar.attach(widget)
    widget.insert("1.0", text or "")
    widget.configure(state="disabled")
    return box, widget


def _kbd_hint(parent, theme: ThemeContext, keys: tuple[str, ...], text: str) -> tk.Frame:
    """一行小提示：键帽 + 说明文字（数值输入的微调说明用）。"""
    p = theme.palette
    row = tk.Frame(parent, bg=p.surface)
    for index, key in enumerate(keys):
        Kbd(row, theme, key).pack(side="left", padx=(0 if index == 0 else theme.S(4), 0))
    tk.Label(
        row,
        text=text,
        bg=p.surface,
        fg=p.text_subtle,
        font=theme.font(FONT_MICRO),
        anchor="w",
    ).pack(side="left", padx=(theme.S(8), 0))
    return row


def _form_column(grid: tk.Frame, theme: ThemeContext, labels: list[str]) -> None:
    """表单第一列：按最长标签测宽，让所有输入框左边缘对齐。"""
    font = theme.font_obj(FONT_BODY)
    width = max((font.measure(label) for label in labels), default=0) + theme.S(10)
    grid.columnconfigure(0, minsize=width)
    grid.columnconfigure(1, weight=1)


def _add_form_row(
    grid: tk.Frame, theme: ThemeContext, row: int, label: str, var: tk.StringVar
) -> ttk.Entry:
    """标签右对齐 + ttk 输入框（已按新令牌配置好 TEntry 样式）。"""
    p = theme.palette
    tk.Label(
        grid,
        text=label,
        bg=p.surface,
        fg=p.text,
        font=theme.font(FONT_BODY),
        anchor="e",
        justify="right",
    ).grid(row=row, column=0, sticky="e", padx=(0, theme.S(12)), pady=(0, theme.S(8)))
    entry = ttk.Entry(grid, textvariable=var, font=theme.font(FONT_BODY), style="TEntry")
    entry.grid(row=row, column=1, sticky="ew", pady=(0, theme.S(8)))
    return entry


def _draw_curve_preview(canvas: tk.Canvas, theme: ThemeContext, color: str) -> None:
    """单条示例曲线：浅网格 + 抗锯齿折线 + 端点圆点。"""
    p = theme.palette
    try:
        canvas.delete("all")
        width = max(canvas.winfo_width(), 120)
        height = max(canvas.winfo_height(), 48)
        for fraction in (0.28, 0.5, 0.72):
            y = height * fraction
            canvas.create_line(theme.S(8), y, width - theme.S(8), y, fill=p.grid_minor, dash=(2, 4))
        points = [
            theme.S(8),
            height * 0.72,
            width * 0.18,
            height * 0.34,
            width * 0.34,
            height * 0.6,
            width * 0.5,
            height * 0.24,
            width * 0.66,
            height * 0.54,
            width * 0.82,
            height * 0.3,
            width - theme.S(8),
            height * 0.62,
        ]
        canvas.create_line(*points, fill=color, width=2, smooth=True, splinesteps=24)
        canvas.create_oval(
            points[-2] - theme.S(3),
            points[-1] - theme.S(3),
            points[-2] + theme.S(3),
            points[-1] + theme.S(3),
            fill=color,
            outline="",
        )
    except tk.TclError:
        pass


def _draw_sample_curves(canvas: tk.Canvas, theme: ThemeContext, colors: list[str]) -> None:
    """渐变预览：3 条示例曲线 + 颜色圆点，直观看出"第 1/中/末条"拿到什么颜色。"""
    p = theme.palette
    try:
        canvas.delete("all")
        width = max(canvas.winfo_width(), 160)
        height = max(canvas.winfo_height(), 56)
        canvas.create_rectangle(
            0, 0, width, height, fill=p.surface_sunken, outline=p.border, width=theme.hairline
        )
        palette = list(colors) or [p.accent]
        count = min(3, len(palette))
        for index in range(count):
            color = palette[
                0 if count == 1 else round(index * (len(palette) - 1) / max(count - 1, 1))
            ]
            base = height * (0.3 + 0.2 * index)
            amp = height * 0.12
            points = [
                theme.S(10),
                base,
                width * 0.28,
                base - amp,
                width * 0.46,
                base + amp * 0.6,
                width * 0.64,
                base - amp * 0.8,
                width * 0.82,
                base + amp * 0.4,
                width - theme.S(16),
                base,
            ]
            canvas.create_line(*points, fill=color, width=2, smooth=True, splinesteps=20)
            dot_x = width - theme.S(10)
            canvas.create_oval(
                dot_x - theme.S(3),
                base - theme.S(3),
                dot_x + theme.S(3),
                base + theme.S(3),
                fill=color,
                outline="",
            )
    except tk.TclError:
        pass


# ==================================================================== 对话框外壳
class Sheet:
    """v3 对话框外壳：自绘标题区 + 内容区 + 底部按钮区。

    统一行为都收在这里，具体对话框只关心"内容 + 主按钮"：
    Esc 关闭、Enter 主按钮、父窗口居中、模态 grab、标题区拖动、可选右下角缩放。
    """

    def __init__(
        self,
        root: tk.Misc,
        theme: ThemeContext,
        title: str,
        *,
        icon: str = "info",
        tone: str = "accent",
        subtitle: str = "",
        modal: bool = True,
        resizable: bool = False,
        width: int | None = None,
        height: int | None = None,
    ):
        self.root = root
        self.theme = theme
        self.palette = p = theme.palette
        self.modal = bool(modal)
        self.resizable = bool(resizable)
        self._width = theme.S(width) if width else 0
        self._height = theme.S(height) if height else 0
        self._min_w = 0
        self._min_h = 0
        self._base_w = 0
        self._base_h = 0
        self._closed = False
        self._right_buttons = 0
        self._left_buttons = 0
        self._drag_offset: tuple[int, int] | None = None
        self._resize_origin: tuple[int, int, int, int] | None = None

        win = tk.Toplevel(root)
        self.win = win
        win.withdraw()
        win.title(title)
        win.configure(bg=p.border)
        try:
            win.transient(root)
        except tk.TclError:
            pass
        # overrideredirect 去掉系统标题栏，标题区由我们自绘（配色才能跟随主题）。
        win.overrideredirect(True)
        win.resizable(False, False)
        win.protocol("WM_DELETE_WINDOW", self.close)
        win.bind("<Escape>", self._on_escape)

        self.shell = tk.Frame(win, bg=p.surface, bd=0, highlightthickness=0)
        self.shell.pack(fill="both", expand=True, padx=theme.hairline, pady=theme.hairline)

        pad = theme.S(16)
        self.header = tk.Frame(self.shell, bg=p.surface)
        self.header.pack(fill="x")
        head = tk.Frame(self.header, bg=p.surface)
        head.pack(fill="x", padx=pad, pady=(theme.S(12), theme.S(10)))
        icon_size = theme.S(18)
        self.icon_canvas = tk.Canvas(
            head, width=icon_size, height=icon_size, bg=p.surface, bd=0, highlightthickness=0
        )
        self.icon_canvas.pack(side="left", padx=(0, theme.S(10)))
        if icon in icons.ICON_NAMES:
            icons.draw_icon(
                self.icon_canvas,
                icon,
                icon_size / 2.0,
                icon_size / 2.0,
                float(icon_size),
                getattr(p, tone, p.accent),
            )
        text_col = tk.Frame(head, bg=p.surface)
        text_col.pack(side="left", fill="x", expand=True)
        self.title_label = tk.Label(
            text_col,
            text=title,
            bg=p.surface,
            fg=p.text,
            font=theme.font(FONT_EMPHASIS, True),
            anchor="w",
            justify="left",
        )
        self.title_label.pack(fill="x")
        self.subtitle_label: tk.Label | None = None
        if subtitle:
            self.subtitle_label = tk.Label(
                text_col,
                text=subtitle,
                bg=p.surface,
                fg=p.text_muted,
                font=theme.font(FONT_AUX),
                anchor="w",
                justify="left",
                wraplength=theme.S(520),
            )
            self.subtitle_label.pack(fill="x", pady=(theme.S(2), 0))
        self.close_button = IconButton(
            head,
            theme,
            "x",
            self.close,
            variant="ghost",
            size="sm",
            tooltip=_tr("关闭 (Esc)", "Close (Esc)"),
        )
        self.close_button.pack(side="right", anchor="n")

        drag_widgets: list[tk.Misc] = [head, text_col, self.title_label, self.icon_canvas]
        if self.subtitle_label is not None:
            drag_widgets.append(self.subtitle_label)
        for widget in drag_widgets:
            widget.bind("<ButtonPress-1>", self._drag_start, add="+")
            widget.bind("<B1-Motion>", self._drag_move, add="+")
        tk.Frame(self.shell, bg=p.border, height=theme.hairline).pack(fill="x")

        # 底部先 pack（side="bottom"），内容区才能吃掉剩余高度。
        self.footer_wrap = tk.Frame(self.shell, bg=p.surface)
        self.footer_wrap.pack(side="bottom", fill="x")
        tk.Frame(self.footer_wrap, bg=p.border, height=theme.hairline).pack(fill="x")
        self.footer = tk.Frame(self.footer_wrap, bg=p.surface)
        self.footer.pack(fill="x", padx=pad, pady=(theme.S(10), theme.S(12)))

        self.body = tk.Frame(self.shell, bg=p.surface)
        self.body.pack(fill="both", expand=True, padx=pad, pady=(theme.S(14), theme.S(8)))

        self._grip: tk.Canvas | None = None
        if self.resizable:
            self._build_resize_grip()

    # ---------------------------------------------------------------- 按钮/行为
    def add_button(
        self,
        text: str,
        command: Callable[[], None],
        *,
        variant: str = "secondary",
        side: str = "right",
        icon: str | None = None,
        compact: bool = False,
    ) -> ToolButton:
        """在底部按钮区加一个按钮：主按钮先加（最右），次按钮依次往左排。"""
        gap = self.theme.S(8)
        button = ToolButton(
            self.footer, text, command, self.theme, variant=variant, icon=icon, compact=compact
        )
        if side == "right":
            padx = (0, gap) if self._right_buttons else (0, 0)
            self._right_buttons += 1
        else:
            padx = (gap, 0) if self._left_buttons else (0, 0)
            self._left_buttons += 1
        button.pack(side=side, padx=padx)
        return button

    def bind_primary(self, handler: Callable[[], None]) -> None:
        """Enter 触发主按钮（输入框里按 Enter 也会冒泡到这里）。"""
        self.win.bind("<Return>", lambda _event: (handler(), "break")[1])

    def bind_close(self, handler: Callable[[], None]) -> None:
        self.win.bind("<Escape>", lambda _event: (handler(), "break")[1])

    def _on_escape(self, _event=None):
        self.close()
        return "break"

    def close(self) -> None:
        """关闭：先释放 grab 再销毁，保证焦点回到父窗口。"""
        if self._closed:
            return
        self._closed = True
        try:
            self.win.grab_release()
        except tk.TclError:
            pass
        try:
            self.win.destroy()
        except tk.TclError:
            pass

    # ---------------------------------------------------------------- 尺寸/定位
    def _screen_limits(self) -> tuple[int, int]:
        win = self.win
        return (
            max(win.winfo_screenwidth(), self.theme.S(320)),
            max(win.winfo_screenheight(), self.theme.S(240)),
        )

    def _center_xy(self, width: int, height: int) -> tuple[int, int]:
        """相对父窗口居中（垂直方向略偏上，视觉重心更稳）。"""
        root = self.root
        screen_w, screen_h = self._screen_limits()
        try:
            viewable = bool(root is not None and root.winfo_viewable())
        except (tk.TclError, AttributeError):
            viewable = False
        if viewable:
            px = int(root.winfo_rootx())
            py = int(root.winfo_rooty())
            pw = int(root.winfo_width())
            ph = int(root.winfo_height())
            x = px + max((pw - width) // 2, 0)
            y = py + max((ph - height) // 3, 0)
        else:
            x = (screen_w - width) // 2
            y = (screen_h - height) // 3
        x = max(theme_margin(self.theme), min(x, screen_w - width - theme_margin(self.theme)))
        y = max(
            theme_margin(self.theme),
            min(y, screen_h - height - theme_margin(self.theme) * 3),
        )
        return int(x), int(y)

    def present(self, focus: tk.Misc | None = None) -> None:
        """按请求尺寸测量、居中、显示；模态时抓取输入。"""
        win = self.win
        try:
            win.update_idletasks()
            width = max(win.winfo_reqwidth(), self._width)
            height = max(win.winfo_reqheight(), self._height)
            screen_w, screen_h = self._screen_limits()
            width = min(width, screen_w - theme_margin(self.theme) * 2)
            height = min(height, screen_h - theme_margin(self.theme) * 3)
            self._min_w = max(width, self._width)
            self._min_h = max(height, self._height)
            self._base_w = width
            self._base_h = height
            x, y = self._center_xy(width, height)
            win.geometry("%dx%d+%d+%d" % (int(width), int(height), x, y))
            win.deiconify()
            win.lift()
            if self.modal:
                try:
                    win.grab_set()
                except tk.TclError:
                    pass
            win.focus_force()
            if focus is not None:
                focus.focus_set()
        except tk.TclError:
            pass

    def run(self, focus: tk.Misc | None = None) -> None:
        """显示并等待关闭（仅模态）；非模态直接返回。"""
        self.present(focus)
        if not self.modal:
            return
        try:
            self.root.wait_window(self.win)
        except tk.TclError:
            pass

    def refit(self) -> None:
        """内容变高/变矮后重算窗口尺寸：保持左上角不动、水平居中扩展。"""
        win = self.win
        try:
            win.update_idletasks()
            width = max(win.winfo_reqwidth(), self._base_w)
            height = max(win.winfo_reqheight(), self._base_h)
            screen_w, screen_h = self._screen_limits()
            width = min(width, screen_w - theme_margin(self.theme) * 2)
            height = min(height, screen_h - theme_margin(self.theme) * 3)
            x = win.winfo_rootx() + (win.winfo_width() - width) // 2
            y = win.winfo_rooty()
            x = max(0, min(x, screen_w - width))
            y = max(0, min(y, screen_h - height - theme_margin(self.theme) * 3))
            win.geometry("%dx%d+%d+%d" % (int(width), int(height), int(x), int(y)))
        except tk.TclError:
            pass

    # ---------------------------------------------------------------- 拖动/缩放
    def _drag_start(self, event) -> None:
        try:
            self._drag_offset = (
                int(event.x_root) - self.win.winfo_rootx(),
                int(event.y_root) - self.win.winfo_rooty(),
            )
        except tk.TclError:
            self._drag_offset = None

    def _drag_move(self, event) -> None:
        if self._drag_offset is None:
            return
        try:
            x = int(event.x_root) - self._drag_offset[0]
            y = int(event.y_root) - self._drag_offset[1]
            self.win.geometry("+%d+%d" % (x, max(y, 0)))
        except tk.TclError:
            pass

    def _build_resize_grip(self) -> None:
        """右下角缩放握把：overrideredirect 窗口没有系统边框，只能自绘。"""
        theme = self.theme
        p = self.palette
        size = theme.S(14)
        grip = tk.Canvas(
            self.win,
            width=size,
            height=size,
            bg=p.surface,
            bd=0,
            highlightthickness=0,
            cursor="size_nw_se",
        )
        grip.place(relx=1.0, rely=1.0, anchor="se", x=-theme.S(2), y=-theme.S(2))
        for offset in (4, 8, 12):
            step = theme.S(offset)
            grip.create_line(size - step, size - 1, size - 1, size - step, fill=p.text_subtle)
        grip.bind("<ButtonPress-1>", self._resize_start)
        grip.bind("<B1-Motion>", self._resize_move)
        self._grip = grip

    def _resize_start(self, event) -> None:
        try:
            self._resize_origin = (
                int(event.x_root),
                int(event.y_root),
                self.win.winfo_width(),
                self.win.winfo_height(),
            )
        except tk.TclError:
            self._resize_origin = None

    def _resize_move(self, event) -> None:
        if self._resize_origin is None:
            return
        start_x, start_y, start_w, start_h = self._resize_origin
        try:
            width = max(start_w + int(event.x_root) - start_x, self._min_w)
            height = max(start_h + int(event.y_root) - start_y, self._min_h)
            self.win.geometry("%dx%d" % (width, height))
        except tk.TclError:
            pass


def theme_margin(theme: ThemeContext) -> int:
    """窗口离屏幕边缘的安全距离（任务栏/圆角都留一点）。"""
    return theme.S(8)


# ==================================================================== 确认/错误
def _severity(title: str) -> tuple[str, str]:
    """按标题猜严重程度：警告类用 warning 图标，其余按错误处理。"""
    text = str(title or "").lower()
    if "警告" in str(title) or "注意" in str(title) or "warn" in text:
        return "warning", "warning"
    return "error", "danger"


def _button_text(text: str) -> str:
    """按钮文案本地化：调用方传中文、i18n 表里有词条就翻，没有就用局部对照。"""
    value = str(text or "")
    if not i18n.is_en():
        return value
    extra = {
        "确定": "OK",
        "取消": "Cancel",
        "清空": "Clear",
        "应用": "Apply",
        "复制": "Copy",
        "复制全部": "Copy all",
        "复制详情": "Copy details",
        "已复制": "Copied",
        "自动适配": "Auto-fit",
        "恢复自动配色": "Reset to auto",
    }
    return extra.get(value) or i18n.t(value)


def _copy_to_clipboard(root: tk.Misc, text: str) -> None:
    try:
        root.clipboard_clear()
        root.clipboard_append(text)
    except tk.TclError:
        pass


def confirm(
    root: tk.Misc,
    theme: ThemeContext,
    title: str,
    message: str,
    *,
    confirm_text: str = "确定",
    cancel_text: str = "取消",
    danger: bool = True,
) -> bool:
    """破坏性操作确认（删除/清空/覆盖）。返回用户是否确认。"""
    p = theme.palette
    result = {"ok": False}
    sheet = Sheet(
        root,
        theme,
        _localized(title),
        icon="warning",
        tone="danger" if danger else "accent",
    )
    if message:
        tk.Label(
            sheet.body,
            text=_localized(message),
            bg=p.surface,
            fg=p.text,
            font=theme.font(FONT_BODY),
            anchor="w",
            justify="left",
            wraplength=theme.S(460),
        ).pack(fill="x")

    def ok() -> None:
        result["ok"] = True
        sheet.close()

    sheet.add_button(
        _button_text(confirm_text),
        ok,
        # 暗色下 on_accent 是深色，danger-solid 的深字压浅红不好读；
        # 用 danger（红字幽灵）反而更清楚，浅色仍保持实心红的主操作感。
        variant=("danger-solid" if not theme.is_dark else "danger") if danger else "primary",
    )
    sheet.add_button(_button_text(cancel_text), sheet.close, variant="secondary")
    sheet.bind_primary(ok)
    sheet.run()
    return result["ok"]


def show_error(
    root: tk.Misc, theme: ThemeContext, title: str, message: str, detail: str = ""
) -> None:
    """错误详情：一句人话解释 + 可展开的等宽详情，方便用户把堆栈贴给开发者。"""
    p = theme.palette
    title_text = _localized(title)
    icon, tone = _severity(title_text)
    sheet = Sheet(root, theme, title_text, icon=icon, tone=tone, width=480)
    if message:
        tk.Label(
            sheet.body,
            text=_localized(message),
            bg=p.surface,
            fg=p.text,
            font=theme.font(FONT_BODY),
            anchor="w",
            justify="left",
            wraplength=theme.S(460),
        ).pack(fill="x")
    if detail:
        lines = max(len(detail.splitlines()), 1)
        toggle_text = _tr("详情（%d 行）", "Details (%d lines)") % lines
        holder = tk.Frame(sheet.body, bg=p.surface)
        state = {"open": False}

        def build_detail() -> None:
            if holder.winfo_children():
                return
            box, _widget = _text_panel(holder, theme, detail, height=9)
            box.pack(fill="x")

        def toggle_detail() -> None:
            if state["open"]:
                holder.pack_forget()
                toggle.set_icon("chevron-right")
                toggle.set_text(toggle_text)
                state["open"] = False
            else:
                build_detail()
                holder.pack(fill="x", pady=(theme.S(6), 0))
                toggle.set_icon("chevron-down")
                toggle.set_text(_tr("收起详情", "Hide details"))
                state["open"] = True
            sheet.refit()

        toggle = ToolButton(
            sheet.body,
            toggle_text,
            toggle_detail,
            theme,
            variant="ghost",
            compact=True,
            icon="chevron-right",
            align="left",
        )
        toggle.pack(anchor="w", pady=(theme.S(8), 0))

        copy_holder: dict[str, ToolButton] = {}

        def copy_detail() -> None:
            _copy_to_clipboard(root, detail)
            button = copy_holder.get("button")
            if button is None:
                return
            try:
                button.set_text(_button_text("已复制"))
            except tk.TclError:
                return

            def restore() -> None:
                try:
                    button.set_text(_button_text("复制详情"))
                except tk.TclError:
                    pass

            root.after(1400, restore)

        copy_button = ToolButton(
            sheet.footer,
            _button_text("复制详情"),
            copy_detail,
            theme,
            variant="secondary",
            icon="copy",
        )
        copy_button.pack(side="left")
        copy_holder["button"] = copy_button
    sheet.add_button(_button_text("关闭"), sheet.close, variant="primary")
    sheet.bind_primary(sheet.close)
    sheet.run()


def show_text(
    root: tk.Misc,
    theme: ThemeContext,
    title: str,
    text: str,
    *,
    subtitle: str = "",
    resizable: bool = True,
    width: int = 760,
    height: int = 460,
) -> None:
    """只读文本报告（复现校验结果、Origin 导入结果等）；可复制、可调整大小。"""
    sheet = Sheet(
        root,
        theme,
        _localized(title),
        icon="file",
        subtitle=_localized(subtitle),
        resizable=resizable,
        width=width,
        height=height,
    )
    box, _widget = _text_panel(sheet.body, theme, text, wrap="word")
    box.pack(fill="both", expand=True)
    sheet.add_button(
        _button_text("复制全部"),
        lambda: _copy_to_clipboard(root, text),
        variant="secondary",
        side="left",
        icon="copy",
    )
    sheet.add_button(_button_text("关闭"), sheet.close, variant="primary")
    sheet.bind_primary(sheet.close)
    sheet.run()


def show_log(
    root: tk.Misc,
    theme: ThemeContext,
    title: str,
    text: str,
    *,
    subtitle: str = "",
    on_export: Callable[[], None] | None = None,
) -> tk.Toplevel:
    """非模态日志查看窗口：可调整大小、复制、可选导出；不阻塞主界面。"""
    sheet = Sheet(
        root,
        theme,
        _localized(title),
        icon="file",
        subtitle=_localized(subtitle),
        modal=False,
        resizable=True,
        width=780,
        height=540,
    )
    p = theme.palette
    toolbar = tk.Frame(sheet.body, bg=p.surface)
    toolbar.pack(fill="x", pady=(0, theme.S(8)))
    ToolButton(
        toolbar,
        _button_text("复制全部"),
        lambda: _copy_to_clipboard(root, text),
        theme,
        variant="secondary",
        compact=True,
        icon="copy",
    ).pack(side="left")
    if on_export is not None:
        ToolButton(
            toolbar,
            i18n.t("导出日志"),
            on_export,
            theme,
            variant="secondary",
            compact=True,
            icon="export",
        ).pack(side="left", padx=(theme.S(6), 0))
    box, _widget = _text_panel(sheet.body, theme, text, wrap="word")
    box.pack(fill="both", expand=True)
    sheet.add_button(_button_text("关闭"), sheet.close, variant="primary")
    sheet.bind_primary(sheet.close)
    sheet.present()
    return sheet.win


# ==================================================================== 进度
class _ProgressBar(tk.Canvas):
    """细进度条：圆角槽 + 强调色填充，没有百分比数字也一眼看出进度。"""

    def __init__(self, parent, theme: ThemeContext, *, height: int = 6):
        self.theme = theme
        self.palette = p = theme.palette
        self._height = theme.S(height)
        self._value = 0.0
        super().__init__(
            parent, height=self._height, bg=p.surface, bd=0, highlightthickness=0, takefocus=0
        )
        self.bind("<Configure>", lambda _event: self._redraw())
        self._redraw()

    def set_value(self, value: float) -> None:
        self._value = max(0.0, min(1.0, float(value)))
        self._redraw()

    def _redraw(self) -> None:
        try:
            self.delete("all")
            width = self.winfo_width()
            height = self.winfo_height()
            if width <= 2 or height <= 2:
                return
            radius = height / 2.0
            round_rect(self, 0, 0, width, height, radius, fill=self.palette.chip_bg, outline="")
            fill_width = width * self._value
            if fill_width >= height:
                round_rect(
                    self, 0, 0, fill_width, height, radius, fill=self.palette.accent, outline=""
                )
        except tk.TclError:
            pass


class ProgressDialog:
    """通用进度 sheet：细进度条 + 当前文件名（省略号）+ 计数 + 取消。

    Origin 导入、批量导出这类长操作可以直接用：
        dialog = ProgressDialog(root, theme, "正在导入 Origin", total=len(files))
        dialog.present()
        for index, file in enumerate(files, 1):
            ...
            dialog.set_progress(index, filename=file)
        dialog.close()
    """

    def __init__(
        self,
        root: tk.Misc,
        theme: ThemeContext,
        title: str,
        *,
        total: int = 0,
        on_cancel: Callable[[], None] | None = None,
    ):
        self.theme = theme
        self._total = max(int(total), 0)
        self._done = 0
        self._on_cancel = on_cancel
        p = theme.palette
        self.sheet = Sheet(root, theme, _localized(title), icon="download", modal=False, width=520)
        body = self.sheet.body
        self._name_label = tk.Label(
            body,
            text=_tr("准备中…", "Preparing…"),
            bg=p.surface,
            fg=p.text,
            font=theme.font(FONT_BODY),
            anchor="w",
            justify="left",
        )
        self._name_label.pack(fill="x")
        self._bar = _ProgressBar(body, theme)
        self._bar.pack(fill="x", pady=(theme.S(10), theme.S(8)))
        row = tk.Frame(body, bg=p.surface)
        row.pack(fill="x")
        self._count_label = tk.Label(
            row, text="0 / 0", bg=p.surface, fg=p.text_muted, font=theme.font(FONT_AUX), anchor="w"
        )
        self._count_label.pack(side="left")
        self._percent_label = tk.Label(
            row, text="0%", bg=p.surface, fg=p.text_subtle, font=theme.font(FONT_AUX), anchor="e"
        )
        self._percent_label.pack(side="right")
        self._font = theme.font_obj(FONT_BODY)
        # 进度框没有"主按钮"：Enter 不应该误触取消
        self.sheet.add_button(_button_text("取消"), self._cancel, variant="secondary", icon="x")

    def _cancel(self) -> None:
        if self._on_cancel is not None:
            try:
                self._on_cancel()
            except Exception:  # 取消回调不能让进度框崩掉
                pass
        self.close()

    def present(self) -> None:
        self.sheet.present()

    def set_progress(
        self, done: int, *, total: int | None = None, filename: str | None = None
    ) -> None:
        if total is not None:
            self._total = max(int(total), 0)
        self._done = max(int(done), 0)
        if filename is not None:
            try:
                available = max(self._name_label.winfo_width() - self.theme.S(4), self.theme.S(120))
            except tk.TclError:
                available = self.theme.S(120)
            self._name_label.configure(text=ellipsize(self._font, filename, available))
        total = self._total
        ratio = (self._done / total) if total > 0 else 0.0
        self._bar.set_value(ratio)
        self._count_label.configure(text="%d / %d" % (self._done, total))
        self._percent_label.configure(text="%d%%" % int(round(ratio * 100)))
        try:
            self.sheet.root.update_idletasks()
        except tk.TclError:
            pass

    def close(self) -> None:
        self.sheet.close()


# ==================================================================== 数值输入
def ask_float(
    root: tk.Misc,
    theme: ThemeContext,
    title: str,
    prompt: str,
    initial: float = 0.0,
    *,
    unit: str = "",
    allow_zero: bool = True,
) -> float | None:
    """输入一个数（缩放倍数/平移量）。非法输入在框内提示，不再弹第二个框。"""
    p = theme.palette
    result: dict = {"value": None}
    sheet = Sheet(root, theme, _localized(title), icon="input", width=400)
    if prompt:
        tk.Label(
            sheet.body,
            text=_localized(prompt),
            bg=p.surface,
            fg=p.text,
            font=theme.font(FONT_BODY),
            anchor="w",
            justify="left",
            wraplength=theme.S(400),
        ).pack(fill="x")
    entry_row = tk.Frame(sheet.body, bg=p.surface)
    entry_row.pack(fill="x", pady=(theme.S(10), 0))
    var = tk.StringVar(value="%g" % float(initial))
    entry = ttk.Entry(entry_row, textvariable=var, font=theme.font(FONT_BODY), style="TEntry")
    entry.pack(side="left", fill="x", expand=True)
    if unit:
        tk.Label(
            entry_row, text=unit, bg=p.surface, fg=p.text_muted, font=theme.font(FONT_AUX)
        ).pack(side="left", padx=(theme.S(8), 0))
    err = _error_label(sheet.body, theme)
    err.pack(fill="x", pady=(theme.S(4), 0))
    _kbd_hint(
        sheet.body,
        theme,
        ("↑", "↓"),
        _tr("微调 ±1；Shift ±10；Ctrl ±0.1", "Step ±1; Shift ±10; Ctrl ±0.1"),
    ).pack(fill="x", pady=(theme.S(6), 0))

    def parse() -> tuple[str, float | None]:
        """返回 (非法原因, 数值)：只在一处定义合法性，实时提示与确认共用。"""
        text = var.get().strip()
        if not text:
            return (
                _tr("请输入数字（例如 1.5 或 1e-3）。", "Enter a number (e.g. 1.5 or 1e-3)."),
                None,
            )
        try:
            value = float(text)
        except ValueError:
            return (
                _tr("请输入数字（例如 1.5 或 1e-3）。", "Enter a number (e.g. 1.5 or 1e-3)."),
                None,
            )
        if not allow_zero and abs(value) < 1e-15:
            return _tr("数值不能为 0。", "Value cannot be zero."), None
        return "", value

    def validate(*_args) -> None:
        message, _value = parse()
        try:
            err.configure(text=message)
        except tk.TclError:
            pass

    var.trace_add("write", validate)
    validate()

    def nudge(delta: float) -> None:
        """↑/↓ 微调：↑ +1、Shift +10、Ctrl +0.1（反向同理）；非法输入从初值起步。"""
        _message, value = parse()
        base = float(initial) if value is None else value
        var.set("%g" % (base + delta))

    def ok(event=None) -> None:
        message, value = parse()
        if value is None:
            err.configure(text=message)
            return
        result["value"] = value
        sheet.close()

    for sequence, delta in (
        ("<Up>", 1.0),
        ("<Shift-Up>", 10.0),
        ("<Control-Up>", 0.1),
        ("<Down>", -1.0),
        ("<Shift-Down>", -10.0),
        ("<Control-Down>", -0.1),
    ):
        entry.bind(sequence, lambda _e, d=delta: (nudge(d), "break")[1])
    sheet.add_button(_button_text("确定"), ok, variant="primary")
    sheet.add_button(_button_text("取消"), sheet.close, variant="secondary")
    sheet.bind_primary(ok)
    entry.after_idle(lambda: entry.selection_range(0, "end"))
    sheet.run(focus=entry)
    return result["value"]


def ask_range(
    root: tk.Misc,
    theme: ThemeContext,
    title: str,
    label_lo: str,
    label_hi: str,
    lo: float,
    hi: float,
) -> tuple[float, float] | None:
    """输入一个区间 [lo, hi]（积分/FWHM 手动模式）。"""
    p = theme.palette
    result: dict = {"value": None}
    sheet = Sheet(
        root,
        theme,
        _localized(title),
        icon="ruler",
        subtitle=_tr(
            "输入上下限；上限必须大于下限。", "Enter both bounds; upper must exceed lower."
        ),
        width=400,
    )
    form = tk.Frame(sheet.body, bg=p.surface)
    form.pack(fill="x")
    labels = [_localized_label(label_lo), _localized_label(label_hi)]
    _form_column(form, theme, labels)
    vars_: dict[str, tk.StringVar] = {}
    entries: list[ttk.Entry] = []
    for row, (key, label, value) in enumerate((("lo", labels[0], lo), ("hi", labels[1], hi))):
        var = tk.StringVar(value="%.6g" % float(value))
        entry = _add_form_row(form, theme, row, label, var)
        vars_[key] = var
        entries.append(entry)
    err = _error_label(sheet.body, theme)
    err.pack(fill="x", pady=(theme.S(2), 0))

    def ok(event=None) -> None:
        try:
            a = float(vars_["lo"].get())
            b = float(vars_["hi"].get())
        except ValueError:
            err.configure(text=_tr("上下限都必须是数字。", "Both bounds must be numbers."))
            return
        if b <= a:
            err.configure(text=_tr("上限必须大于下限。", "Upper bound must exceed lower bound."))
            return
        result["value"] = (a, b)
        sheet.close()

    sheet.add_button(_button_text("确定"), ok, variant="primary")
    sheet.add_button(_button_text("取消"), sheet.close, variant="secondary")
    sheet.bind_primary(ok)
    entries[0].after_idle(lambda: entries[0].selection_range(0, "end"))
    sheet.run(focus=entries[0])
    return result["value"]


def ask_axis_range(
    root: tk.Misc,
    theme: ThemeContext,
    title: str,
    xlim: tuple[float, float],
    ylim: tuple[float, float],
    which: str = "both",
    *,
    x_unit: str = "nm",
    y_log: bool = False,
) -> dict | None:
    """调整坐标范围。返回 {"xlim": (lo,hi) | None, "ylim": (...)}，取消返回 None。"""
    p = theme.palette
    result: dict = {"value": None}
    instruction = _tr(
        "留空表示不修改；支持 1e-3 这类科学计数法。",
        "Leave a field empty to keep it; scientific notation such as 1e-3 is accepted.",
    )
    if y_log:
        instruction += " " + _tr(
            "当前对数纵轴：纵轴上下限都必须大于 0。",
            "Log y-axis is on: both y bounds must be greater than 0.",
        )
    sheet = Sheet(root, theme, _localized(title), icon="fit", subtitle=instruction, width=460)
    want_x = which in ("x", "both")
    want_y = which in ("y", "both")
    rows: list[tuple[str, str, float]] = []
    if want_x:
        rows.append(
            (
                "xmin",
                "横轴下限（%s）" % x_unit if not i18n.is_en() else "X min (%s)" % x_unit,
                xlim[0],
            )
        )
        rows.append(
            (
                "xmax",
                "横轴上限（%s）" % x_unit if not i18n.is_en() else "X max (%s)" % x_unit,
                xlim[1],
            )
        )
    if want_y:
        rows.append(("ymin", "纵轴下限" if not i18n.is_en() else "Y min", ylim[0]))
        rows.append(("ymax", "纵轴上限" if not i18n.is_en() else "Y max", ylim[1]))
    form = tk.Frame(sheet.body, bg=p.surface)
    form.pack(fill="x")
    _form_column(form, theme, [row[1] for row in rows])
    vars_: dict[str, tk.StringVar] = {}
    entries: list[ttk.Entry] = []
    for index, (key, label, value) in enumerate(rows):
        var = tk.StringVar(value="%.6g" % float(value))
        entry = _add_form_row(form, theme, index, label, var)
        vars_[key] = var
        entries.append(entry)
    err = _error_label(sheet.body, theme)
    err.pack(fill="x", pady=(theme.S(2), 0))

    def ok(event=None) -> None:
        vals: dict[str, float] = {}
        for key, var in vars_.items():
            text = var.get().strip()
            if not text:
                continue
            try:
                vals[key] = float(text)
            except ValueError:
                err.configure(text=_tr("「%s」不是数字。", '"%s" is not a number.') % text)
                return
        if "xmin" in vals and "xmax" in vals and vals["xmax"] <= vals["xmin"]:
            err.configure(
                text=_tr("横轴上限需要大于下限。", "X upper bound must exceed the lower one.")
            )
            return
        if "ymin" in vals and "ymax" in vals and vals["ymax"] <= vals["ymin"]:
            err.configure(
                text=_tr("纵轴上限需要大于下限。", "Y upper bound must exceed the lower one.")
            )
            return
        if y_log and "ymin" in vals and vals["ymin"] <= 0:
            err.configure(
                text=_tr(
                    "对数纵轴的下限必须大于 0。", "Log y-axis lower bound must be greater than 0."
                )
            )
            return
        payload: dict = {"xlim": None, "ylim": None}
        if "xmin" in vals or "xmax" in vals:
            payload["xlim"] = (vals.get("xmin", xlim[0]), vals.get("xmax", xlim[1]))
        if "ymin" in vals or "ymax" in vals:
            payload["ylim"] = (vals.get("ymin", ylim[0]), vals.get("ymax", ylim[1]))
        result["value"] = payload
        sheet.close()

    def auto_fit() -> None:
        result["value"] = {"auto": True}
        sheet.close()

    sheet.add_button(
        _button_text("自动适配"), auto_fit, variant="secondary", side="left", icon="fit"
    )
    sheet.add_button(_button_text("确定"), ok, variant="primary")
    sheet.add_button(_button_text("取消"), sheet.close, variant="secondary")
    sheet.bind_primary(ok)
    if entries:
        entries[0].after_idle(lambda: entries[0].selection_range(0, "end"))
    sheet.run(focus=entries[0] if entries else None)
    return result["value"]


def ask_choice(
    root: tk.Misc, theme: ThemeContext, title: str, message: str, options: list[tuple[str, str]]
) -> str | None:
    """多选一（导出格式、复现方式等）。返回选中的 key。"""
    p = theme.palette
    result: dict = {"value": None}
    sheet = Sheet(root, theme, _localized(title), icon="sliders", width=400)
    if message:
        tk.Label(
            sheet.body,
            text=_localized(message),
            bg=p.surface,
            fg=p.text,
            font=theme.font(FONT_BODY),
            anchor="w",
            justify="left",
            wraplength=theme.S(420),
        ).pack(fill="x", pady=(0, theme.S(8)))
    _style_sheet_controls(theme)
    var = tk.StringVar(value=options[0][0] if options else "")
    for key, label in options:
        ttk.Radiobutton(
            sheet.body,
            text=label,
            value=key,
            variable=var,
            style="Sheet.TRadiobutton",
        ).pack(anchor="w", pady=(0, theme.S(4)))

    def ok(event=None) -> None:
        result["value"] = var.get()
        sheet.close()

    sheet.add_button(_button_text("确定"), ok, variant="primary")
    sheet.add_button(_button_text("取消"), sheet.close, variant="secondary")
    sheet.bind_primary(ok)
    sheet.run()
    return result["value"]


def ask_smooth(
    root: tk.Misc, theme: ThemeContext, curves: list[tuple[str, int]]
) -> tuple[str, int, int] | None:
    """选择平滑算法和参数，以选中光谱的最少采样点数为上限。"""
    sheet = Sheet(
        root,
        theme,
        _tr("光谱平滑", "Smooth spectra"),
        icon="wave",
        width=430,
        subtitle=_tr(
            "平滑选中的 %d 条光谱，可撤销。",
            "Smooth %d selected spectra. You can undo this change.",
        )
        % len(curves),
    )
    _style_sheet_controls(theme)
    p = theme.palette
    shortest_name, shortest_size = min(curves, key=lambda curve: curve[1])
    max_window = shortest_size if shortest_size % 2 else shortest_size - 1
    initial_window = max(3, min(9, max_window))
    method = tk.StringVar(value="local_polynomial")
    window = tk.StringVar(value=str(initial_window))
    degree = tk.StringVar(value=str(min(3, initial_window - 2)))
    for key, label in (
        ("local_polynomial", _tr("局部多项式", "Local polynomial")),
        ("moving_average", _tr("移动平均", "Moving average")),
        ("median", _tr("中值滤波", "Median filter")),
    ):
        ttk.Radiobutton(
            sheet.body, text=label, variable=method, value=key, style="Sheet.TRadiobutton"
        ).pack(anchor="w", pady=(0, theme.S(4)))

    fields = tk.Frame(sheet.body, bg=p.surface)
    fields.pack(fill="x", pady=(theme.S(8), theme.S(4)))
    entry = ttk.Entry(fields, textvariable=window, width=8, font=theme.font(FONT_BODY))
    order = ttk.Combobox(
        fields,
        textvariable=degree,
        values=("1", "2", "3", "4"),
        width=5,
        font=theme.font(FONT_BODY),
        style="Sheet.TCombobox",
    )
    for row, (label, widget) in enumerate(
        (
            (_tr("窗口点数", "Window points"), entry),
            (_tr("多项式阶数", "Polynomial degree"), order),
        )
    ):
        tk.Label(fields, text=label, bg=p.surface, fg=p.text, font=theme.font(FONT_BODY)).grid(
            row=row, column=0, sticky="w", padx=(0, theme.S(12)), pady=theme.S(2)
        )
        widget.grid(row=row, column=1, sticky="w", pady=theme.S(2))
    error = _error_label(sheet.body, theme)
    error.configure(wraplength=theme.S(394), height=2, anchor="nw")
    error.pack(fill="x")
    result = None

    def parse() -> tuple[int | None, str]:
        try:
            size = int(window.get())
        except ValueError:
            size = 0
        if size < 3 or size % 2 == 0:
            return None, _tr("窗口须为不小于 3 的奇数。", "Enter an odd window size of at least 3.")
        if size > shortest_size:
            return (
                None,
                _tr("「%s」只有 %d 个采样点。", "“%s” has only %d samples.")
                % (shortest_name, shortest_size),
            )
        if method.get() == "local_polynomial" and size <= int(degree.get()) + 1:
            return None, _tr(
                "窗口点数至少比多项式阶数多 2。",
                "The window needs at least two more points than the degree.",
            )
        return size, ""

    def update(*_args) -> None:
        order.configure(state="readonly" if method.get() == "local_polynomial" else "disabled")
        _size, message = parse()
        error.configure(text=message)
        apply_button.set_enabled(not message)

    def ok() -> None:
        nonlocal result
        size, _message = parse()
        if size is not None:
            result = method.get(), size, int(degree.get())
            sheet.close()

    apply_button = sheet.add_button(_tr("应用平滑", "Apply smoothing"), ok, variant="primary")
    sheet.add_button(_button_text("取消"), sheet.close, variant="secondary")
    sheet.bind_primary(ok)
    for var in (method, window, degree):
        var.trace_add("write", update)
    update()
    entry.after_idle(lambda: entry.selection_range(0, "end"))
    sheet.run(focus=entry)
    return result


def ask_derivative(
    root: tk.Misc, theme: ThemeContext, curves: list[tuple[str, np.ndarray]]
) -> tuple[str, int] | None:
    """选择对波长求导的算法和窗口，确认前显示实际窗口跨度。"""
    sheet = Sheet(root, theme, _tr("光谱微分", "Differentiate spectra"), icon="wave", width=430)
    p = theme.palette
    tk.Label(
        sheet.body,
        text=_tr(
            "对波长计算一阶和二阶导数。两端使用单侧窗口，对噪声更敏感。",
            "Compute both derivatives with respect to wavelength. One-sided windows at the edges are more sensitive to noise.",
        ),
        font=theme.font(FONT_BODY),
        bg=p.surface,
        fg=p.text,
        wraplength=theme.S(398),
        justify="left",
        anchor="w",
    ).pack(fill="x", pady=(0, theme.S(8)))
    _style_sheet_controls(theme)
    method = tk.StringVar(value="local_polynomial")
    window = tk.StringVar(value="9")
    for key, label in (
        ("local_polynomial", _tr("局部三次多项式", "Local cubic polynomial")),
        ("finite_difference", _tr("有限差分（3 点）", "Finite differences (3 points)")),
    ):
        ttk.Radiobutton(
            sheet.body, text=label, variable=method, value=key, style="Sheet.TRadiobutton"
        ).pack(anchor="w", pady=(0, theme.S(4)))

    row = tk.Frame(sheet.body, bg=p.surface)
    row.pack(fill="x", pady=(theme.S(6), 0))
    tk.Label(
        row,
        text=_tr("窗口点数", "Window points"),
        bg=p.surface,
        fg=p.text,
        font=theme.font(FONT_BODY),
    ).pack(side="left", padx=(0, theme.S(8)))
    entry = ttk.Entry(row, textvariable=window, width=8, font=theme.font(FONT_BODY))
    entry.pack(side="left")
    span = tk.Label(
        sheet.body, bg=p.surface, fg=p.text_muted, font=theme.font(FONT_AUX), anchor="w"
    )
    span.pack(fill="x", pady=(theme.S(4), 0))
    error = _error_label(sheet.body, theme)
    error.pack(fill="x")
    shortest_name, shortest_wl = min(curves, key=lambda curve: curve[1].size)
    result = None

    def parse() -> tuple[int | None, str]:
        if method.get() == "finite_difference":
            size = 3
        else:
            try:
                size = int(window.get())
            except ValueError:
                size = 0
            if size < 5 or size % 2 == 0:
                return None, _tr(
                    "窗口须为不小于 5 的奇数。", "Enter an odd window size of at least 5."
                )
        if size > shortest_wl.size:
            return (
                None,
                _tr("%s 只有 %d 个采样点。", "%s has only %d samples.")
                % (shortest_name, shortest_wl.size),
            )
        return size, ""

    def update(*_args) -> None:
        if method.get() == "finite_difference":
            row.pack_forget()
        elif not row.winfo_manager():
            row.pack(before=span, fill="x", pady=(theme.S(6), 0))
        size, message = parse()
        error.configure(text=message)
        span.configure(text="")
        if size is not None:
            widths = [wl[size - 1 :] - wl[: 1 - size] for _name, wl in curves]
            lo = min(float(values.min()) for values in widths)
            hi = max(float(values.max()) for values in widths)
            if np.isfinite([lo, hi]).all() and lo > 0:
                lo_text, hi_text = f"{lo:.4g}", f"{hi:.4g}"
                width_text = lo_text if lo_text == hi_text else f"{lo_text}–{hi_text}"
                span.configure(
                    text=_tr("窗口跨度约 %s nm", "Window spans about %s nm") % width_text
                )

    def ok() -> None:
        nonlocal result
        size, _message = parse()
        if size is not None:
            result = (method.get(), size)
            sheet.close()

    window.trace_add("write", update)
    method.trace_add("write", update)
    update()
    sheet.add_button(_tr("计算", "Compute"), ok, variant="primary")
    sheet.add_button(_button_text("取消"), sheet.close, variant="secondary")
    sheet.bind_primary(ok)
    sheet.run(focus=entry)
    return result


# ==================================================================== 配色
def _preset_grid(
    parent: tk.Frame,
    theme: ThemeContext,
    selected_key: str,
    on_select: Callable[[str], None],
) -> tuple[tk.Frame, dict[str, tuple[tk.Frame, tk.Label, GradientStrip]]]:
    """三列预设卡片：渐变条 + 名称，选中卡片用 accent 描边。"""
    p = theme.palette
    grid = tk.Frame(parent, bg=p.surface)
    grid.pack(fill="x")
    columns = 3
    for column in range(columns):
        grid.columnconfigure(column, weight=1, uniform="preset")
    frames: dict[str, tuple[tk.Frame, tk.Label, GradientStrip]] = {}
    for index, preset in enumerate(GRADIENT_PRESETS):
        selected = preset.key == selected_key
        cell = tk.Frame(
            grid,
            bg=p.surface_alt,
            bd=0,
            highlightthickness=2,
            highlightbackground=p.accent if selected else p.border,
            cursor="hand2",
        )
        cell.grid(
            row=index // columns,
            column=index % columns,
            sticky="nsew",
            padx=(0 if index % columns == 0 else theme.S(6), 0),
            pady=(0, theme.S(6)),
        )
        label = tk.Label(
            cell,
            text=i18n.tr(preset.label_zh, preset.label_en),
            bg=p.surface_alt,
            fg=p.accent if selected else p.text,
            font=theme.font(FONT_AUX, selected),
            anchor="w",
            cursor="hand2",
        )
        label.pack(fill="x", padx=theme.S(6), pady=(theme.S(4), 0))
        strip = GradientStrip(
            cell, theme, preset.key, height=12, interactive=False, show_marker=False
        )
        # Canvas 默认请求宽度 378px，会把整窗撑到 1200+；交给 grid/pack 决定实际宽度
        strip.configure(width=1)
        strip.pack(fill="x", padx=theme.S(6), pady=(theme.S(3), theme.S(5)))
        for widget in (cell, label, strip):
            widget.bind("<Button-1>", lambda _e, key=preset.key: on_select(key))
        frames[preset.key] = (cell, label, strip)
    return grid, frames


def _highlight_preset(
    frames: dict[str, tuple[tk.Frame, tk.Label, GradientStrip]],
    selected_key: str,
    theme: ThemeContext,
) -> None:
    p = theme.palette
    for key, (cell, label, _strip) in frames.items():
        selected = key == selected_key
        try:
            cell.configure(highlightbackground=p.accent if selected else p.border)
            label.configure(
                fg=p.accent if selected else p.text,
                font=theme.font(FONT_AUX, selected),
            )
        except tk.TclError:
            pass


def _swatch_row(
    parent: tk.Frame,
    theme: ThemeContext,
    colors: list[str],
    on_pick: Callable[[int, str], None],
    selected: str,
) -> tuple[tk.Frame, list[tk.Frame]]:
    p = theme.palette
    row = tk.Frame(parent, bg=p.surface)
    row.pack(fill="x")
    cells: list[tk.Frame] = []
    for index, color in enumerate(colors):
        cell = tk.Frame(
            row,
            bg=color,
            width=theme.S(24),
            height=theme.S(20),
            bd=0,
            highlightthickness=2,
            highlightbackground=p.accent if color == selected else p.border,
            cursor="hand2",
        )
        cell.pack(side="left", padx=(0, theme.S(4)))
        cell.pack_propagate(False)
        cell.bind("<Button-1>", lambda _e, i=index, c=color: on_pick(i, c))
        cells.append(cell)
    return row, cells


def _mark_swatches(
    cells: list[tk.Frame], colors: list[str], selected: str, theme: ThemeContext
) -> None:
    p = theme.palette
    for cell, color in zip(cells, colors):
        try:
            cell.configure(highlightbackground=p.accent if color == selected else p.border)
        except tk.TclError:
            pass


def pick_curve_color(
    root: tk.Misc,
    theme: ThemeContext,
    spectrum_name: str,
    current_color: str,
    preset_key: str = DEFAULT_GRADIENT,
) -> tuple[bool, str | None]:
    """返回 (是否确认, 颜色)。颜色为 None 表示恢复自动配色。"""
    p = theme.palette
    result: dict = {"accepted": False, "color": None}
    state = {
        "preset": preset_for(preset_key).key,
        "color": normalize_hex(current_color) or sample_gradient(preset_key, 0.5),
        "syncing": False,
    }
    sheet = Sheet(
        root,
        theme,
        _tr("曲线颜色", "Curve color") + " · " + str(spectrum_name),
        icon="palette",
        subtitle=_tr(
            "选择渐变方案、拖动渐变条取色，或直接输入十六进制色值。",
            "Choose a gradient, drag the strip for continuous colors, or enter a hex value.",
        ),
        width=640,
    )
    body = sheet.body

    preview_row = tk.Frame(body, bg=p.surface)
    preview_row.pack(fill="x")
    preview = tk.Canvas(
        preview_row,
        bg=p.surface_sunken,
        height=theme.S(84),
        bd=0,
        highlightthickness=theme.hairline,
        highlightbackground=p.border,
    )
    preview.pack(side="left", fill="x", expand=True)
    side = tk.Frame(preview_row, bg=p.surface)
    side.pack(side="left", fill="y", padx=(theme.S(12), 0))
    tk.Label(
        side,
        text=_tr("色值", "Hex"),
        bg=p.surface,
        fg=p.text_muted,
        font=theme.font(FONT_MICRO),
        anchor="w",
    ).pack(fill="x")
    hex_var = tk.StringVar(value=state["color"])
    hex_entry = ttk.Entry(
        side,
        textvariable=hex_var,
        width=10,
        font=theme.font(FONT_AUX, mono=True),
        style="TEntry",
    )
    hex_entry.pack(fill="x", pady=(theme.S(3), 0))
    err = _error_label(side, theme)
    err.pack(fill="x", pady=(theme.S(3), 0))

    tk.Label(
        body,
        text=_tr("渐变方案", "Gradient presets"),
        bg=p.surface,
        fg=p.text_muted,
        font=theme.font(FONT_AUX, True),
        anchor="w",
    ).pack(fill="x", pady=(theme.S(12), theme.S(6)))
    _grid, preset_frames = _preset_grid(body, theme, state["preset"], lambda _key: None)

    strip = GradientStrip(
        body,
        theme,
        state["preset"],
        height=28,
        value=nearest_gradient_t(state["preset"], state["color"]),
    )
    strip.configure(width=1)
    strip.pack(fill="x", pady=(theme.S(10), theme.S(8)))

    swatch_host = tk.Frame(body, bg=p.surface)
    swatch_host.pack(fill="x")
    swatches: list[str] = []
    swatch_cells: list[tk.Frame] = []

    def rebuild_swatches() -> None:
        nonlocal swatches, swatch_cells
        for child in swatch_host.winfo_children():
            child.destroy()
        swatches = gradient_colors(state["preset"], 12)
        _row, swatch_cells = _swatch_row(
            swatch_host,
            theme,
            swatches,
            lambda _index, color: choose_swatch(color),
            state["color"],
        )

    def set_preview(color: str) -> None:
        state["color"] = color
        _draw_curve_preview(preview, theme, color)
        _mark_swatches(swatch_cells, swatches, color, theme)
        if normalize_hex(color):
            state["syncing"] = True
            hex_var.set(color)
            state["syncing"] = False

    def choose_swatch(color: str) -> None:
        value = nearest_gradient_t(state["preset"], color)
        strip.set_value(value)
        set_preview(color)
        err.configure(text="")

    def choose_preset(key: str) -> None:
        state["preset"] = preset_for(key).key
        strip.set_preset(state["preset"])
        _highlight_preset(preset_frames, state["preset"], theme)
        rebuild_swatches()
        color = sample_gradient(state["preset"], strip.get())
        strip.set_value(nearest_gradient_t(state["preset"], color))
        set_preview(color)
        err.configure(text="")

    for key, (cell, label, preset_strip) in preset_frames.items():
        for widget in (cell, label, preset_strip):
            widget.bind("<Button-1>", lambda _e, k=key: choose_preset(k), add="+")

    def on_strip(value: float) -> None:
        color = sample_gradient(state["preset"], value)
        set_preview(color)

    strip._on_change = on_strip

    def on_hex(*_args) -> None:
        if state["syncing"]:
            return
        color = normalize_hex(hex_var.get())
        if color is None:
            err.configure(text=_tr("请输入 #rrggbb", "Enter #rrggbb"))
            return
        err.configure(text="")
        strip.set_value(nearest_gradient_t(state["preset"], color))
        set_preview(color)

    hex_var.trace_add("write", on_hex)

    rebuild_swatches()
    set_preview(state["color"])
    preview.bind("<Configure>", lambda _event: _draw_curve_preview(preview, theme, state["color"]))

    def reset_auto() -> None:
        result.update(accepted=True, color=None)
        sheet.close()

    def ok(event=None) -> None:
        color = normalize_hex(hex_var.get())
        if color is None:
            err.configure(text=_tr("请输入 #rrggbb", "Enter #rrggbb"))
            return
        result.update(accepted=True, color=color)
        sheet.close()

    sheet.add_button(
        _tr("恢复自动配色", "Reset to auto"),
        reset_auto,
        variant="ghost",
        side="left",
        icon="palette",
    )
    sheet.add_button(_tr("应用", "Apply"), ok, variant="primary")
    sheet.add_button(_tr("取消", "Cancel"), sheet.close, variant="secondary")
    sheet.bind_primary(ok)
    sheet.run(focus=strip)
    return result["accepted"], result["color"]


def choose_gradient(
    root: tk.Misc,
    theme: ThemeContext,
    *,
    selected_count: int,
    total_count: int,
    preset_key: str = DEFAULT_GRADIENT,
) -> dict | None:
    """返回 {preset, reverse, scope}；取消时返回 None。"""
    p = theme.palette
    result: dict = {"value": None}
    state = {"preset": preset_for(preset_key).key, "reverse": False}
    sheet = Sheet(
        root,
        theme,
        _tr("应用渐变配色", "Apply gradient colors"),
        icon="palette",
        subtitle=_tr(
            "沿所选渐变均匀分配颜色；已有自定义颜色会被替换。",
            "Distribute colors evenly along the selected gradient; custom colors will be replaced.",
        ),
        width=640,
    )
    body = sheet.body
    tk.Label(
        body,
        text=_tr("渐变方案", "Gradient presets"),
        bg=p.surface,
        fg=p.text_muted,
        font=theme.font(FONT_AUX, True),
        anchor="w",
    ).pack(fill="x", pady=(0, theme.S(6)))
    _grid, preset_frames = _preset_grid(body, theme, state["preset"], lambda _key: None)

    sample = tk.Canvas(
        body,
        bg=p.surface_sunken,
        height=theme.S(88),
        bd=0,
        highlightthickness=theme.hairline,
        highlightbackground=p.border,
    )
    sample.pack(fill="x", pady=(theme.S(10), theme.S(6)))

    preview_host = tk.Frame(body, bg=p.surface)
    preview_host.pack(fill="x")

    scope_row = tk.Frame(body, bg=p.surface)
    scope_row.pack(fill="x", pady=(theme.S(12), theme.S(4)))
    tk.Label(
        scope_row,
        text=_tr("应用到", "Apply to"),
        bg=p.surface,
        fg=p.text,
        font=theme.font(FONT_BODY),
        anchor="w",
    ).pack(side="left")
    scope_var = tk.StringVar(value="selected" if selected_count else "all")
    _style_sheet_controls(theme)
    for key, label in (
        ("selected", _tr("选中曲线", "Selected spectra")),
        ("all", _tr("全部曲线", "All spectra")),
    ):
        button = ttk.Radiobutton(
            scope_row,
            text=label,
            value=key,
            variable=scope_var,
            style="Sheet.TRadiobutton",
        )
        if key == "selected" and not selected_count:
            button.configure(state="disabled")
        button.pack(side="left", padx=(theme.S(10), 0))
    tk.Label(
        scope_row,
        text="(%d / %d)" % (selected_count, total_count),
        bg=p.surface,
        fg=p.text_muted,
        font=theme.font(FONT_AUX),
    ).pack(side="left", padx=(theme.S(8), 0))

    reverse_var = tk.BooleanVar(value=False)
    reverse_check = ttk.Checkbutton(
        body,
        text=_tr("反向渐变", "Reverse gradient"),
        variable=reverse_var,
        style="Sheet.TCheckbutton",
        command=lambda: rebuild_preview(),
    )
    reverse_check.pack(anchor="w", pady=(theme.S(4), 0))

    def rebuild_preview() -> None:
        for child in preview_host.winfo_children():
            child.destroy()
        colors = gradient_colors(state["preset"], 10, reverse=reverse_var.get())
        _swatch_row(preview_host, theme, colors, lambda _i, _c: None, "")
        state["reverse"] = bool(reverse_var.get())
        sample_colors = gradient_colors(state["preset"], 3, reverse=state["reverse"])
        _draw_sample_curves(sample, theme, sample_colors)

    def choose_preset(key: str) -> None:
        state["preset"] = preset_for(key).key
        _highlight_preset(preset_frames, state["preset"], theme)
        rebuild_preview()

    for key, (cell, label, preset_strip) in preset_frames.items():
        for widget in (cell, label, preset_strip):
            widget.bind("<Button-1>", lambda _e, k=key: choose_preset(k), add="+")
    rebuild_preview()
    sample.bind("<Configure>", lambda _event: rebuild_preview())

    def ok(event=None) -> None:
        result["value"] = {
            "preset": state["preset"],
            "reverse": bool(reverse_var.get()),
            "scope": scope_var.get(),
        }
        sheet.close()

    sheet.add_button(_tr("应用渐变", "Apply gradient"), ok, variant="primary")
    sheet.add_button(_tr("取消", "Cancel"), sheet.close, variant="secondary")
    sheet.bind_primary(ok)
    sheet.run()
    return result["value"]
