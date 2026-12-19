"""左栏（光谱列表 + 处理面板）与右栏（测量 + 日志）面板。

v3 重做（对照 _dev/DESIGN.md）：
- 光谱列表改成自绘圆角行：左侧选中指示条 + 颜色圆点 + 省略号名称 + 可见性图标；
  过滤框内嵌搜索图标与清除按钮，列表为空 / 无匹配时在列表区里画空状态。
- 处理面板按「数据处理 / 平移缩放 / 测量」三组排布，整块放进 ScrollFrame，
  窗口变矮时先滚动而不是把撤销 / 重做按钮裁掉。
- 测量页用 StatTile 指标卡 + 紧凑明细行；日志页用等宽 Text + 自绘细滚动条。
- 所有颜色都来自 theme.palette，字号只用六档令牌，间距一律 theme.S(...) 缩放。
"""

from __future__ import annotations

import tkinter as tk
from collections.abc import Callable

from .._compat import zip_strict
from ..core.analysis import (
    FIRST_PEAK_METHOD_D2_MULTISCALE,
    FIRST_PEAK_METHOD_D2_RED_EDGE_FIT,
    FIRST_PEAK_METHOD_LEGACY,
)
from . import i18n, icons
from .colors import resolve_spectrum_colors
from .menu import radio, show_context_menu
from .theme import (
    FONT_AUX,
    FONT_BODY,
    FONT_MICRO,
    GAP_MD,
    GAP_SM,
    GAP_XS,
    ThemeBindings,
    ThemeContext,
    mix,
)
from .widgets import (
    Chip,
    Divider,
    EmptyState,
    IconButton,
    ScrollBar,
    ScrollFrame,
    SectionHeader,
    StatTile,
    ToolButton,
    Tooltip,
    ellipsize,
    parent_bg,
    round_rect,
)

ROW_HEIGHT = 32  # 光谱列表行高（设计契约要求 32）
DRAG_THRESHOLD = 4  # 按下后纵向移动超过该像素才进入框选，避免吃掉单击
RESULT_ROW_HEIGHT = 26  # 测量明细行高
RESULT_MAX_ROWS = 6  # 明细最多显示 6 条，其余折叠成"…共 N 条"
PROCESSING_MAX_HEIGHT = 360  # 处理面板默认最多占这么高，再高就滚动


def _format_num(value, digits: int = 4) -> str:
    """数值格式化：积分结果保留 4 位有效数字；无效值给长横线。"""
    try:
        return "%.*g" % (digits, float(value))
    except (TypeError, ValueError):
        return "—"


def _format_interval(start, end, unit: str) -> str:
    """区间脚注：440–500 nm。"""
    try:
        return "%.4g–%.4g %s" % (float(start), float(end), str(unit or ""))
    except (TypeError, ValueError):
        return ""


def _format_fwhm(value) -> str:
    """FWHM 数值（3 位小数）；无效值给长横线。"""
    try:
        return "%.3f" % float(value)
    except (TypeError, ValueError):
        return "—"


