"""快捷键：全局按键绑定、Esc 取消、F1 快捷键总览、关于窗口。

APP_TITLE / SHORTCUTS 定义在本模块，main_window.py 再导出一次，保持旧引用路径可用。
v3 起快捷键总览改成独立的分组表格窗口（Kbd 键帽 + 过滤框），关于窗口也独立成关于 sheet。
"""

from __future__ import annotations

import importlib.util
import tkinter as tk
from tkinter import ttk

from .. import __version__
from . import dialogs, i18n, icons
from .canvas import Tool
from .theme import FONT_AUX, FONT_BODY, FONT_EMPHASIS, FONT_MICRO
from .widgets import (
    Chip,
    Divider,
    EmptyState,
    Kbd,
    ScrollFrame,
    SectionHeader,
)

APP_TITLE = "光谱处理工具"

# F1 快捷键总览（顺序即展示顺序；改绑定必须同步这张表）
SHORTCUTS = [
    ("Ctrl+O", "打开光谱文件"),
    ("Ctrl+S", "保存光谱图片"),
    ("Ctrl+Z", "撤销"),
    ("Ctrl+Y", "重做"),
    ("Ctrl+A", "全选光谱"),
    ("Ctrl+Shift+C", "复制选中曲线数据到剪贴板"),
    ("Ctrl+F", "聚焦光谱过滤框"),
    ("Delete", "删除选中的光谱"),
    ("F", "自动适配坐标范围"),
    ("G", "显示 / 隐藏网格"),
    ("L", "线性 / 对数纵轴"),
    ("V", "显示 / 隐藏定位竖线"),
    ("Space", "鼠标拖动平移工具（再按退出）"),
    ("↑ / ↓", "列表聚焦时切换当前光谱（+Shift 连选）"),
    ("Enter / F2", "列表聚焦时重命名当前光谱"),
    ("Ctrl+Space", "列表聚焦时显示 / 隐藏当前光谱"),
    ("← / →", "微调定位竖线 0.1 nm（+Shift 1 nm）"),
    ("Esc", "退出当前工具 / 测量，再按清除标注"),
    ("F1", "快捷键总览（本窗口）"),
    ("滚轮", "以光标为中心缩放（+Shift 只缩横轴）"),
    ("数值框 ↑ / ↓", "微调 ±1（+Shift ±10，+Ctrl ±0.1）"),
    ("双击坐标轴", "手动调整坐标范围"),
    ("右键图表", "视图菜单（对数 / 网格 / 范围）"),
    ("双击列表项", "重命名光谱"),
]

# 展示分组：只引用 SHORTCUTS 的下标，保持"单一数据源"，
# 以后改快捷键只需要动上面那张表，不会出现两处文案不一致。
SHORTCUT_GROUPS: tuple[tuple[str, str, tuple[int, ...]], ...] = (
    ("文件", "File", (0, 1)),
    ("编辑与列表", "Edit & list", (2, 3, 4, 5, 6, 7, 13, 14, 15, 23)),
    ("视图", "View", (8, 9, 10, 11, 19, 21, 22)),
    ("工具与测量", "Tools & measure", (12, 17, 16, 20)),
    ("帮助", "Help", (18,)),
)

# 焦点在这些控件上时，←/→/Space/Esc 属于输入框自己（光标移动、翻页、取消编辑），
# 全局快捷键必须让路，否则在过滤框里按方向键会把定位竖线挪走。
INPUT_CLASSES = (
    "Entry",
    "TEntry",
    "Text",
    "Spinbox",
    "TSpinbox",
    "TCombobox",
    "Listbox",
    "Treeview",
    "Scale",
    "TScale",
)
# Space 还要让给"当前焦点按钮"（Tk 用空格激活获得焦点的按钮）
SPACE_CLASSES = INPUT_CLASSES + ("Button", "TButton", "Menubutton", "TMenubutton", "Checkbutton")