class SpectrumList(tk.Frame):
    """带颜色圆点 / 可见性开关 / 过滤 / 双击重命名 / 拖拽框选的光谱列表。

    行是 Canvas 自绘的（Listbox 塞不下圆点和图标按钮），但交互语义与 v2 完全一致：
    单击选中（Ctrl 反选 / Shift 连选）、拖拽框选（含边缘自动滚动）、双击重命名、
    右键菜单、滚轮、↑↓/Home/End 移动、Enter/F2 重命名、Ctrl+Space 切换显示。
    """

    def __init__(
        self,
        parent,
        theme: ThemeContext,
        *,
        on_selection: Callable[[list, str | None], None],
        on_visibility: Callable[[str, bool], None],
        on_rename: Callable[[str, str], None],
        on_context_menu: Callable | None = None,
        on_color: Callable[[str], None] | None = None,
    ):
        p = theme.palette
        super().__init__(parent, bg=p.surface, bd=0, highlightthickness=0)
        self.theme = theme
        self.palette = p
        self.on_selection = on_selection
        self.on_visibility = on_visibility
        self.on_rename = on_rename
        self.on_context_menu = on_context_menu
        self.on_color = on_color

        self._spectra: list = []
        self._selected: set[str] = set()
        self._current: str | None = None
        self._filter = ""
        self._filtered: list = []
        self._dot_colors: dict[str, str] = {}
        self._hover_index = -1
        self._eye_hover_index = -1
        self._last_cursor = ""
        self._last_canvas_size: tuple[int, int] | None = None
        self._cfg_redraw_job: str | None = None
        self._anchor_id: str | None = None
        self._rename_entry: tk.Entry | None = None
        self._measure_cache: dict[tuple[str, bool], int] = {}
        self._scrollbar_visible = True

        # 框选（拖拽多选）状态：按下只记录起点，纵向移动超过阈值才转为框选
        self._press: dict | None = None
        self._drag_widget: tuple[int, int] | None = None
        self._dragging = False
        self._marquee_id: int | None = None
        self._marquee_bounds: tuple | None = None
        self._marquee_hits: set[str] = set()
        self._autoscroll_job: str | None = None
        self._autoscroll_dir = 0
        self._tooltip = Tooltip(self, theme)

        self._apply_metrics()
        self._build_filter()
        self._build_list()
        self._bind_canvas()
        self._sync_placeholder()
        self._sync_clear()

    # ---------------------------------------------------------------- 构建
    def _apply_metrics(self) -> None:
        """重算行高 / 字体 / 图标尺寸（构建与换主题时都要走一遍）。"""
        theme = self.theme
        self._row_h = theme.S(ROW_HEIGHT)
        self._drag_threshold = theme.S(DRAG_THRESHOLD)
        self._bar_w = theme.S(6)  # 左侧选中指示条宽度
        self._dot_r = theme.S(5)  # 颜色圆点半径（直径 S(10)）
        self._eye_size = theme.S(15)  # 可见性图标边长
        self._font = theme.font_obj(FONT_BODY)
        self._font_bold = theme.font_obj(FONT_BODY, True)
        self._measure_cache.clear()

    def _build_filter(self) -> None:
        """过滤框：搜索图标 + 输入框 + 占位提示 + 清除按钮。"""
        theme, p = self.theme, self.palette
        self._filter_wrap = tk.Frame(self, bg=p.surface, bd=0, highlightthickness=0)
        self._filter_wrap.pack(fill="x", pady=(0, theme.S(GAP_SM)))
        self._filter_box = tk.Frame(
            self._filter_wrap,
            bg=p.surface_sunken,
            bd=0,
            highlightthickness=theme.hairline,
            highlightbackground=p.border,
        )
        self._filter_box.pack(fill="x")

        self._search_icon = tk.Canvas(
            self._filter_box,
            width=theme.S(16),
            height=theme.S(16),
            bg=p.surface_sunken,
            bd=0,
            highlightthickness=0,
            takefocus=0,
        )
        self._search_icon.pack(side="left", padx=(theme.S(7), theme.S(2)), pady=theme.S(5))
        self._paint_search_icon()

        # 清除按钮放进固定槽位：显隐不影响输入框已经占好的宽度
        self._clear_slot = tk.Frame(
            self._filter_box, bg=p.surface_sunken, bd=0, highlightthickness=0
        )
        self._clear_slot.pack(side="right", padx=(0, theme.S(2)), pady=theme.S(2))
        self._clear_button = IconButton(
            self._clear_slot,
            theme,
            "x",
            self._clear_filter,
            size="xs",
            tooltip=i18n.tr("清除过滤条件", "Clear the filter"),
        )
        self._clear_button.pack()

        self._search_var = tk.StringVar()
        self._search_entry = tk.Entry(
            self._filter_box,
            textvariable=self._search_var,
            font=theme.font(FONT_AUX),
            bg=p.surface_sunken,
            fg=p.text,
            relief="flat",
            bd=0,
            highlightthickness=0,
            insertbackground=p.text,
        )
        self._search_entry.pack(
            side="left", fill="x", expand=True, pady=theme.S(5), padx=(0, theme.S(4))
        )

        self._placeholder = tk.Label(
            self._filter_box,
            text=i18n.tr("过滤光谱名称…", "Filter spectra…"),
            bg=p.surface_sunken,
            fg=p.text_subtle,
            font=theme.font(FONT_AUX),
            cursor="xterm",
        )
        self._placeholder.place(in_=self._search_entry, x=0, rely=0.5, anchor="w")
        self._placeholder.bind("<Button-1>", lambda _e: self._search_entry.focus_set())
        self._search_icon.bind("<Button-1>", lambda _e: self._search_entry.focus_set())

        self._search_var.trace_add("write", self._on_filter_changed)
        self._search_entry.bind("<FocusIn>", self._on_filter_focus_in, add="+")
        self._search_entry.bind("<FocusOut>", self._on_filter_focus_out, add="+")
        self._search_entry.bind("<Escape>", self._on_filter_escape)

    def _build_list(self) -> None:
        """列表区：凹陷底 + 自绘细滚动条。"""
        theme, p = self.theme, self.palette
        self._list_box = tk.Frame(
            self,
            bg=p.surface_sunken,
            bd=0,
            highlightthickness=theme.hairline,
            highlightbackground=p.border,
        )
        self._list_box.pack(fill="both", expand=True)
        self._canvas = tk.Canvas(
            self._list_box,
            bg=p.surface_sunken,
            bd=0,
            highlightthickness=0,
            takefocus=1,
            yscrollincrement=1,
            height=theme.S(120),
        )
        self._canvas.pack(side="left", fill="both", expand=True)
        self._scrollbar = ScrollBar(
            self._list_box, theme, orient="vertical", background=p.surface_sunken
        )
        self._scrollbar.pack(side="right", fill="y")
        self._scrollbar.attach(self._canvas)

    def _bind_canvas(self) -> None:
        for sequence, handler in (
            ("<Button-1>", self._on_press),
            ("<B1-Motion>", self._on_drag),
            ("<ButtonRelease-1>", self._on_release),
            ("<Double-Button-1>", self._on_double_click),
            ("<Button-3>", self._on_right_click),
            ("<Motion>", self._on_motion),
            ("<Leave>", self._on_leave),
            ("<MouseWheel>", self._on_wheel),
            ("<Configure>", self._on_configure),
            ("<Up>", lambda _e: self._move_selection(-1)),
            ("<Down>", lambda _e: self._move_selection(1)),
            ("<Shift-Up>", lambda _e: self._move_selection(-1, extend=True)),
            ("<Shift-Down>", lambda _e: self._move_selection(1, extend=True)),
            ("<Home>", lambda _e: self._move_selection("home")),
            ("<End>", lambda _e: self._move_selection("end")),
            ("<Return>", lambda _e: self._rename_current()),
            ("<F2>", lambda _e: self._rename_current()),
            ("<Control-space>", lambda _e: self._toggle_current_visibility()),
        ):
            self._canvas.bind(sequence, handler)

    # ---------------------------------------------------------------- 主题
    def on_theme(self, theme: ThemeContext) -> None:
        """原地换主题：重配颜色 / 字体 / 行高后整表重绘（选中集合不变）。"""
        self.theme = theme
        self.palette = p = theme.palette
        try:
            self.configure(bg=p.surface)
            self._filter_wrap.configure(bg=p.surface)
            self._filter_box.configure(
                bg=p.surface_sunken,
                highlightthickness=theme.hairline,
                highlightbackground=p.border,
            )
            self._search_icon.configure(bg=p.surface_sunken, width=theme.S(16), height=theme.S(16))
            self._search_icon.pack_configure(padx=(theme.S(7), theme.S(2)), pady=theme.S(5))
            self._clear_slot.configure(bg=p.surface_sunken)
            self._clear_slot.pack_configure(padx=(0, theme.S(2)), pady=theme.S(2))
            self._search_entry.configure(
                bg=p.surface_sunken,
                fg=p.text,
                font=theme.font(FONT_AUX),
                insertbackground=p.text,
            )
            self._search_entry.pack_configure(pady=theme.S(5), padx=(0, theme.S(4)))
            self._placeholder.configure(
                bg=p.surface_sunken, fg=p.text_subtle, font=theme.font(FONT_AUX)
            )
            self._list_box.configure(
                bg=p.surface_sunken,
                highlightthickness=theme.hairline,
                highlightbackground=p.border,
            )
            self._canvas.configure(bg=p.surface_sunken)
        except tk.TclError:
            pass
        self._apply_metrics()
        self._paint_search_icon()
        self._clear_button.refresh_theme(theme)
        self._scrollbar.on_theme(theme)
        self._tooltip.on_theme(theme)
        self._dot_colors = resolve_spectrum_colors(self._spectra, p.series)
        if self._rename_entry is not None:
            self._cancel_rename()
        self._sync_placeholder()
        self._redraw()

    def _paint_search_icon(self) -> None:
        theme, p = self.theme, self.palette
        try:
            self._search_icon.delete("all")
            size = float(theme.S(14))
            icons.draw_icon(
                self._search_icon,
                "search",
                theme.S(16) / 2.0,
                theme.S(16) / 2.0,
                size,
                p.text_subtle,
            )
        except tk.TclError:
            pass

    # ---------------------------------------------------------------- 数据
    def set_items(self, spectra, selected_ids, current_id) -> None:
        """整批刷新（打开 / 删除 / 撤销）：丢弃未完成的框选，避免行下标错位。"""
        self._press = None
        self._dragging = False
        self._cancel_marquee()
        self._hover_index = -1
        self._eye_hover_index = -1
        self._spectra = list(spectra or [])
        self._selected = set(selected_ids or ())
        self._current = current_id
        self._dot_colors = resolve_spectrum_colors(self._spectra, self.palette.series)
        self._recompute_filter()
        self._redraw()

    def sync_selection(self, selected_ids, current_id) -> None:
        """选中变化：只重画状态变了的行，不整表重绘（切选中是最高频操作）。"""
        old_selected = set(self._selected)
        old_current = self._current
        self._selected = set(selected_ids or ())
        self._current = current_id
        if self._current is not None and self._current in self._selected:
            self._anchor_id = self._current
        if not self._filtered:
            return
        changed = set()
        for index, sp in enumerate(self._filtered):
            was = sp.id in old_selected
            now = sp.id in self._selected
            if was != now or sp.id in (old_current, current_id):
                changed.add(index)
        if changed:
            self._redraw_rows(changed)

    def refresh_colors(self, spectra=None) -> None:
        """只重算颜色圆点并重绘，不改变选中或框选状态。"""
        if spectra is not None:
            self._spectra = list(spectra or ())
        self._dot_colors = resolve_spectrum_colors(self._spectra, self.palette.series)
        self._redraw()

    def set_filter(self, text: str) -> None:
        if text == self._search_var.get():
            return
        self._search_var.set(text or "")

    def focus_filter(self) -> None:
        """Ctrl+F：把焦点送到过滤框并全选，直接输入就替换旧条件。"""
        try:
            self._search_entry.focus_set()
            self._search_entry.select_range(0, "end")
            self._search_entry.icursor("end")
        except tk.TclError:
            pass

    def refresh_language(self) -> None:
        """语言切换后刷新过滤占位提示与画在 Canvas 里的空状态文案。"""
        try:
            self._placeholder.configure(text=i18n.tr("过滤光谱名称…", "Filter spectra…"))
        except tk.TclError:
            pass
        self._sync_placeholder()
        self._redraw()

    # ---------------------------------------------------------------- 过滤
    def _on_filter_changed(self, *_args) -> None:
        self._filter = self._search_var.get().strip().lower()
        self._sync_placeholder()
        self._sync_clear()
        self._recompute_filter()
        self._redraw()

    def _on_filter_focus_in(self, _event=None) -> None:
        try:
            self._filter_box.configure(highlightbackground=self.palette.accent)
        except tk.TclError:
            pass
        self._sync_placeholder()

    def _on_filter_focus_out(self, _event=None) -> None:
        try:
            self._filter_box.configure(highlightbackground=self.palette.border)
        except tk.TclError:
            pass
        self._sync_placeholder()

    def _on_filter_escape(self, _event=None):
        """Esc 在过滤框里先清空条件并回到列表；本来为空时交还全局 Esc。"""
        if not self._search_var.get():
            return None
        self._search_var.set("")
        try:
            self._canvas.focus_set()
        except tk.TclError:
            pass
        return "break"

    def _clear_filter(self) -> None:
        self._search_var.set("")
        try:
            self._search_entry.focus_set()
        except tk.TclError:
            pass

    def _sync_clear(self) -> None:
        """有内容才显示清除按钮。"""
        try:
            has_text = bool(self._search_var.get())
            packed = bool(self._clear_button.winfo_manager())
            if has_text and not packed:
                self._clear_button.pack()
            elif not has_text and packed:
                self._clear_button.pack_forget()
        except tk.TclError:
            pass

    def _sync_placeholder(self) -> None:
        """占位提示：聚焦或已有内容时隐藏。"""
        try:
            focused = self.focus_get() is self._search_entry
            has_text = bool(self._search_var.get())
            if focused or has_text:
                self._placeholder.place_forget()
            else:
                self._placeholder.place(in_=self._search_entry, x=0, rely=0.5, anchor="w")
        except tk.TclError:
            pass

    def _recompute_filter(self) -> None:
        if not self._filter:
            self._filtered = list(self._spectra)
        else:
            self._filtered = [sp for sp in self._spectra if self._filter in sp.name.lower()]

    # ---------------------------------------------------------------- 文本度量
    def _measure(self, text: str, bold: bool = False) -> int | None:
        """测量文本宽度（按 文本+字重 缓存：整表重绘时每行都要量）。"""
        font = self._font_bold if bold else self._font
        key = (text, bold)
        cached = self._measure_cache.get(key)
        if cached is not None:
            return cached
        try:
            width = int(font.measure(text))
        except tk.TclError:
            return None
        if len(self._measure_cache) > 800:
            self._measure_cache.clear()
        self._measure_cache[key] = width
        return width

    def _ellipsize(self, text: str, max_width: int, bold: bool = False) -> str:
        if max_width <= 0:
            return ""
        width = self._measure(text, bold)
        if width is None:
            return text
        if width <= max_width:
            return text
        ellipsis = "…"
        if (self._measure(ellipsis, bold) or 0) > max_width:
            return ""
        low, high = 0, len(text)
        while low < high:
            mid = (low + high + 1) // 2
            if (self._measure(text[:mid] + ellipsis, bold) or 0) <= max_width:
                low = mid
            else:
                high = mid - 1
        return text[:low] + ellipsis

    def _is_truncated(self, text: str, max_width: int) -> bool:
        width = self._measure(text)
        return width is not None and width > max_width

    # ---------------------------------------------------------------- 绘制
    def _row_width(self) -> int:
        try:
            width = int(self._canvas.winfo_width())
        except tk.TclError:
            width = 0
        return max(width, self.theme.S(160))

    def _text_x(self) -> int:
        """名称的起始 x：选中条 + 颜色圆点 + 间距。"""
        return self._bar_w + self.theme.S(11) + self._dot_r + self.theme.S(9)

    def _text_max_width(self, row_width: int) -> int:
        return max(
            row_width - self._text_x() - self.theme.S(30) - self.theme.S(4), self.theme.S(20)
        )

    def _redraw(self) -> None:
        try:
            self._canvas.delete("all")
        except tk.TclError:
            return
        self._marquee_id = None
        row_width = self._row_width()
        if self._filtered:
            height = self._row_h * len(self._filtered)
            self._canvas.configure(scrollregion=(0, 0, row_width, height))
        else:
            try:
                view_h = int(self._canvas.winfo_height())
            except tk.TclError:
                view_h = 0
            self._canvas.configure(scrollregion=(0, 0, row_width, max(view_h, self.theme.S(80))))
        if not self._spectra:
            title = i18n.tr("还没有打开任何光谱", "No spectra yet")
            hint = i18n.tr(
                "点上方「打开数据」，或把文件拖到启动脚本上",
                "Click “Open data” above, or drop files onto the launch script",
            )
            self._draw_empty(row_width, "folder", title, hint)
        elif not self._filtered:
            title = i18n.tr("没有匹配「%s」的光谱", "No spectra match “%s”") % self._filter
            hint = i18n.tr(
                "试试别的关键词，或点右侧 ✕ 清空过滤条件",
                "Try another keyword, or clear the filter with ✕",
            )
            self._draw_empty(row_width, "search", title, hint)
        else:
            for index, sp in enumerate(self._filtered):
                self._draw_row(index, sp, row_width)
            # 选框最后画，保证压在行内容之上（整表重绘后需要重新创建）
            self._draw_marquee()
        self._sync_scrollbar()

    def _draw_empty(self, row_width: int, icon_name: str, title: str, hint: str) -> None:
        """空状态：图标 + 标题 + 一句提示（画在列表区中央偏上）。"""
        theme, p = self.theme, self.palette
        try:
            view_h = int(self._canvas.winfo_height())
        except tk.TclError:
            view_h = 0
        center_y = max(view_h * 0.30, theme.S(58))
        icon_size = float(theme.S(30))
        icons.draw_icon(
            self._canvas,
            icon_name,
            row_width / 2.0,
            center_y,
            icon_size,
            mix(p.text_subtle, p.surface_sunken, 0.15),
        )
        wrap = max(row_width - theme.S(24), theme.S(80))
        title_y = center_y + theme.S(30)
        self._canvas.create_text(
            row_width / 2.0,
            title_y,
            text=title,
            fill=p.text,
            font=theme.font(FONT_BODY, True),
            anchor="n",
            justify="center",
            width=wrap,
        )
        self._canvas.create_text(
            row_width / 2.0,
            title_y + theme.S(20),
            text=hint,
            fill=p.text_muted,
            font=theme.font(FONT_AUX),
            anchor="n",
            justify="center",
            width=wrap,
        )

    def _redraw_rows(self, indices) -> None:
        """按行号增量重画：先删该行 tag 下的图元，再按当前状态画一遍。"""
        row_width = self._row_width()
        for index in sorted(indices):
            try:
                self._canvas.delete("row%d" % index)
            except tk.TclError:
                return
            if 0 <= index < len(self._filtered):
                self._draw_row(index, self._filtered[index], row_width)

    def _draw_row(self, index: int, sp, row_width: int) -> None:
        theme, p = self.theme, self.palette
        tag = "row%d" % index
        y0 = index * self._row_h
        y1 = y0 + self._row_h
        cy = (y0 + y1) / 2.0
        selected = sp.id in self._selected
        current = sp.id == self._current
        hovered = index == self._hover_index
        preview = sp.id in self._marquee_hits
        inset = theme.S(1)
        radius = theme.S(6)

        # 行底：选中 > 框选预览 > 悬停
        if selected:
            round_rect(
                self._canvas,
                inset,
                y0 + inset,
                row_width - inset,
                y1 - inset,
                radius,
                fill=p.accent_soft,
                tags=(tag,),
            )
        elif preview:
            round_rect(
                self._canvas,
                inset,
                y0 + inset,
                row_width - inset,
                y1 - inset,
                radius,
                fill=p.accent_faint,
                outline=p.accent,
                width=theme.S(1),
                tags=(tag,),
            )
        elif hovered:
            round_rect(
                self._canvas,
                inset,
                y0 + inset,
                row_width - inset,
                y1 - inset,
                radius,
                fill=p.hover,
                tags=(tag,),
            )
        # 左侧选中指示条（6px 宽圆角条，上下留白让它读起来像"书签"）
        if selected:
            bar_h = max(theme.S(10), self._row_h - 2 * theme.S(8))
            round_rect(
                self._canvas,
                0,
                cy - bar_h / 2.0,
                self._bar_w,
                cy + bar_h / 2.0,
                self._bar_w / 2.0,
                fill=p.accent,
                tags=(tag,),
            )
        # 颜色圆点（隐藏的光谱降为 text_subtle）
        dot_x = self._bar_w + theme.S(11)
        color = self._dot_colors.get(sp.id, p.accent)
        if not sp.visible:
            color = p.text_subtle
        self._canvas.create_oval(
            dot_x - self._dot_r,
            cy - self._dot_r,
            dot_x + self._dot_r,
            cy + self._dot_r,
            fill=color,
            outline="",
            tags=(tag,),
        )
        # 当前项：圆点外面再套一圈更细的 accent 环
        if current:
            ring = self._dot_r + theme.S(3)
            self._canvas.create_oval(
                dot_x - ring,
                cy - ring,
                dot_x + ring,
                cy + ring,
                outline=p.accent,
                width=max(1, theme.S(1)),
                tags=(tag,),
            )
        # 名称（选中加粗；隐藏降透明）
        text_x = self._text_x()
        label = self._ellipsize(sp.name, self._text_max_width(row_width), bold=selected)
        self._canvas.create_text(
            text_x,
            cy,
            text=label,
            anchor="w",
            fill=p.text if sp.visible else p.text_subtle,
            font=theme.font(FONT_BODY, bold=selected),
            tags=(tag,),
        )

        # 右侧可见性图标
        self._draw_eye(index, sp, row_width, cy, tag)

    def _draw_eye(self, index: int, sp, row_width: int, cy: float, tag: str) -> None:
        """可见性图标：隐藏用 eye-off + text_subtle；悬停 / 选中 / 当前行更明显。"""
        theme, p = self.theme, self.palette
        cx = row_width - theme.S(17)
        hovered_eye = index == self._eye_hover_index
        hovered_row = index == self._hover_index
        selected = sp.id in self._selected
        if hovered_eye or hovered_row:
            r = float(theme.S(11))
            self._canvas.create_oval(
                cx - r,
                cy - r,
                cx + r,
                cy + r,
                fill=p.hover,
                outline="",
                tags=(tag,),
            )
        if not sp.visible:
            color = p.text_muted if hovered_eye or hovered_row else p.text_subtle
            icon_name = "eye-off"
        else:
            color = p.text_muted if (hovered_eye or hovered_row or selected) else p.text_subtle
            icon_name = "eye"
        icons.draw_icon(
            self._canvas,
            icon_name,
            float(cx),
            float(cy),
            float(self._eye_size),
            color,
            tags=(tag,),
        )

    def _sync_scrollbar(self) -> None:
        """内容装得下时隐藏滚动条（避免一条全高滑块看起来像多余边框）。"""
        try:
            view_h = int(self._canvas.winfo_height())
        except tk.TclError:
            return
        content_h = self._row_h * len(self._filtered)
        need = bool(self._filtered) and content_h > max(view_h, 1) + 1
        if need == self._scrollbar_visible:
            return
        self._scrollbar_visible = need
        try:
            if need:
                self._scrollbar.pack(side="right", fill="y")
            else:
                self._scrollbar.pack_forget()
        except tk.TclError:
            pass

    # ---------------------------------------------------------------- 交互
    def _row_at(self, event) -> int | None:
        try:
            y = self._canvas.canvasy(event.y)
        except tk.TclError:
            return None
        index = int(y // self._row_h)
        if 0 <= index < len(self._filtered):
            return index
        return None

    def _eye_hit(self, event, row_width: int) -> bool:
        try:
            return int(event.x) >= row_width - self.theme.S(30)
        except (TypeError, ValueError):
            return False

    def _dot_hit(self, event) -> bool:
        try:
            x = int(event.x)
        except (TypeError, ValueError):
            return False
        return self._bar_w <= x <= self._text_x() - self.theme.S(2)

    def _on_press(self, event) -> None:
        """左键按下：只记录起点，松开时再决定是单击还是框选。"""
        self._press = None
        self._tooltip.hide()
        if self._rename_entry is not None:
            return
        try:
            self._canvas.focus_set()
        except tk.TclError:
            pass
        row_width = self._row_width()
        index = self._row_at(event)
        try:
            y = float(self._canvas.canvasy(event.y))
        except tk.TclError:
            return
        if index is not None and self._dot_hit(event):
            sp = self._filtered[index]
            self.on_selection([sp.id], sp.id)
            if self.on_color is not None:
                self.on_color(sp.id)
            return
        if index is not None and self._eye_hit(event, row_width):
            sp = self._filtered[index]
            self.on_visibility(sp.id, not sp.visible)
            return
        self._cancel_marquee()
        self._press = {
            "x": int(event.x),
            "y": y,
            "index": index,
            "state": int(getattr(event, "state", 0)),
            "base": set(self._selected),
            "current": self._current,
        }

    def _on_release(self, event) -> None:
        press = self._press
        self._press = None
        if press is None:
            return
        if self._dragging:
            self._drag_widget = (int(event.x), int(event.y))
            self._finish_marquee(press)
            return
        if self._rename_entry is not None:
            return
        index = press["index"]
        if index is None or index >= len(self._filtered):
            try:
                self._canvas.focus_set()
            except tk.TclError:
                pass
            return
        self._select_with_modifiers(self._filtered[index], index, press["state"])

    def _on_drag(self, event) -> None:
        """按住左键移动：纵向超过阈值后进入框选，实时高亮框内行。"""
        press = self._press
        if press is None:
            return
        x = int(event.x)
        try:
            y = float(self._canvas.canvasy(event.y))
        except tk.TclError:
            return
        if not self._dragging:
            if abs(y - press["y"]) < self._drag_threshold:
                return
            self._dragging = True
            self._tooltip.hide()
            try:
                self._canvas.configure(cursor="crosshair")
            except tk.TclError:
                pass
        self._drag_widget = (x, int(event.y))
        self._update_marquee()
        self._maybe_autoscroll(int(event.y))

    def _select_with_modifiers(self, sp, index: int, state: int) -> None:
        ctrl = bool(state & 0x0004)
        shift = bool(state & 0x0001)
        selected = set(self._selected)
        if ctrl:
            if sp.id in selected:
                selected.discard(sp.id)
            else:
                selected.add(sp.id)
            current = sp.id if sp.id in selected else (next(iter(selected)) if selected else None)
        elif shift and self._anchor_id is not None:
            ids = [s.id for s in self._filtered]
            if self._anchor_id in ids:
                start = ids.index(self._anchor_id)
                lo, hi = sorted((start, index))
                selected = set(ids[lo : hi + 1])
            else:
                selected = {sp.id}
            current = sp.id
        else:
            selected = {sp.id}
            current = sp.id
        if not shift or ctrl:
            self._anchor_id = sp.id
        ordered = [s.id for s in self._filtered if s.id in selected]
        self.on_selection(ordered, current)

    # ---------------------------------------------------------------- 键盘
    def _current_spectrum(self):
        for sp in self._filtered:
            if sp.id == self._current:
                return sp
        for sp in self._filtered:
            if sp.id in self._selected:
                return sp
        return None

    def _move_selection(self, delta, *, extend: bool = False):
        """↑↓/Home/End 移动当前行；Shift 扩展连选。"""
        if self._rename_entry is not None or not self._filtered:
            return "break"
        ids = [sp.id for sp in self._filtered]
        cur = self._current_spectrum()
        if cur is None:
            index = len(ids) - 1 if delta in ("end", -1) else 0
        elif delta == "home":
            index = 0
        elif delta == "end":
            index = len(ids) - 1
        else:
            index = ids.index(cur.id) + int(delta)
        index = max(0, min(len(ids) - 1, index))
        target = ids[index]
        if extend:
            anchor = self._anchor_id if self._anchor_id in ids else (cur.id if cur else target)
            start = ids.index(anchor)
            lo, hi = sorted((start, index))
            selected = set(ids[lo : hi + 1])
        else:
            selected = {target}
            self._anchor_id = target
        ordered = [sid for sid in ids if sid in selected]
        self.on_selection(ordered, target)
        self._ensure_row_visible(index)
        return "break"

    def _ensure_row_visible(self, index: int) -> None:
        try:
            height = int(self._canvas.winfo_height())
        except tk.TclError:
            return
        if height <= 0:
            return
        total = max(len(self._filtered) * self._row_h, height)
        top = index * self._row_h
        first = float(self._canvas.canvasy(0))
        if top < first:
            self._canvas.yview_moveto(max(0.0, top / total))
        elif top + self._row_h > first + height:
            self._canvas.yview_moveto(max(0.0, (top + self._row_h - height) / total))

    def _rename_current(self):
        sp = self._current_spectrum()
        if sp is None:
            return "break"
        self._start_rename(self._filtered.index(sp), sp)
        return "break"

    def _toggle_current_visibility(self):
        sp = self._current_spectrum()
        if sp is not None:
            self.on_visibility(sp.id, not sp.visible)
        return "break"

    def _on_double_click(self, event) -> None:
        # 双击直接进重命名：丢弃按下状态，避免松开后又被当成一次单击
        self._press = None
        self._tooltip.hide()
        self._cancel_marquee()
        index = self._row_at(event)
        if index is None or self._dot_hit(event):
            return
        self._start_rename(index, self._filtered[index])

    def _start_rename(self, index: int, sp) -> None:
        self._cancel_rename()
        theme, p = self.theme, self.palette
        try:
            view_top = float(self._canvas.canvasy(0))
        except tk.TclError:
            view_top = 0.0
        y = index * self._row_h - view_top
        entry = tk.Entry(
            self,
            font=theme.font(FONT_BODY),
            bg=p.surface,
            fg=p.text,
            relief="flat",
            bd=0,
            highlightthickness=theme.hairline,
            highlightbackground=p.accent,
            highlightcolor=p.accent,
            insertbackground=p.text,
        )
        entry.insert(0, sp.name)
        entry.select_range(0, "end")
        text_x = self._text_x() - theme.S(4)
        entry.place(
            x=text_x,
            y=int(y) + theme.S(3),
            width=max(self._row_width() - text_x - theme.S(34), theme.S(40)),
            height=self._row_h - theme.S(6),
        )
        entry.focus_set()
        self._rename_entry = entry

        def commit(_event=None) -> None:
            name = entry.get().strip()
            self._cancel_rename()
            if name and name != sp.name:
                self.on_rename(sp.id, name)

        entry.bind("<Return>", commit)
        entry.bind("<Escape>", lambda _e: self._cancel_rename())
        entry.bind("<FocusOut>", lambda _e: self._cancel_rename())

    def _cancel_rename(self) -> None:
        if self._rename_entry is not None:
            try:
                self._rename_entry.destroy()
            except tk.TclError:
                pass
            self._rename_entry = None

    def _on_right_click(self, event) -> None:
        self._tooltip.hide()
        index = self._row_at(event)
        sp = self._filtered[index] if index is not None else None
        if sp is not None and sp.id not in self._selected:
            self.on_selection([sp.id], sp.id)
        if self.on_context_menu is not None:
            x_root = int(getattr(event, "x_root", 0))
            y_root = int(getattr(event, "y_root", 0))
            self.on_context_menu(event, sp, x_root, y_root)

    def _on_motion(self, event) -> None:
        row_width = self._row_width()
        index = self._row_at(event)
        eye_index = index if (index is not None and self._eye_hit(event, row_width)) else -1
        changed: set[int] = set()
        if index != self._hover_index:
            changed.update(i for i in (self._hover_index, index) if i is not None and i >= 0)
        if eye_index != self._eye_hover_index:
            changed.update(i for i in (self._eye_hover_index, eye_index) if i >= 0)
        self._hover_index = index if index is not None else -1
        self._eye_hover_index = eye_index
        if changed:
            self._redraw_rows(changed)
        want_cursor = "hand2" if index is not None else ""
        if want_cursor != getattr(self, "_last_cursor", ""):
            self._last_cursor = want_cursor
            try:
                self._canvas.configure(cursor=want_cursor)
            except tk.TclError:
                pass
        self._update_tooltip(event, index, row_width)

    def _update_tooltip(self, event, index: int | None, row_width: int) -> None:
        """悬停补全：名称被截断时显示全名，悬停图标时说明用途。"""
        if index is None:
            self._tooltip.hide()
            return
        sp = self._filtered[index]
        x_root = int(getattr(event, "x_root", 0))
        y_root = int(getattr(event, "y_root", 0))
        if self._dot_hit(event):
            text = i18n.tr("点击设置曲线颜色", "Click to set the curve color")
        elif self._eye_hit(event, row_width):
            text = i18n.tr("点击切换显示 / 隐藏", "Click to show / hide")
        elif self._is_truncated(sp.name, self._text_max_width(row_width)):
            text = sp.name
        else:
            self._tooltip.hide()
            return
        self._tooltip.show_after(text, x_root, y_root)

    def _on_leave(self, _event=None) -> None:
        self._tooltip.hide()
        previous = self._hover_index
        previous_eye = self._eye_hover_index
        self._hover_index = -1
        self._eye_hover_index = -1
        changed = {i for i in (previous, previous_eye) if i is not None and i >= 0}
        if changed:
            self._redraw_rows(changed)

    def _on_wheel(self, event) -> None:
        self._tooltip.hide()
        try:
            delta = int(getattr(event, "delta", 0))
        except (TypeError, ValueError):
            return
        if delta == 0:
            return
        steps = -1 if delta > 0 else 1
        try:
            self._canvas.yview_scroll(steps * 3, "units")
        except tk.TclError:
            pass

    def _on_configure(self, event=None) -> None:
        try:
            if event is not None:
                size = (int(event.width), int(event.height))
            else:
                size = (int(self._canvas.winfo_width()), int(self._canvas.winfo_height()))
        except (AttributeError, TypeError, ValueError, tk.TclError):
            self._redraw()
            return
        last = getattr(self, "_last_canvas_size", None)
        if size == last:
            return
        width_changed = last is None or size[0] != last[0]
        self._last_canvas_size = size
        if not width_changed:
            # 仅高度变化时行宽度未变，只需更新滚动条显隐，无需整表 delete("all") 重画
            self._sync_scrollbar()
            return
        job = getattr(self, "_cfg_redraw_job", None)
        if job is not None:
            try:
                self.after_cancel(job)
            except tk.TclError:
                pass
        try:
            self._cfg_redraw_job = self.after(30, self._flush_cfg_redraw)
        except tk.TclError:
            self._redraw()

    def _flush_cfg_redraw(self) -> None:
        self._cfg_redraw_job = None
        self._redraw()

    # ---------------------------------------------------------------- 框选
    def _update_marquee(self) -> None:
        """按当前指针位置更新选框与「框内行」预览高亮。"""
        press = self._press
        drag = self._drag_widget
        if press is None or drag is None:
            return
        try:
            cur_y = float(self._canvas.canvasy(drag[1]))
        except tk.TclError:
            return
        row_width = float(self._row_width())
        height = float(self._row_h * max(len(self._filtered), 1))
        x1, x2 = sorted((float(press["x"]), float(drag[0])))
        y1, y2 = sorted((press["y"], cur_y))
        x1 = max(0.0, min(x1, row_width))
        x2 = max(0.0, min(x2, row_width))
        y1 = max(0.0, min(y1, height))
        y2 = max(0.0, min(y2, height))
        self._marquee_bounds = (x1, y1, x2, y2)
        hits = {self._filtered[i].id for i in self._rows_between(y1, y2)}
        if hits != self._marquee_hits:
            previous = self._marquee_hits
            self._marquee_hits = hits
            changed = {
                index
                for index, sp in enumerate(self._filtered)
                if (sp.id in previous) != (sp.id in hits)
            }
            if changed:
                self._redraw_rows(changed)
            if self._marquee_id is not None:
                try:
                    self._canvas.delete(self._marquee_id)
                except tk.TclError:
                    pass
                self._marquee_id = None
            self._draw_marquee()
            return
        if self._marquee_id is None:
            self._draw_marquee()
            return
        try:
            self._canvas.coords(self._marquee_id, x1, y1, x2, y2)
        except tk.TclError:
            self._marquee_id = None

    def _rows_between(self, y1: float, y2: float) -> list[int]:
        """返回与纵向区间相交的可见行下标（只算过滤后的行）。"""
        if y2 <= y1 or not self._filtered:
            return []
        rows = []
        first = max(0, int(y1 // self._row_h))
        last = min(len(self._filtered) - 1, int(y2 // self._row_h))
        for index in range(first, last + 1):
            top = index * self._row_h
            if top < y2 and top + self._row_h > y1:
                rows.append(index)
        return rows

    def _draw_marquee(self) -> None:
        """画选框：Canvas 没有真 alpha，用 stipple 近似半透明填充。"""
        bounds = self._marquee_bounds
        if bounds is None:
            return
        p = self.palette
        x1, y1, x2, y2 = bounds
        try:
            self._marquee_id = self._canvas.create_rectangle(
                x1,
                y1,
                x2,
                y2,
                outline=p.accent,
                width=1,
                fill=p.accent,
                stipple="gray12",
                tags=("marquee",),
            )
        except tk.TclError:
            self._marquee_id = None

    def _finish_marquee(self, press: dict) -> None:
        """松开左键：把框内可见行设为选中（Ctrl 追加，普通替换）。"""
        self._update_marquee()
        hits = set(self._marquee_hits)
        ctrl = bool(press["state"] & 0x0004)
        self._cancel_marquee()
        if not hits:
            self._redraw()
            return
        selected = (set(press["base"]) | hits) if ctrl else set(hits)
        ordered = [sp.id for sp in self._filtered if sp.id in selected]
        current = press["current"] if press["current"] in selected else ordered[0]
        self._anchor_id = ordered[0]
        self._redraw()
        self.on_selection(ordered, current)

    def _cancel_marquee(self) -> None:
        """清理框选状态与临时图元（不改变选中集合）。"""
        self._stop_autoscroll()
        self._dragging = False
        self._marquee_hits = set()
        self._marquee_bounds = None
        self._drag_widget = None
        if self._marquee_id is not None:
            try:
                self._canvas.delete(self._marquee_id)
            except tk.TclError:
                pass
            self._marquee_id = None
        try:
            self._canvas.configure(cursor="")
        except tk.TclError:
            pass

    def _maybe_autoscroll(self, y: int) -> None:
        """拖到画布上下边缘时自动滚动（边滚边更新选框）。"""
        try:
            height = int(self._canvas.winfo_height())
        except tk.TclError:
            height = 0
        margin = self.theme.S(14)
        if height <= 2 * margin:
            self._stop_autoscroll()
            return
        if y < margin:
            direction = -1
        elif y > height - margin:
            direction = 1
        else:
            direction = 0
        if direction == 0:
            self._stop_autoscroll()
            return
        self._autoscroll_dir = direction
        if self._autoscroll_job is None:
            self._autoscroll_job = self.after(40, self._autoscroll_tick)

    def _autoscroll_tick(self) -> None:
        self._autoscroll_job = None
        if not self._dragging or self._autoscroll_dir == 0:
            return
        step = max(2, self._row_h // 3)
        try:
            self._canvas.yview_scroll(self._autoscroll_dir * step, "units")
        except tk.TclError:
            return
        self._update_marquee()
        try:
            self._autoscroll_job = self.after(40, self._autoscroll_tick)
        except tk.TclError:
            self._autoscroll_job = None

    def _stop_autoscroll(self) -> None:
        self._autoscroll_dir = 0
        if self._autoscroll_job is not None:
            try:
                self.after_cancel(self._autoscroll_job)
            except tk.TclError:
                pass
            self._autoscroll_job = None

    def destroy(self) -> None:
        self._stop_autoscroll()
        self._tooltip.hide()
        super().destroy()


class ProcessingPanel(tk.Frame):
    """左栏下半部分：数据处理 / 平移缩放 / 测量 三组工具 + 撤销 / 重做。

    每组用 SectionHeader 分层、2 列等宽 ToolButton；整块内容放进 ScrollFrame，
    窗口变矮时滚动而不是把最底下的撤销 / 重做裁掉。
    """

    GROUPS = (
        (
            "数据处理",
            "wave",
            (
                (
                    "归一化",
                    "normalize",
                    "normalize",
                    "按每条光谱自身的最大值归一化到 0–1（作用于选中的光谱）",
                ),
                (
                    "扣基线",
                    "baseline",
                    "baseline",
                    "点曲线取基准波长，扣掉该波长处的基线（作用于选中的光谱）",
                ),
                ("800 nm 矫正", "jump", "jump", "修正 800 nm 附近的突跃（作用于选中的光谱）"),
                ("首峰归一化", "first_peak", "peak", "按第一激子峰归一化（作用于选中的光谱）"),
                ("平滑…", "smooth", "wave", "选择方法和窗口，平滑选中的光谱"),
                ("微分…", "differentiate", "wave", "计算选中光谱对波长的一阶和二阶导数"),
            ),
        ),
        (
            "平移缩放",
            "move-vertical",
            (
                (
                    "拖动平移",
                    "drag_shift",
                    "move-vertical",
                    "在图上按住曲线上下拖动来平移数值（作用于选中的光谱，Esc 退出）",
                ),
                (
                    "拖动缩放",
                    "drag_scale",
                    "resize",
                    "在图上按住曲线拖动来缩放数值（作用于选中的光谱，Esc 退出）",
                ),
                ("输入平移…", "offset", "input", "输入平移量，直接修改数值（作用于选中的光谱）"),
                ("输入缩放…", "scale", "input", "输入缩放系数，直接修改数值（作用于选中的光谱）"),
            ),
        ),
        (
            "测量",
            "ruler",
            (
                (
                    "积分面积",
                    "area",
                    "area",
                    "在图上框选波长区间，计算积分面积（作用于选中的光谱）",
                ),
                (
                    "半高全宽",
                    "fwhm",
                    "width",
                    "在图上框选波长区间，计算半高全宽 FWHM（作用于选中的光谱）",
                ),
                ("清除标注", "clear_marks", "clear", "清除图上的积分高亮与 FWHM 标注"),
            ),
        ),
    )

    def __init__(self, parent, theme: ThemeContext, callbacks: dict):
        p = theme.palette
        super().__init__(parent, bg=p.surface, bd=0, highlightthickness=0)
        self.theme = theme
        self.palette = p
        self._cb = callbacks or {}
        self._bindings = ThemeBindings()
        self._buttons: list[ToolButton] = []
        self._button_by_key: dict[str, ToolButton] = {}
        self._headers: list[SectionHeader] = []

        self._scroll = ScrollFrame(self, theme, background=p.surface)
        self._scroll.pack(fill="both", expand=True)
        self._bindings.add(self._scroll.body, bg="surface")
        self._build_body()
        self._scroll.bind_wheel_recursive()
        self.after_idle(self._fit_scroll_height)

    # ---------------------------------------------------------------- 构建
    FIRST_PEAK_METHOD_OPTIONS = (
        (
            FIRST_PEAK_METHOD_D2_MULTISCALE,
            "能量域多尺度二阶导（推荐）",
            "Multi-scale 2nd Deriv (Recommended)",
        ),
        (
            FIRST_PEAK_METHOD_D2_RED_EDGE_FIT,
            "二阶导 + 红边高斯精修（弱肩峰）",
            "2nd Deriv + Red-Edge Gaussian Fit",
        ),
        (
            FIRST_PEAK_METHOD_LEGACY,
            "经典综合（原谱极大 + 二阶差分）",
            "Classic (Peak + 2nd Diff)",
        ),
    )

    @classmethod
    def first_peak_method_label(cls, method: str) -> str:
        for key, zh, en in cls.FIRST_PEAK_METHOD_OPTIONS:
            if key == method:
                return i18n.tr(zh, en)
        return i18n.tr(cls.FIRST_PEAK_METHOD_OPTIONS[0][1], cls.FIRST_PEAK_METHOD_OPTIONS[0][2])

    def _build_body(self) -> None:
        theme, p = self.theme, self.palette
        body = self._scroll.body
        for group_index, (title, header_icon, tools) in enumerate(self.GROUPS):
            header = SectionHeader(
                body,
                theme,
                title,
                icon=header_icon,
                hairline=True,
                pad_top=GAP_MD if group_index else 0,
            )
            header.pack(fill="x", pady=(0, theme.S(GAP_XS)))
            self._headers.append(header)
            grid = tk.Frame(body, bg=p.surface)
            grid.pack(fill="x")
            self._bindings.add(grid, bg="surface")
            grid.grid_columnconfigure(0, weight=1, uniform="proc")
            grid.grid_columnconfigure(1, weight=1, uniform="proc")
            rows = (len(tools) + 1) // 2
            for index, (label, key, tool_icon, tooltip) in enumerate(tools):
                row, column = divmod(index, 2)
                pad_args = {
                    "row": row,
                    "column": column,
                    "sticky": "ew",
                    "padx": (0, theme.S(GAP_SM)) if column == 0 else (0, 0),
                    "pady": (0, theme.S(GAP_SM)) if row < rows - 1 else (0, 0),
                }
                if key == "first_peak":
                    split = tk.Frame(grid, bg=p.surface, bd=0, highlightthickness=0)
                    split.grid(**pad_args)
                    self._bindings.add(split, bg="surface")
                    button = ToolButton(
                        split,
                        label,
                        self._wrap(key),
                        theme,
                        variant="tool",
                        compact=True,
                        icon=tool_icon,
                        align="left",
                        tooltip=tooltip,
                    )
                    button.pack(side="left", fill="both", expand=True)
                    drop = IconButton(
                        split,
                        theme,
                        "chevron-down",
                        self._open_first_peak_menu,
                        variant="tool",
                        size="xs",
                        tooltip=i18n.tr(
                            "选择第一激子峰寻峰方式（自动记住）",
                            "Choose first-peak detection method (remembered)",
                        ),
                    )
                    drop.pack(side="right", fill="y", padx=(theme.S(1), 0))
                    self._first_peak_split = split
                    self._first_peak_drop = drop
                    self._buttons.extend((button, drop))
                    self._button_by_key[key] = button
                    self.set_first_peak_method_label(self._current_first_peak_method())
                    continue
                button = ToolButton(
                    grid,
                    label,
                    self._wrap(key),
                    theme,
                    variant="tool",
                    compact=True,
                    icon=tool_icon,
                    align="left",
                    tooltip=tooltip,
                )
                button.grid(**pad_args)
                self._buttons.append(button)
                self._button_by_key[key] = button
        self._divider = Divider(body, theme)
        self._divider.pack(fill="x", pady=(theme.S(GAP_SM), theme.S(GAP_SM)))
        edit_row = tk.Frame(body, bg=p.surface)
        edit_row.pack(fill="x")
        self._bindings.add(edit_row, bg="surface")
        edit_row.grid_columnconfigure(0, weight=1, uniform="edit")
        edit_row.grid_columnconfigure(1, weight=1, uniform="edit")
        self.undo_button = ToolButton(
            edit_row,
            "撤销",
            self._wrap("undo"),
            theme,
            variant="secondary",
            compact=True,
            icon="undo",
            tooltip="撤销上一步处理（Ctrl+Z）",
        )
        self.undo_button.grid(row=0, column=0, sticky="ew", padx=(0, theme.S(GAP_SM)))
        self.redo_button = ToolButton(
            edit_row,
            "重做",
            self._wrap("redo"),
            theme,
            variant="secondary",
            compact=True,
            icon="redo",
            tooltip="重做被撤销的处理（Ctrl+Y）",
        )
        self.redo_button.grid(row=0, column=1, sticky="ew")
        self._buttons.extend((self.undo_button, self.redo_button))

    def _current_first_peak_method(self) -> str:
        getter = self._cb.get("get_first_peak_method")
        if getter is not None:
            try:
                return str(getter() or FIRST_PEAK_METHOD_D2_MULTISCALE)
            except Exception:
                pass
        return FIRST_PEAK_METHOD_D2_MULTISCALE

    def _select_first_peak_method(self, method: str) -> None:
        setter = self._cb.get("set_first_peak_method")
        if setter is not None:
            setter(method)
        self.set_first_peak_method_label(method)

    def _open_first_peak_menu(self) -> None:
        anchor = getattr(self, "_first_peak_split", None) or getattr(self, "_first_peak_drop", None)
        if anchor is None:
            return
        try:
            x_root = int(anchor.winfo_rootx())
            y_root = int(anchor.winfo_rooty() + anchor.winfo_height() + 2)
        except tk.TclError:
            x_root = y_root = 0
        entries = [
            radio(
                i18n.tr(zh, en),
                lambda m=key: self._select_first_peak_method(m),
                checked=lambda m=key: self._current_first_peak_method() == m,
            )
            for key, zh, en in self.FIRST_PEAK_METHOD_OPTIONS
        ]
        show_context_menu(self.winfo_toplevel(), self.theme, entries, x_root, y_root)

    def set_first_peak_method_label(self, method: str) -> None:
        button = self._button_by_key.get("first_peak")
        if button is not None:
            label = self.first_peak_method_label(method)
            button.set_tooltip(
                i18n.tr(
                    "按第一激子峰归一化（当前：%s）",
                    "Normalize at first exciton peak (current: %s)",
                )
                % label
            )

    def _wrap(self, key: str) -> Callable[[], None]:
        def handler() -> None:
            callback = self._cb.get(key)
            if callback is not None:
                callback()

        return handler

    # ---------------------------------------------------------------- 尺寸
    def _fit_scroll_height(self) -> None:
        """按内容高度给滚动容器一个合理请求高度：内容少时不浪费空间，多了能滚。"""
        if not self.winfo_exists():
            return
        try:
            self._scroll.update_idletasks()
            content = int(self._scroll.body.winfo_reqheight())
        except tk.TclError:
            return
        height = max(self.theme.S(140), min(content, self.theme.S(PROCESSING_MAX_HEIGHT)))
        try:
            self._scroll.canvas.configure(height=height)
        except tk.TclError:
            return
        need = content > height + 1
        bar = self._scroll.bar
        try:
            if need and not bar.winfo_manager():
                bar.pack(side="right", fill="y")
            elif not need and bar.winfo_manager():
                bar.pack_forget()
        except tk.TclError:
            pass

    # ---------------------------------------------------------------- 状态
    def set_tool_active(self, tool_key: str | None) -> None:
        """拖动平移 / 拖动缩放进入时把对应按钮点亮。"""
        for key in ("drag_shift", "drag_scale"):
            button = self._button_by_key.get(key)
            if button is not None:
                button.set_active(key == tool_key)

    def set_measure_active(self, mode: str | None) -> None:
        """积分面积 / 半高全宽进入测量模式时点亮对应按钮。"""
        for key in ("area", "fwhm"):
            button = self._button_by_key.get(key)
            if button is not None:
                button.set_active(key == mode)

    def set_undo_enabled(self, enabled: bool) -> None:
        self.undo_button.set_enabled(enabled)

    def set_redo_enabled(self, enabled: bool) -> None:
        self.redo_button.set_enabled(enabled)

    # ---------------------------------------------------------------- 主题
    def on_theme(self, theme: ThemeContext) -> None:
        self.theme = theme
        self.palette = theme.palette
        try:
            self.configure(bg=theme.palette.surface)
        except tk.TclError:
            pass
        self._bindings.apply(theme.palette)
        self._scroll.on_theme(theme)
        for header in self._headers:
            header.on_theme(theme)
        self._divider.on_theme(theme)
        for button in self._buttons:
            button.refresh_theme(theme)
        self.after_idle(self._fit_scroll_height)


class _ResultTable(tk.Canvas):
    """测量明细：每行「名称（省略号）… 数值（mono 右对齐）」，超过 6 条折叠提示。"""

    def __init__(self, parent, theme: ThemeContext):
        p = theme.palette
        self.theme = theme
        self.palette = p
        self._rows: list[tuple[str, str]] = []
        self._total = 0
        self._expanded = False
        self._row_h = theme.S(RESULT_ROW_HEIGHT)
        self._bg = parent_bg(parent, p.surface)
        super().__init__(parent, bg=self._bg, bd=0, highlightthickness=0, height=0, takefocus=0)
        self.bind("<Configure>", lambda _e: self._redraw(), add="+")
        self.bind("<Button-1>", self._on_click, add="+")
        self.configure(cursor="")

    # ---------------------------------------------------------------- 接口
    def set_rows(self, rows, total: int | None = None) -> None:
        self._rows = list(rows or [])
        self._total = len(self._rows) if total is None else int(total)
        self._update_height()
        self._redraw()

    def clear(self) -> None:
        self.set_rows([], 0)

    def _shown(self) -> int:
        return len(self._rows) if self._expanded else min(len(self._rows), RESULT_MAX_ROWS)

    def _has_more(self) -> bool:
        return len(self._rows) > RESULT_MAX_ROWS

    def _update_height(self) -> None:
        lines = self._shown() + (1 if self._has_more() else 0)
        try:
            self.configure(height=lines * self._row_h)
        except tk.TclError:
            pass

    def _on_click(self, event) -> None:
        """点最后一行"展开全部 / 收起"切换显示条数。"""
        if not self._has_more():
            return
        try:
            if event.y >= self._shown() * self._row_h:
                self._expanded = not self._expanded
                self._update_height()
                self._redraw()
        except tk.TclError:
            pass

    # ---------------------------------------------------------------- 绘制
    def _redraw(self) -> None:
        try:
            self.delete("all")
        except tk.TclError:
            return
        if not self._rows:
            return
        theme, p = self.theme, self.palette
        width = self.winfo_width()
        if width <= 1:
            width = self.winfo_reqwidth()
        name_font = theme.font_obj(FONT_BODY)
        value_font = theme.font_obj(FONT_BODY, mono=True)
        value_style = theme.font(FONT_BODY, mono=True)
        for index, (name, value) in enumerate(self._rows[: self._shown()]):
            cy = index * self._row_h + self._row_h / 2.0
            value_width = int(value_font.measure(value))
            max_name = max(width - value_width - theme.S(16), theme.S(24))
            self.create_text(
                theme.S(2),
                cy,
                text=ellipsize(name_font, name, max_name),
                anchor="w",
                fill=p.text,
                font=theme.font(FONT_BODY),
            )
            self.create_text(
                width - theme.S(2),
                cy,
                text=value,
                anchor="e",
                fill=p.text_muted,
                font=value_style,
            )
        if self._has_more():
            cy = self._shown() * self._row_h + self._row_h / 2.0
            if self._expanded:
                text = i18n.tr("收起", "Show less")
            else:
                text = i18n.tr("展开全部 %d 条", "Show all %d") % self._total
            self.create_text(
                theme.S(2),
                cy,
                text=text,
                anchor="w",
                fill=p.accent,
                font=theme.font(FONT_MICRO, True),
            )

    def on_theme(self, theme: ThemeContext) -> None:
        self.theme = theme
        self.palette = theme.palette
        self._row_h = theme.S(RESULT_ROW_HEIGHT)
        self._bg = parent_bg(self, theme.palette.surface)
        try:
            self.configure(bg=self._bg)
        except tk.TclError:
            pass
        self._update_height()
        self._redraw()


class MeasurePanel(tk.Frame):
    """右栏「测量」页：积分面积 / 半高全宽指标卡 + 每条光谱的紧凑明细。

    新接口 set_measurements(area=..., fwhm=...) 直接吃 controller.last_areas /
    last_fwhm 的结构化结果；旧的 set_results(area_text, fwhm_text) 仍可用，
    文本会落进"退化视图"（两个凹陷文本块），保证旧调用方不炸。
    """

    def __init__(self, parent, theme: ThemeContext, callbacks: dict | None = None):
        p = theme.palette
        super().__init__(parent, bg=p.surface, bd=0, highlightthickness=0)
        self.theme = theme
        self.palette = p
        self._cb = callbacks or {}
        self._area_data: dict | None = None
        self._fwhm_data: dict | None = None
        self._area_stale = False
        self._fwhm_stale = False
        self._legacy_texts: tuple[str, str] = ("", "")
        self._bindings = ThemeBindings()

        self._empty = EmptyState(
            self,
            theme,
            icon="area",
            title=i18n.tr("还没有测量结果", "No measurements yet"),
            hint=i18n.tr(
                "在左栏点「积分面积」或「半高全宽」，然后在图上框选区间",
                "Click Area or FWHM in the left panel, then drag a range on the plot",
            ),
        )
        self._structured = tk.Frame(self, bg=p.surface)
        self._legacy = tk.Frame(self, bg=p.surface)
        self._bindings.add(self._structured, bg="surface")
        self._bindings.add(self._legacy, bg="surface")
        self._build_structured()
        self._build_legacy()
        self._show_empty()

    # ---------------------------------------------------------------- 构建
    def _build_structured(self) -> None:
        theme, p = self.theme, self.palette
        tiles = tk.Frame(self._structured, bg=p.surface)
        tiles.pack(fill="x")
        self._bindings.add(tiles, bg="surface")
        tiles.grid_columnconfigure(0, weight=1, uniform="tile")
        tiles.grid_columnconfigure(1, weight=1, uniform="tile")
        self._stale_notice = tk.Label(
            tiles, bg=p.surface, fg=p.warning, font=theme.font(FONT_AUX), anchor="w"
        )
        self._bindings.add(self._stale_notice, bg="surface", fg="warning")
        self._stale_notice.grid(
            row=0, column=0, columnspan=2, sticky="ew", pady=(0, theme.S(GAP_XS))
        )
        self._stale_notice.grid_remove()
        self._area_tile = StatTile(
            tiles,
            theme,
            i18n.t("积分面积"),
            "—",
            "",
            footnote=i18n.t("尚未测量"),
            height=64,
        )
        self._area_tile.grid(row=1, column=0, sticky="ew", padx=(0, theme.S(GAP_SM)))
        self._fwhm_tile = StatTile(
            tiles,
            theme,
            i18n.t("半高全宽"),
            "—",
            "",
            footnote=i18n.t("尚未测量"),
            height=64,
        )
        self._fwhm_tile.grid(row=1, column=1, sticky="ew")
        self._remeasure_buttons = []
        for column, kind in enumerate(("area", "fwhm")):
            button = ToolButton(
                tiles,
                i18n.tr("按原区间重测", "Remeasure"),
                self._cb.get(kind),
                theme,
                icon="refresh",
                compact=True,
            )
            button.grid(
                row=2,
                column=column,
                sticky="ew",
                padx=(0, theme.S(GAP_SM)) if column == 0 else 0,
                pady=(theme.S(GAP_XS), 0),
            )
            button.grid_remove()
            self._remeasure_buttons.append(button)

        self._area_header = SectionHeader(
            self._structured, theme, i18n.t("积分面积"), icon="area", pad_top=GAP_MD
        )
        self._area_header.pack(fill="x")
        self._area_table = _ResultTable(self._structured, theme)
        self._area_table.pack(fill="x")
        self._fwhm_header = SectionHeader(
            self._structured, theme, i18n.t("半高全宽"), icon="width", pad_top=GAP_MD
        )
        self._fwhm_header.pack(fill="x")
        self._fwhm_table = _ResultTable(self._structured, theme)
        self._fwhm_table.pack(fill="x")

    def _build_legacy(self) -> None:
        """旧接口的退化视图：两个凹陷文本块（与 v2 的信息密度一致）。"""
        theme, p = self.theme, self.palette
        self._legacy_blocks: list[tuple[tk.Frame, tk.Label, tk.Label, int]] = []
        for caption, wrap in ((i18n.t("积分面积"), 240), (i18n.t("半高全宽"), 240)):
            block = tk.Frame(
                self._legacy,
                bg=p.surface_sunken,
                bd=0,
                highlightthickness=theme.hairline,
                highlightbackground=p.border,
            )
            block.pack(fill="x", pady=(0, theme.S(GAP_SM)))
            cap = tk.Label(
                block,
                text=caption,
                bg=p.surface_sunken,
                fg=p.text_muted,
                font=theme.font(FONT_MICRO, True),
                anchor="w",
            )
            cap.pack(fill="x", padx=theme.S(GAP_MD), pady=(theme.S(GAP_SM), 0))
            label = tk.Label(
                block,
                text="",
                bg=p.surface_sunken,
                fg=p.text,
                font=theme.font(FONT_BODY),
                anchor="w",
                justify="left",
                wraplength=theme.S(wrap),
            )
            label.pack(fill="x", padx=theme.S(GAP_MD), pady=(theme.S(GAP_XS), theme.S(GAP_SM)))
            self._bindings.add(block, bg="surface_sunken", highlightbackground="border")
            self._bindings.add(cap, bg="surface_sunken", fg="text_muted")
            self._bindings.add(label, bg="surface_sunken", fg="text")
            self._legacy_blocks.append((block, cap, label, wrap))

    # ---------------------------------------------------------------- 视图切换
    def _hide_views(self) -> None:
        for frame in (self._structured, self._legacy, self._empty):
            try:
                if frame.winfo_manager():
                    frame.pack_forget()
            except tk.TclError:
                pass

    def _show_empty(self) -> None:
        self._hide_views()
        try:
            self._empty.pack(fill="both", expand=True)
        except tk.TclError:
            pass

    def _show_legacy(self) -> None:
        self._hide_views()
        try:
            self._legacy.pack(fill="both", expand=True)
        except tk.TclError:
            pass

    def _show_structured(self) -> None:
        self._hide_views()
        try:
            self._structured.pack(fill="both", expand=True)
        except tk.TclError:
            return
        has_area = self._apply_area(self._area_data)
        has_fwhm = self._apply_fwhm(self._fwhm_data)
        self._sync_remeasure()
        self._sync_sections(has_area, has_fwhm)

    def _sync_remeasure(self) -> None:
        if self._area_stale or self._fwhm_stale:
            self._stale_notice.configure(
                text=i18n.tr("曲线已变更 · 结果待重测", "Curves changed · Results out of date")
            )
            self._stale_notice.grid()
        else:
            self._stale_notice.grid_remove()
        for button, stale in zip_strict(
            self._remeasure_buttons, (self._area_stale, self._fwhm_stale)
        ):
            if stale:
                button.set_text(i18n.tr("按原区间重测", "Remeasure"))
                button.grid()
            else:
                button.grid_remove()

    def _sync_sections(self, has_area: bool, has_fwhm: bool) -> None:
        """按「指标卡 → 面积明细 → FWHM 明细」的固定顺序重新 pack 可见分节。"""
        for widget in (self._area_header, self._area_table, self._fwhm_header, self._fwhm_table):
            try:
                widget.pack_forget()
            except tk.TclError:
                pass
        try:
            if has_area:
                self._area_header.pack(fill="x")
                self._area_table.pack(fill="x")
            if has_fwhm:
                self._fwhm_header.pack(fill="x")
                self._fwhm_table.pack(fill="x")
        except tk.TclError:
            pass

    # ---------------------------------------------------------------- 数据
    @staticmethod
    def _is_empty_text(text) -> bool:
        value = str(text or "").strip()
        return not value or value in ("尚未测量", "No measurements yet")

    def set_results(self, area_text: str, fwhm_text: str) -> None:
        """兼容旧调用：把两段纯文本放进退化视图（新代码请用 set_measurements）。"""
        self._legacy_texts = (str(area_text or ""), str(fwhm_text or ""))
        if self._is_empty_text(area_text) and self._is_empty_text(fwhm_text):
            self._show_empty()
            return
        for (_block, _cap, label, _wrap), text in zip_strict(
            self._legacy_blocks, self._legacy_texts
        ):
            try:
                label.configure(text=text)
            except tk.TclError:
                pass
        self._show_legacy()

    def set_measurements(
        self,
        *,
        area: dict | None = None,
        fwhm: dict | None = None,
        area_stale: bool = False,
        fwhm_stale: bool = False,
    ) -> None:
        """结构化结果：area / fwhm 形状与 controller.last_areas / last_fwhm 一致。"""
        self._area_data = area if isinstance(area, dict) else None
        self._fwhm_data = fwhm if isinstance(fwhm, dict) else None
        self._area_stale = area_stale
        self._fwhm_stale = fwhm_stale
        if self._area_data is None and self._fwhm_data is None:
            self._show_empty()
            return
        self._show_structured()

    def _apply_area(self, data: dict | None) -> bool:
        rows = [row for row in (data or {}).get("rows") or [] if isinstance(row, dict)]
        if not rows:
            self._area_tile.set_data(
                caption=i18n.t("积分面积"),
                value="—",
                unit="",
                footnote=i18n.t("尚未测量"),
                tone="neutral",
            )
            self._area_table.clear()
            return False
        unit = str((data or {}).get("unit") or "nm")
        if len(rows) == 1:
            value = _format_num(rows[0].get("net"))
            unit_text = "a.u.·" + unit
        else:
            value = str(len(rows))
            unit_text = i18n.tr("条", "items")
        footnote = _format_interval((data or {}).get("x1"), (data or {}).get("x2"), unit)
        self._area_tile.set_data(
            caption=i18n.t("积分面积"),
            value=value,
            unit=unit_text,
            footnote=footnote,
            tone="warning" if self._area_stale else "neutral",
        )
        self._area_header.set_count(len(rows))
        self._area_table.set_rows(
            [(str(row.get("name") or ""), _format_num(row.get("net"))) for row in rows],
            total=len(rows),
        )
        return True

    def _apply_fwhm(self, data: dict | None) -> bool:
        rows = [row for row in (data or {}).get("rows") or [] if isinstance(row, dict)]
        if not rows:
            self._fwhm_tile.set_data(
                caption=i18n.t("半高全宽"),
                value="—",
                unit="",
                footnote=i18n.t("尚未测量"),
                tone="neutral",
            )
            self._fwhm_table.clear()
            return False
        if len(rows) == 1:
            value = _format_fwhm(rows[0].get("fwhm_nm"))
            unit_text = "nm"
        else:
            value = str(len(rows))
            unit_text = i18n.tr("条", "items")
        footnote = _format_interval((data or {}).get("x1_nm"), (data or {}).get("x2_nm"), "nm")
        self._fwhm_tile.set_data(
            caption=i18n.t("半高全宽"),
            value=value,
            unit=unit_text,
            footnote=footnote,
            tone="warning" if self._fwhm_stale else "neutral",
        )
        self._fwhm_header.set_count(len(rows))
        self._fwhm_table.set_rows(
            [
                (str(row.get("name") or ""), _format_fwhm(row.get("fwhm_nm")) + " nm")
                for row in rows
            ],
            total=len(rows),
        )
        return True

    # ---------------------------------------------------------------- 主题
    def on_theme(self, theme: ThemeContext) -> None:
        self.theme = theme
        self.palette = p = theme.palette
        try:
            self.configure(bg=p.surface)
        except tk.TclError:
            pass
        self._bindings.apply(p)
        self._empty.on_theme(theme)
        self._area_tile.on_theme(theme)
        self._fwhm_tile.on_theme(theme)
        for button in self._remeasure_buttons:
            button.refresh_theme(theme)
        for header in (self._area_header, self._fwhm_header):
            header.on_theme(theme)
        for table in (self._area_table, self._fwhm_table):
            table.on_theme(theme)
        for block, cap, label, wrap in self._legacy_blocks:
            try:
                block.configure(
                    bg=p.surface_sunken,
                    highlightthickness=theme.hairline,
                    highlightbackground=p.border,
                )
                cap.configure(
                    bg=p.surface_sunken, fg=p.text_muted, font=theme.font(FONT_MICRO, True)
                )
                label.configure(
                    bg=p.surface_sunken,
                    fg=p.text,
                    font=theme.font(FONT_BODY),
                    wraplength=theme.S(wrap),
                )
            except tk.TclError:
                pass


class LogPanel(tk.Frame):
    """右栏「日志」页：处理记录 + 导出 / 复现 / 复制。

    正文是只读 tk.Text（可以拖选复制），底色用 surface_sunken、等宽字体、
    行距放宽；右侧挂自绘细滚动条。顶部一行小号工具按钮 + 行数 / 已截断 chip。
    """

    def __init__(self, parent, theme: ThemeContext, callbacks: dict):
        p = theme.palette
        super().__init__(parent, bg=p.surface, bd=0, highlightthickness=0)
        self.theme = theme
        self.palette = p
        self._cb = callbacks or {}
        self._bindings = ThemeBindings()
        self._buttons: list[ToolButton] = []
        self._log_truncated = False
        self._scrollbar_visible = True

        self._header = SectionHeader(self, theme, i18n.t("处理日志"), icon="log", hairline=False)
        self._header.pack(fill="x")
        self._count_chip = Chip(self._header.right, theme, self._count_text(0), tone="outline")
        self._count_chip.pack(side="right")
        self._trunc_chip = Chip(
            self._header.right,
            theme,
            i18n.tr("已截断", "Truncated"),
            icon="warning",
            tone="warning",
        )
        # 日志很长时只显示末尾若干行；展开按钮让用户按需看完整日志
        self._expanded = False
        self._expand_button = ToolButton(
            self._header.right,
            i18n.tr("展开", "Expand"),
            self._wrap("toggle_expand"),
            theme,
            variant="ghost",
            compact=True,
            icon="chevron-down",
            tooltip=i18n.tr("展开 / 收起完整日志", "Expand / collapse the full log"),
        )
        self._buttons.append(self._expand_button)

        self._hint = tk.Label(
            self,
            text=i18n.t("每次处理都会记录对象、参数与结果，可导出为追溯凭据"),
            bg=p.surface,
            fg=p.text_subtle,
            font=theme.font(FONT_MICRO),
            anchor="w",
        )
        self._hint.pack(fill="x", pady=(theme.S(GAP_XS), 0))
        self._bindings.add(self._hint, bg="surface", fg="text_subtle")
        self._bindings.add(self._header, bg="surface")

        self._build_toolbar()
        self._build_body()
        self.after_idle(self._sync_scroll_bar)

    # ---------------------------------------------------------------- 构建
    def _build_toolbar(self) -> None:
        theme, p = self.theme, self.palette
        bar = tk.Frame(self, bg=p.surface)
        bar.pack(fill="x", pady=(theme.S(GAP_SM), theme.S(GAP_SM)))
        self._bindings.add(bar, bg="surface")
        specs = (
            (
                i18n.t("导出日志"),
                "export_log",
                "download",
                i18n.t("导出处理日志（TXT / JSON / CSV）"),
            ),
            (
                i18n.t("复现脚本"),
                "export_repro",
                "file",
                i18n.t("生成可直接运行的 Python 复现脚本"),
            ),
            (i18n.t("复制"), "copy_log", "copy", i18n.t("复制整段日志到剪贴板")),
        )
        for index, (label, key, icon_name, tooltip) in enumerate(specs):
            button = ToolButton(
                bar,
                label,
                self._wrap(key),
                theme,
                variant="ghost",
                compact=True,
                icon=icon_name,
                tooltip=tooltip,
            )
            button.pack(side="left", padx=(0 if index == 0 else theme.S(GAP_XS), 0))
            self._buttons.append(button)

    def _build_body(self) -> None:
        theme, p = self.theme, self.palette
        self._log_box = tk.Frame(
            self,
            bg=p.surface_sunken,
            bd=0,
            highlightthickness=theme.hairline,
            highlightbackground=p.border,
        )
        self._log_box.pack(fill="both", expand=True)
        self.log_text = tk.Text(
            self._log_box,
            width=1,
            height=8,
            # 日志行很长（说明 + 对象 + 参数 + 完整路径）。wrap="word" 不切碎数字，
            # 超长无空格串（Windows 路径）按字符断开，窄窗口下不再横向截断
            wrap="word",
            bg=p.surface_sunken,
            fg=p.log_text,
            relief="flat",
            bd=0,
            highlightthickness=0,
            font=theme.font(FONT_AUX, mono=True),
            padx=theme.S(8),
            pady=theme.S(8),
            spacing1=theme.S(1),
            spacing3=theme.S(2),
            selectbackground=p.selection,
            selectforeground=p.text,
            insertbackground=p.text,
        )
        self.log_text.pack(side="left", fill="both", expand=True)
        self._scrollbar = ScrollBar(
            self._log_box, theme, orient="vertical", background=p.surface_sunken
        )
        self._scrollbar.pack(side="right", fill="y")
        self._scrollbar.attach(self.log_text)
        self.log_text.configure(state="disabled")
        self._bindings.add(self._log_box, bg="surface_sunken", highlightbackground="border")
        self._bindings.add(
            self.log_text,
            bg="surface_sunken",
            fg="log_text",
            insertbackground="text",
            selectbackground="selection",
            selectforeground="text",
        )
        self.log_text.bind("<Configure>", lambda _e: self._sync_scroll_bar(), add="+")

    def _wrap(self, key: str) -> Callable[[], None]:
        def handler() -> None:
            callback = self._cb.get(key)
            if callback is not None:
                callback()

        return handler

    @staticmethod
    def _count_text(count: int) -> str:
        return i18n.tr("%d 行", "%d line(s)") % int(count)

    def _sync_scroll_bar(self) -> None:
        """日志装得下时隐藏滚动条。"""
        try:
            first, last = self.log_text.yview()
        except tk.TclError:
            return
        need = (last - first) < 0.999
        if need == self._scrollbar_visible:
            return
        self._scrollbar_visible = need
        try:
            if need:
                self._scrollbar.pack(side="right", fill="y")
            else:
                self._scrollbar.pack_forget()
        except tk.TclError:
            pass

    # ---------------------------------------------------------------- 数据
    def set_log_text(self, text: str, *, truncated: bool = False) -> None:
        """增量更新日志；用户正在翻看历史时不会被拉回底部。"""
        text = str(text or "")
        try:
            at_bottom = self.log_text.yview()[1] >= 0.999
        except tk.TclError:
            at_bottom = True
        try:
            self.log_text.configure(state="normal")
            old = self.log_text.get("1.0", "end-1c")
            replaced = False
            if old != text:
                old_lines = old.splitlines()
                new_lines = text.splitlines()
                kept = 0
                limit = min(len(old_lines), len(new_lines))
                for k in range(limit, 0, -1):
                    if old_lines[-k:] == new_lines[:k]:
                        kept = k
                        break
                if kept:
                    drop = len(old_lines) - kept
                    if drop > 0:
                        self.log_text.delete("1.0", "%d.0" % (drop + 1))
                    tail = "\n".join(new_lines[kept:])
                    if tail:
                        if self.log_text.index("end-1c") != "1.0":
                            self.log_text.insert("end", "\n")
                        self.log_text.insert("end", tail)
                elif text.startswith(old):
                    self.log_text.insert("end", text[len(old) :])
                else:
                    first = self.log_text.yview()[0]
                    self.log_text.delete("1.0", "end")
                    self.log_text.insert("1.0", text)
                    self.log_text.yview_moveto(first)
                    replaced = True
                    at_bottom = False
            self.log_text.configure(state="disabled")
            if at_bottom and not replaced:
                self.log_text.see("end")
        except tk.TclError:
            pass
        self._count_chip.set_text(self._count_text(len(text.splitlines())))
        self._set_truncated(truncated)
        self.after_idle(self._sync_scroll_bar)

    def _set_truncated(self, truncated: bool) -> None:
        truncated = bool(truncated)
        if truncated != self._log_truncated:
            self._log_truncated = truncated
        self._sync_trunc_chip()
        self._sync_expand_button()

    def set_expanded(self, expanded: bool) -> None:
        """同步"展开"按钮的文案/图标（日志是否已展开由 MainWindow 决定）。"""
        expanded = bool(expanded)
        self._expanded = expanded
        try:
            self._expand_button.set_text(
                i18n.tr("收起", "Collapse") if expanded else i18n.tr("展开", "Expand")
            )
            self._expand_button.set_icon("chevron-up" if expanded else "chevron-down")
        except tk.TclError:
            pass
        self._sync_expand_button()

    def _sync_trunc_chip(self) -> None:
        try:
            if self._log_truncated:
                self._trunc_chip.pack(side="right", padx=(self.theme.S(GAP_XS), 0))
            else:
                self._trunc_chip.pack_forget()
        except tk.TclError:
            pass

    def _sync_expand_button(self) -> None:
        """只有日志超出面板高度（截断）或已展开时，才显示展开/收起按钮。"""
        show = self._log_truncated or self._expanded
        try:
            if show:
                if not self._expand_button.winfo_manager():
                    self._expand_button.pack(
                        side="right", padx=(0, self.theme.S(GAP_XS)), before=self._count_chip
                    )
            elif self._expand_button.winfo_manager():
                self._expand_button.pack_forget()
        except tk.TclError:
            pass

    def copy_log(self, root: tk.Misc) -> None:
        try:
            root.clipboard_clear()
            root.clipboard_append(self.log_text.get("1.0", "end-1c"))
        except tk.TclError:
            pass

    # ---------------------------------------------------------------- 主题
    def on_theme(self, theme: ThemeContext) -> None:
        self.theme = theme
        self.palette = p = theme.palette
        try:
            self.configure(bg=p.surface)
        except tk.TclError:
            pass
        self._bindings.apply(p)
        self._header.on_theme(theme)
        self._count_chip.on_theme(theme)
        self._trunc_chip.on_theme(theme)
        try:
            self._hint.configure(font=theme.font(FONT_MICRO))
            self._log_box.configure(highlightthickness=theme.hairline)
            self.log_text.configure(
                font=theme.font(FONT_AUX, mono=True),
                padx=theme.S(8),
                pady=theme.S(8),
                spacing1=theme.S(1),
                spacing3=theme.S(2),
            )
        except tk.TclError:
            pass
        self._scrollbar.on_theme(theme)
        for button in self._buttons:
            button.refresh_theme(theme)