def _tr(zh: str, en: str) -> str:
    return i18n.tr(zh, en)


def _key_caps(parent, theme, text: str) -> tk.Frame:
    """把 "Ctrl+Space" / "↑ / ↓" 拆成横向键帽：组合键用 "+"，备选键用 "/"。"""
    p = theme.palette
    holder = tk.Frame(parent, bg=p.surface)
    text = i18n.t(str(text))
    alternatives = [part.strip() for part in text.split(" / ") if part.strip()]
    for alt_index, alternative in enumerate(alternatives):
        if alt_index:
            tk.Label(
                holder,
                text="/",
                bg=p.surface,
                fg=p.text_subtle,
                font=theme.font(FONT_MICRO),
            ).pack(side="left", padx=theme.S(3))
        chunks = [chunk.strip() for chunk in alternative.split("+") if chunk.strip()]
        for chunk_index, chunk in enumerate(chunks or [alternative]):
            if chunk_index:
                tk.Label(
                    holder,
                    text="+",
                    bg=p.surface,
                    fg=p.text_subtle,
                    font=theme.font(FONT_MICRO),
                ).pack(side="left", padx=theme.S(1))
            Kbd(holder, theme, chunk, tone="on_surface").pack(side="left")
    return holder


class _ShortcutSheet:
    """快捷键总览窗口：非模态、可缩放、输入即筛的分组表格。"""

    def __init__(self, root: tk.Misc, theme):
        self.root = root
        self.theme = theme
        p = self.palette = theme.palette
        self.sheet = dialogs.Sheet(
            root,
            theme,
            _tr("快捷键总览", "Keyboard shortcuts"),
            icon="keyboard",
            subtitle=i18n.t("离屏操作都能用键盘完成；Esc 随时取消当前工具"),
            modal=False,
            resizable=True,
            width=760,
            height=640,
        )
        body = self.sheet.body
        p = self.palette

        filter_row = tk.Frame(body, bg=p.surface)
        filter_row.pack(fill="x", pady=(0, theme.S(10)))
        search = tk.Canvas(
            filter_row,
            width=theme.S(15),
            height=theme.S(15),
            bg=p.surface,
            bd=0,
            highlightthickness=0,
        )
        search.pack(side="left", padx=(0, theme.S(8)))
        icons.draw_icon(
            search, "search", theme.S(15) / 2.0, theme.S(15) / 2.0, float(theme.S(15)), p.text_muted
        )
        self.query = tk.StringVar(value="")
        self.query.trace_add("write", lambda *_args: self._rebuild())
        self.entry = ttk.Entry(
            filter_row, textvariable=self.query, font=theme.font(FONT_BODY), style="TEntry"
        )
        self.entry.pack(side="left", fill="x", expand=True)
        self.count_label = tk.Label(
            filter_row,
            text="",
            bg=p.surface,
            fg=p.text_subtle,
            font=theme.font(FONT_AUX),
            anchor="e",
        )
        self.count_label.pack(side="right", padx=(theme.S(10), 0))

        self.scroll = ScrollFrame(body, theme, background=p.surface, padding=0)
        self.scroll.pack(fill="both", expand=True)
        self._rebuild()

        hint = tk.Frame(self.sheet.footer, bg=p.surface)
        hint.pack(side="left")
        Kbd(hint, theme, "Esc", tone="on_surface").pack(side="left")
        tk.Label(
            hint,
            text=_tr("关闭", "Close"),
            bg=p.surface,
            fg=p.text_muted,
            font=theme.font(FONT_MICRO),
        ).pack(side="left", padx=(theme.S(6), 0))
        self.sheet.add_button(_tr("关闭", "Close"), self.sheet.close, variant="primary")
        self.sheet.win.bind("<F1>", lambda _event: (self.sheet.close(), "break")[1])
        self.sheet.present(focus=self.entry)

    # ---------------------------------------------------------------- 构建
    def _matches(self, query: str, key: str, desc: str) -> bool:
        if not query:
            return True
        haystack = (str(key) + " " + str(desc)).lower()
        return all(token in haystack for token in query.split())

    def _rebuild(self) -> None:
        try:
            query = self.query.get().strip().lower()
        except tk.TclError:
            return
        body = self.scroll.body
        for child in body.winfo_children():
            child.destroy()
        shown = 0
        for zh, en, indexes in SHORTCUT_GROUPS:
            rows = []
            for index in indexes:
                key, desc = SHORTCUTS[index]
                desc = i18n.t(desc)
                if self._matches(query, key, desc):
                    rows.append((key, desc))
            if not rows:
                continue
            shown += len(rows)
            self._add_group(body, _tr(zh, en), rows)
        if shown == 0:
            EmptyState(
                body,
                self.theme,
                icon="search",
                title=_tr("没有匹配的快捷键", "No matching shortcuts"),
                hint=_tr(
                    "换个关键词试试，或按 Esc 关闭。", "Try another keyword, or press Esc to close."
                ),
            ).pack(fill="x", pady=self.theme.S(40))
        self.count_label.configure(text="%d / %d" % (shown, len(SHORTCUTS)))
        self.scroll.bind_wheel_recursive()
        self.scroll.scroll_to(0.0)

    def _add_group(self, parent, title: str, rows: list[tuple[str, str]]) -> None:
        theme = self.theme
        p = self.palette
        group = tk.Frame(parent, bg=p.surface)
        group.pack(fill="x", pady=(0, theme.S(12)))
        SectionHeader(group, theme, title, count=len(rows)).pack(fill="x")
        tables = tk.Frame(group, bg=p.surface)
        tables.pack(fill="x", pady=(theme.S(6), 0))
        tables.columnconfigure(0, weight=1, uniform="shortcut-table")
        tables.columnconfigure(1, weight=1, uniform="shortcut-table")
        half = (len(rows) + 1) // 2
        for column, chunk in enumerate((rows[:half], rows[half:])):
            table = tk.Frame(tables, bg=p.surface)
            table.grid(
                row=0,
                column=column,
                sticky="nsew",
                padx=(0 if column == 0 else theme.S(18), 0),
            )
            table.columnconfigure(0, weight=1)
            for row_index, (key, desc) in enumerate(chunk):
                row = tk.Frame(table, bg=p.surface)
                row.grid(row=row_index, column=0, sticky="ew", pady=theme.S(3))
                row.columnconfigure(0, weight=1)
                tk.Label(
                    row,
                    text=desc,
                    bg=p.surface,
                    fg=p.text,
                    font=theme.font(FONT_BODY),
                    anchor="w",
                    justify="left",
                    wraplength=theme.S(196),
                ).grid(row=0, column=0, sticky="w")
                _key_caps(row, theme, key).grid(row=0, column=1, sticky="e", padx=(theme.S(8), 0))


def show_shortcuts_window(root: tk.Misc, theme, *, existing=None) -> tk.Toplevel:
    """打开（或前置）快捷键总览窗口；非模态，不阻塞主界面。"""
    if existing is not None:
        try:
            if existing.winfo_exists():
                existing.deiconify()
                existing.lift()
                existing.focus_force()
                return existing
        except tk.TclError:
            pass
    return _ShortcutSheet(root, theme).sheet.win


# ==================================================================== 关于
def _has_module(name: str) -> bool:
    try:
        return importlib.util.find_spec(name) is not None
    except (ImportError, ValueError):
        return False


def _about_dependencies() -> list[tuple[str, str]]:
    """(显示名, 模块名)：装了显示"可用"，没装显示"未安装"，不抛异常。"""
    return [
        ("Tkinter", "tkinter"),
        ("Matplotlib", "matplotlib"),
        ("NumPy", "numpy"),
        ("python-docx", "docx"),
        (_tr("originpro（Origin 联动）", "originpro (Origin link)"), "originpro"),
        ("Pillow", "PIL"),
    ]


def show_about_window(root: tk.Misc, theme) -> tk.Toplevel:
    """关于窗口：logo、应用名、版本、一句说明与依赖可用性。模态（关闭后才能继续）。"""
    p = theme.palette
    sheet = dialogs.Sheet(
        root,
        theme,
        _tr("关于", "About") + " " + i18n.tr(APP_TITLE, "Spectra Workbench"),
        icon="spectrum",
        modal=True,
        width=520,
    )
    body = sheet.body

    logo = tk.Canvas(
        body, width=theme.S(56), height=theme.S(56), bg=p.surface, bd=0, highlightthickness=0
    )
    icons.draw_icon(
        logo, "spectrum", theme.S(56) / 2.0, theme.S(56) / 2.0, float(theme.S(56)), p.accent
    )
    logo.pack(pady=(theme.S(2), theme.S(8)))
    tk.Label(
        body,
        text=i18n.tr(APP_TITLE, "Spectra Workbench"),
        bg=p.surface,
        fg=p.text,
        font=theme.font(FONT_EMPHASIS, True),
        anchor="center",
    ).pack(fill="x")
    Chip(body, theme, "v%s" % __version__, tone="accent").pack(pady=(theme.S(6), 0))
    tk.Label(
        body,
        text=_tr(
            "吸收 / 发射光谱处理工具\n"
            "多光谱叠加 · 归一化 / 缩放 · 扣基线 · 积分与半高全宽 · 日志复现",
            "Absorption / emission spectra workbench\n"
            "Overlays · normalization · baseline · area & FWHM · reproducible log",
        ),
        bg=p.surface,
        fg=p.text_muted,
        font=theme.font(FONT_BODY),
        anchor="center",
        justify="center",
        wraplength=theme.S(430),
    ).pack(fill="x", pady=(theme.S(12), theme.S(4)))
    Divider(body, theme).pack(fill="x", pady=theme.S(12))
    SectionHeader(body, theme, _tr("组件与依赖", "Components & dependencies")).pack(fill="x")
    grid = tk.Frame(body, bg=p.surface)
    grid.pack(fill="x", pady=(theme.S(6), 0))
    grid.columnconfigure(1, weight=1)
    for row_index, (label, module) in enumerate(_about_dependencies()):
        available = _has_module(module)
        tk.Label(
            grid,
            text=label,
            bg=p.surface,
            fg=p.text,
            font=theme.font(FONT_AUX),
            anchor="w",
        ).grid(row=row_index, column=0, sticky="w", pady=theme.S(2))
        Chip(
            grid,
            theme,
            _tr("可用", "Available") if available else _tr("未安装", "Not installed"),
            tone="success" if available else "outline",
        ).grid(row=row_index, column=1, sticky="e", pady=theme.S(2))
        grid.rowconfigure(row_index, minsize=theme.S(22))
    sheet.add_button(_tr("关闭", "Close"), sheet.close, variant="primary")
    sheet.bind_primary(sheet.close)
    sheet.run()
    return sheet.win


class ShortcutMixin:
    """注册全局快捷键并维护快捷键 / 关于弹窗。"""

    # ================================================================ 快捷键
    def _bind_shortcuts(self) -> None:
        root = self.root
        bindings = [
            ("<Control-o>", lambda _e: self._open_files()),
            ("<Control-s>", lambda _e: self._save_figure()),
            ("<Control-z>", lambda _e: self._undo()),
            ("<Control-Z>", lambda _e: self._undo()),
            ("<Control-y>", lambda _e: self._redo()),
            ("<Control-Y>", lambda _e: self._redo()),
            ("<Control-Shift-Z>", lambda _e: self._redo()),
            ("<Control-a>", lambda _e: self.controller.select_all()),
            ("<Control-Shift-C>", lambda _e: self._copy_selected_curves()),
            ("<Control-f>", lambda _e: self._focus_filter()),
            ("<Delete>", lambda _e: self._delete_selected()),
            ("<F>", lambda _e: self._autoscale()),
            ("<G>", lambda _e: self._toggle_grid()),
            ("<L>", lambda _e: self._toggle_y_log()),
            ("<V>", lambda _e: self._toggle_vline()),
            # Space = 拖动平移工具开关（与工具面板按钮同一个入口，状态机只认一个 Tool）
            ("<space>", lambda _e: self._toggle_space_tool()),
            # ←/→ 微调定位竖线：0.1 nm；Shift 提速到 1 nm
            ("<Left>", lambda _e: self._nudge_vline(-0.1)),
            ("<Right>", lambda _e: self._nudge_vline(0.1)),
            ("<Shift-Left>", lambda _e: self._nudge_vline(-1.0)),
            ("<Shift-Right>", lambda _e: self._nudge_vline(1.0)),
            ("<Escape>", self._on_escape),
            ("<F1>", lambda _e: self._show_shortcuts()),
        ]
        for sequence, handler in bindings:
            root.bind(sequence, handler)

    def _focus_filter(self):
        """Ctrl+F：聚焦左栏过滤框（在任何焦点位置都可用）。"""
        listing = getattr(self, "_spectrum_list", None)
        if listing is None:
            return None
        listing.focus_filter()
        return "break"

    def _focus_class(self) -> str:
        """当前焦点控件的 Tk 类名；焦点不在本窗口/取不到时返回空串。"""
        try:
            widget = self.root.focus_get()
        except (tk.TclError, KeyError):
            return ""
        if widget is None:
            return ""
        try:
            return str(widget.winfo_class())
        except tk.TclError:
            return ""

    def _toggle_space_tool(self):
        """Space：切换"拖动平移"工具（等价于点面板上的按钮）。"""
        if self._focus_class() in SPACE_CLASSES:
            return None  # 输入框/按钮优先，不抢空格
        self._toggle_drag_tool("shift")
        return "break"

    def _nudge_vline(self, delta_nm: float):
        """←/→：把定位竖线平移 delta_nm（竖线不存在时先在光谱中点创建）。"""
        if self._focus_class() in INPUT_CLASSES:
            return None  # 光标在输入框里，方向键归输入框
        state = self.controller.state
        if not state.spectra:
            self._toast.show(
                i18n.tr(
                    "请先打开光谱，再用 ←/→ 微调定位竖线。",
                    "Open a spectrum, then use ←/→ to nudge the guide line.",
                ),
                "warning",
            )
            return "break"
        if state.vline_nm is None:
            cur = state.current() or (
                state.selected()[0] if state.selected() else state.spectra[-1]
            )
            if cur.wl.size == 0:
                return "break"
            self.controller.set_vline(float(cur.wl.min() + cur.wl.max()) / 2.0, visible=True)
        elif not state.vline_visible:
            self.controller.set_vline(state.vline_nm, visible=True)
        self.controller.set_vline_nm(float(state.vline_nm) + float(delta_nm))
        return "break"

    def _on_escape(self, _event=None):
        """Esc：先退出工具/测量，再清测量标注；输入框里按 Esc 只管输入框自己。"""
        if self._focus_class() in INPUT_CLASSES:
            return None
        if self._tool != Tool.IDLE or self._measure_mode:
            self._exit_tool()
            return "break"
        state = self.controller.state
        if state.area_range_nm is not None:
            self.controller.clear_area_highlight()
        elif state.fwhm_marks:
            self.controller.clear_fwhm_marks()
        return "break"

    # ================================================================ 帮助/主题
    def _show_shortcuts(self) -> None:
        win = show_shortcuts_window(
            self.root, self.theme, existing=getattr(self, "_shortcut_win", None)
        )
        self._shortcut_win = win

    def _show_about(self) -> None:
        show_about_window(self.root, self.theme)
