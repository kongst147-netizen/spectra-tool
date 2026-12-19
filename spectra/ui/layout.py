"""窗口布局：应用栏 + 三栏主体 + 状态栏。

v3 的关键变化（对应 _dev/DESIGN.md）：
- 应用栏（46px，header_bg）里放 logo / 应用名 / 自绘菜单条 / 主题·语言·快捷键图标按钮。
  原生菜单栏在 Windows 上不吃 bg/fg，暗色下顶部永远是白条，v3 必须整条去掉。
- 三栏由 PanedWindow + S(8) 的缝隙组成"浮起的三块白板"：应用底色从缝隙里透出来，
  面板本身只有一个 surface 底 + 1px 描边，不再层层叠卡片。
- 画布头：标题 + 当前文件路径（按可用宽度省略号）+ nm/eV 分段 + 视图工具图标组 +
  视图锁定 Chip；工具模式条仍以 place 方式浮在画布上沿（显示/隐藏不改画布尺寸）。
- 检查器页签：测量 / 日志 / 历史 改成横向铺满的 SegmentedControl。
- 状态栏（30px）：状态圆点 + 消息 + 悬停读数 + 视图 Chip + Kbd(F1) + 语言切换。

左右栏面板在这里创建、画布信号也在这里接线；状态刷新与换主题在 main_window.py。
"""

from __future__ import annotations

import tkinter as tk

from . import i18n, icons
from .canvas import PlotCanvas, Tool
from .history_panel import HistoryPanel
from .menu import MenuBar
from .shortcuts import APP_TITLE
from .sidebar import LogPanel, MeasurePanel, ProcessingPanel, SpectrumList
from .theme import FONT_AUX, FONT_BODY, FONT_MICRO, ThemeBindings
from .widgets import (
    Chip,
    Divider,
    IconButton,
    Kbd,
    SectionHeader,
    SegmentedControl,
    ToolButton,
    Tooltip,
    ellipsize,
)

APPBAR_HEIGHT = 46
STATUSBAR_HEIGHT = 30
LEFT_WIDTH = 320
LEFT_MIN = 260
CENTER_MIN = 460
RIGHT_WIDTH = 340
RIGHT_MIN = 280


class FillSegmentedControl(SegmentedControl):
    """横向铺满的分段控件。

    SegmentedControl 按文字宽度排布（画布被拉宽时右侧会空一截），检查器的三个页签
    需要等分铺满整行，所以这里按实际宽度重新分一次段宽再交给父类绘制；换主题时
    _apply_metrics 会重算基础段宽，这里始终从基础值重新分配，不会越拉越宽。
    """

    def _apply_metrics(self) -> None:
        super()._apply_metrics()
        self._base_widths = list(self._widths)

    def _redraw(self) -> None:
        base = list(getattr(self, "_base_widths", self._widths))
        width = self.winfo_width()
        total = sum(base)
        if width > 1 and base and width > total + 2 * self._edge:
            extra = int(width - total - 2 * self._edge)
            share, rest = divmod(extra, len(base))
            self._widths = [int(w + share) for w in base]
            self._widths[-1] += rest
        else:
            self._widths = base
        super()._redraw()


class LayoutMixin:
    """构建主窗口布局并完成信号接线。"""

    # ================================================================ 骨架
    def _build_layout(self) -> None:
        p = self.palette
        self.configure(bg=p.bg)
        self._theme = ThemeBindings()  # 零散 tk 控件的颜色角色表（换主题原地重刷）
        self._theme_buttons: list = []
        self._dividers: list = []
        self._panes: list = []
        self._build_statusbar()
        self._build_appbar()
        self._build_body()

    def _apply_theme_to_layout(self) -> None:
        """把新主题刷到布局里的控件上（各面板/画布内部由它们自己的 on_theme 负责）。

        顺序有讲究：先刷容器底色，再刷自绘控件 —— ToolButton/IconButton/Chip 会在
        refresh_theme 里读父容器实际底色当自己的背景，父容器没先改就会留一块旧色。
        """
        self._theme.apply(self.palette)
        for divider in getattr(self, "_dividers", ()):
            divider.on_theme(self.theme)
        for pane in getattr(self, "_panes", ()):
            try:
                pane.configure(
                    bg=self.palette.surface,
                    highlightbackground=self.palette.border,
                    highlightthickness=self.theme.hairline,
                )
            except tk.TclError:
                pass
        self._draw_logo()
        self._paint_status_dot()
        for header in (getattr(self, "_left_header", None), getattr(self, "_tools_header", None)):
            if header is not None:
                header.on_theme(self.theme)
        self._spectrum_list.on_theme(self.theme)
        self._processing.on_theme(self.theme)
        self._measure.on_theme(self.theme)
        self._log_panel.on_theme(self.theme)
        self._history.on_theme(self.theme)
        self.canvas.update_theme(self.theme)
        if self._derivative_canvas is not None:
            self._derivative_canvas.update_theme(self.theme)
        self._xmode_seg.on_theme(self.theme)
        self._derivative_seg.on_theme(self.theme)
        self._right_tabs.on_theme(self.theme)
        self._count_chip.on_theme(self.theme)
        self._lock_chip.on_theme(self.theme)
        self._view_chip.on_theme(self.theme)
        self._f1_kbd.on_theme(self.theme)
        self._path_tooltip.on_theme(self.theme)
        self._refresh_theme_button()
        self._draw_mode_icon(self._mode_icon_name())
        self._update_path_text()
        for button in getattr(self, "_theme_buttons", ()):
            try:
                button.refresh_theme(self.theme)
            except tk.TclError:
                pass

    # ================================================================ 应用栏
    def _build_appbar(self) -> None:
        p = self.palette
        S = self.theme.S
        bar = tk.Frame(self, bg=p.header_bg, bd=0, highlightthickness=0)
        bar.pack(side="top", fill="x")
        self._appbar = bar
        self._theme.add(bar, bg="header_bg")

        row = tk.Frame(bar, bg=p.header_bg, height=S(APPBAR_HEIGHT))
        row.pack(fill="x")
        row.pack_propagate(False)
        self._theme.add(row, bg="header_bg")

        # ---------------- 左：logo + 应用名 + 竖发丝线 + 菜单 ----------------
        logo_size = S(22)
        self._logo = tk.Canvas(
            row,
            width=logo_size,
            height=logo_size,
            bg=p.header_bg,
            bd=0,
            highlightthickness=0,
        )
        self._logo.pack(side="left", padx=(S(14), S(8)))
        self._theme.add(self._logo, bg="header_bg")
        self._draw_logo()

        self._app_title = tk.Label(
            row,
            text=APP_TITLE,
            bg=p.header_bg,
            fg=p.text,
            font=self.theme.font(FONT_BODY, True),
        )
        self._app_title.pack(side="left")
        self._theme.add(self._app_title, bg="header_bg", fg="text")

        app_divider = Divider(row, self.theme, orient="vertical")
        app_divider.pack(side="left", fill="y", padx=S(10), pady=S(13))
        self._dividers.append(app_divider)

        menu_host = tk.Frame(row, bg=p.header_bg)
        menu_host.pack(side="left")
        self._theme.add(menu_host, bg="header_bg")
        # 菜单条目由 menus.py 的 spec builder 在每次展开时现算，这里只创建菜单条
        self._menubar = MenuBar(menu_host, self.theme, background=p.header_bg)
        self._menubar.pack(side="left")

        # ---------------- 右：主题 / 语言 / 快捷键（自右向左 pack） ----------------
        self._shortcuts_button = IconButton(
            row,
            self.theme,
            "keyboard",
            self._show_shortcuts,
            tooltip="快捷键总览（F1）",
        )
        self._shortcuts_button.pack(side="right", padx=(0, S(14)))
        self._lang_button = IconButton(
            row,
            self.theme,
            "globe",
            self._toggle_language,
            tooltip="切换界面语言（中文 / English）",
        )
        self._lang_button.pack(side="right", padx=(0, S(2)))
        # 检查器（右侧测量 / 日志面板）开关：与主题、语言并排，随时可开可关；
        # 开始测量时也会自动展开，这里给用户显式的"关掉/再打开"入口。
        self._inspector_button = IconButton(
            row,
            self.theme,
            "panel",
            self._toggle_right_panel,
            tooltip=i18n.tr("显示 / 隐藏检查器（测量 · 日志 · 历史）", "Show / hide inspector"),
        )
        self._inspector_button.pack(side="right", padx=(0, S(2)))
        self._theme_button = IconButton(
            row,
            self.theme,
            "moon",
            self._toggle_theme_button,
            tooltip=i18n.tr("切换明暗主题", "Toggle light / dark theme"),
        )
        self._theme_button.pack(side="right", padx=(0, S(2)))
        self._theme_buttons.extend(
            (self._theme_button, self._lang_button, self._shortcuts_button, self._inspector_button)
        )
        self._refresh_theme_button()

        app_hairline = Divider(bar, self.theme)
        app_hairline.pack(fill="x")
        self._dividers.append(app_hairline)

    def _draw_logo(self) -> None:
        """应用栏 logo：Canvas 里画矢量光谱图标（换主题要重画颜色）。"""
        canvas = getattr(self, "_logo", None)
        if canvas is None:
            return
        size = float(self.theme.S(22))
        try:
            canvas.delete("all")
            icons.draw_icon(canvas, "spectrum", size / 2.0, size / 2.0, size, self.palette.accent)
        except tk.TclError:
            pass

    def _refresh_theme_button(self) -> None:
        """主题按钮显示"下一步会切到哪套主题"的图标：浅色显示月亮，暗色显示太阳。"""
        button = getattr(self, "_theme_button", None)
        if button is None:
            return
        try:
            button.set_icon("sun" if self.palette.name == "dark" else "moon")
        except tk.TclError:
            pass

    # ================================================================ 主体三栏
    def _build_body(self) -> None:
        p = self.palette
        S = self.theme.S
        self._paned = tk.PanedWindow(
            self,
            orient="horizontal",
            bg=p.bg,
            bd=0,
            sashwidth=S(8),
            sashrelief="flat",
            opaqueresize=True,
            showhandle=False,
            handlesize=0,
        )
        # 三栏之间露出 S(8) 的应用底色缝隙，形成"浮起的三块白板"层次
        self._paned.pack(fill="both", expand=True, padx=S(12), pady=(S(10), S(8)))
        self._build_left_pane()
        self._build_center_pane()
        self._build_right_pane()
        # 拖动 sash 时实时记下左栏宽度；启动/切主题/重开右栏时按范围校验恢复
        self._paned.bind("<ButtonRelease-1>", self._on_sash_moved, add="+")
        self._paned.bind("<B1-Motion>", self._on_sash_moved, add="+")
        self._paned.bind("<Configure>", self._on_paned_configure, add="+")
        self._restore_sash_soon()

    def _make_pane(self) -> tk.Frame:
        """一栏的"白板"：surface 底 + 1px 描边，宽度由 PanedWindow 管。"""
        p = self.palette
        frame = tk.Frame(
            self._paned,
            bg=p.surface,
            bd=0,
            highlightthickness=self.theme.hairline,
            highlightbackground=p.border,
        )
        self._theme.add(frame, bg="surface", highlightbackground="border")
        self._panes.append(frame)
        return frame

    def _pane_body(self, pane: tk.Frame, padding: int) -> tk.Frame:
        """栏内统一留白：内容全部放进这个 inner Frame，避免各控件各写一套 padx。"""
        body = tk.Frame(pane, bg=self.palette.surface)
        body.pack(fill="both", expand=True, padx=self.theme.S(padding), pady=self.theme.S(padding))
        self._theme.add(body, bg="surface")
        return body

    # ---------------------------------------------------------------- 左栏
    def _build_left_pane(self) -> None:
        p = self.palette
        S = self.theme.S
        left = self._left_card = self._make_pane()
        body = self._pane_body(left, 14)

        header = SectionHeader(
            body,
            self.theme,
            i18n.t("光谱"),
            icon="wave",
            background=p.surface,
            hairline=False,
        )
        header.pack(fill="x", pady=(0, S(10)))
        self._left_header = header
        self._count_chip = Chip(header.row, self.theme, i18n.count_text(0), tone="accent")
        self._count_chip.pack(side="left", padx=(S(6), 0))
        self._open_button = ToolButton(
            header.right,
            i18n.t("打开数据"),
            self._open_files,
            self.theme,
            variant="primary",
            compact=True,
            icon="open",
        )
        self._open_button.pack(side="right")
        self._delete_button = IconButton(
            header.right,
            self.theme,
            "trash",
            self._delete_selected,
            size="xs",
            tooltip="删除选中的光谱（Delete）",
        )
        self._delete_button.pack(side="right", padx=(S(4), S(2)))
        self._theme_buttons.extend((self._open_button, self._delete_button))

        self._spectrum_list = SpectrumList(
            body,
            self.theme,
            on_selection=self._on_list_selection,
            on_visibility=self._on_list_visibility,
            on_rename=self._on_list_rename,
            on_context_menu=self._on_list_context_menu,
            on_color=self._pick_curve_color,
        )

        # 处理工具固定在底部：窗口变矮时先压缩光谱列表，不让底部按钮被裁掉
        tools = tk.Frame(body, bg=p.surface)
        tools.pack(side="bottom", fill="x")
        self._theme.add(tools, bg="surface")
        tools_divider = Divider(tools, self.theme)
        tools_divider.pack(fill="x", pady=(S(8), S(8)))
        self._dividers.append(tools_divider)
        self._tools_header = SectionHeader(
            tools,
            self.theme,
            i18n.t("处理工具"),
            icon="settings",
            background=p.surface,
            hairline=False,
        )
        self._tools_header.pack(fill="x", pady=(0, S(6)))
        self._processing = ProcessingPanel(
            tools,
            self.theme,
            callbacks={
                "normalize": self._normalize,
                "baseline": self._baseline,
                "jump": self._jump_fix,
                "first_peak": self._first_peak,
                "get_first_peak_method": lambda: self.controller.first_peak_method(),
                "set_first_peak_method": self._set_first_peak_method,
                "smooth": self._smooth,
                "differentiate": self._differentiate,
                "drag_shift": lambda: self._toggle_drag_tool("shift"),
                "drag_scale": lambda: self._toggle_drag_tool("scale"),
                "offset": self._offset,
                "scale": self._scale,
                "area": self._start_area_measure,
                "fwhm": self._start_fwhm_measure,
                "clear_marks": self._clear_marks,
                "undo": self._undo,
                "redo": self._redo,
            },
        )
        self._processing.pack(fill="x")
        self._spectrum_list.pack(fill="both", expand=True)
        self._paned.add(left, minsize=S(LEFT_MIN), width=S(LEFT_WIDTH), stretch="never")

    # ---------------------------------------------------------------- 中央
    def _build_center_pane(self) -> None:
        p = self.palette
        S = self.theme.S
        center = self._center_card = self._make_pane()
        body = self._pane_body(center, 12)

        head = tk.Frame(body, bg=p.surface)
        head.pack(fill="x")
        self._theme.add(head, bg="surface")

        title_box = tk.Frame(head, bg=p.surface)
        title_box.pack(side="left", fill="x", expand=True)
        self._theme.add(title_box, bg="surface")
        self._preview_title = tk.Label(
            title_box,
            text=i18n.t("光谱预览"),
            bg=p.surface,
            fg=p.text,
            font=self.theme.emphasis_font(),
            anchor="w",
        )
        self._preview_title.pack(anchor="w", fill="x")
        self._theme.add(self._preview_title, bg="surface", fg="text")
        self._path_label = tk.Label(
            title_box,
            text="",
            bg=p.surface,
            fg=p.text_subtle,
            font=self.theme.font(FONT_MICRO),
            anchor="w",
        )
        self._path_label.pack(anchor="w", fill="x", pady=(S(1), 0))
        self._theme.add(self._path_label, bg="surface", fg="text_subtle")
        self._path_full = ""
        self._path_tooltip = Tooltip(self._path_label, self.theme)
        self._path_label.bind("<Enter>", self._on_path_enter, add="+")
        self._path_label.bind("<Leave>", lambda _e: self._path_tooltip.hide(), add="+")
        self._path_label.bind("<Configure>", lambda _e: self._update_path_text(), add="+")

        # 右侧控件自右向左 pack：锁定 Chip → 图例 → 对数 → 网格 → 框选 → 适配 → nm/eV
        controls = tk.Frame(head, bg=p.surface)
        controls.pack(side="right", anchor="n")
        self._theme.add(controls, bg="surface")

        # 锁定 Chip 放在固定槽位里：显隐不改变其余图标按钮的排列顺序
        self._lock_slot = tk.Frame(controls, bg=p.surface)
        self._lock_slot.pack(side="right", padx=(S(6), 0))
        self._theme.add(self._lock_slot, bg="surface")
        self._lock_chip = Chip(
            self._lock_slot,
            self.theme,
            i18n.tr("视图已锁定", "View locked"),
            icon="lock",
            tone="warning",
            clickable=True,
            command=self._autoscale,
        )
        self._lock_chip.pack(side="right")

        self._legend_button = self._icon_tool(
            controls, "legend", self._toggle_legend, "图例：显示 / 隐藏"
        )
        self._data_dir_button = self._icon_tool(
            controls,
            "folder",
            self._toggle_data_dir,
            "标注数据目录（导出图片时一并带上）",
        )
        self._log_button = self._icon_tool(controls, "log", self._toggle_y_log, "对数纵轴（L）")
        self._grid_button = self._icon_tool(controls, "grid", self._toggle_grid, "网格线（G）")
        self._crop_button = self._icon_tool(
            controls, "crop", self._toggle_zoom_tool, "框选缩放：拖出要看的范围"
        )
        self._fit_button = self._icon_tool(controls, "fit", self._autoscale, "适配坐标范围（F）")

        self._xmode_seg = SegmentedControl(
            controls,
            self.theme,
            [("nm", "nm"), ("ev", "eV")],
            value=str(self.controller.state.x_mode.value),
            command=lambda value: self.controller.set_x_mode(value),
            compact=True,
        )
        self._xmode_seg.pack(side="right", padx=(0, S(8)))

        self._derivative_seg = SegmentedControl(
            body,
            self.theme,
            [("0", "原谱"), ("1", "原谱 + 一阶微分"), ("2", "原谱 + 二阶微分")],
            command=self._select_derivative_view,
        )
        self._derivative_seg.pack(anchor="w", pady=(S(8), 0))

        head_divider = Divider(body, self.theme)
        head_divider.pack(fill="x", pady=(S(8), S(8)))
        self._dividers.append(head_divider)

        # 工具模式条：进入拖拽/测量/取波长后浮在画布上沿（place，不占布局高度）
        self._mode_banner = tk.Frame(body, bg=p.accent_soft, bd=0, highlightthickness=0)
        self._theme.add(self._mode_banner, bg="accent_soft")
        icon_size = S(14)
        self._mode_icon = tk.Canvas(
            self._mode_banner,
            width=icon_size,
            height=icon_size,
            bg=p.accent_soft,
            bd=0,
            highlightthickness=0,
        )
        self._mode_icon.pack(side="left", padx=(S(10), S(6)), pady=S(5))
        self._theme.add(self._mode_icon, bg="accent_soft")
        self._mode_label = tk.Label(
            self._mode_banner,
            text="",
            bg=p.accent_soft,
            fg=p.text,
            font=self.theme.font(FONT_AUX, True),
            anchor="w",
        )
        self._mode_label.pack(side="left", fill="x", expand=True, pady=S(5))
        self._theme.add(self._mode_label, bg="accent_soft", fg="text")
        self._mode_exit = ToolButton(
            self._mode_banner,
            i18n.tr("结束 (Esc)", "Done (Esc)"),
            lambda: self._exit_tool(),
            self.theme,
            variant="ghost",
            compact=True,
        )
        self._mode_exit.pack(side="right", padx=(0, S(6)), pady=S(2))
        self._theme_buttons.append(self._mode_exit)

        self._plot_stack = tk.Frame(body, bg=p.surface)
        self._plot_stack.pack(fill="both", expand=True)
        self._theme.add(self._plot_stack, bg="surface")
        self._plot_stack.columnconfigure(0, weight=1)
        self._plot_stack.rowconfigure(0, weight=1, uniform="plots")
        self._derivative_canvas = None
        self.canvas = self._create_plot()
        self.canvas.grid(row=0, column=0, sticky="nsew")
        self._paned.add(center, minsize=S(CENTER_MIN), stretch="always")

    def _create_plot(self) -> PlotCanvas:
        plot = PlotCanvas(self._plot_stack, self.theme)
        plot.on_spectrum_clicked = self._on_canvas_clicked
        plot.on_vline_moved = self.controller.set_vline_nm
        plot.on_range_selected = self._on_range_selected
        plot.on_wavelength_picked = self._on_wavelength_picked
        plot.on_zoom_selected = lambda x0, x1, y0, y1: self._on_zoom_selected(
            x0, x1, y0, y1, plot=plot
        )
        plot.on_hover = lambda x, y: self._on_canvas_hover(x, y, order=plot.derivative_order)
        plot.on_drag_commit = lambda tool, value: self._on_plot_drag_commit(
            tool, value, order=plot.derivative_order
        )
        plot.on_double_click = lambda which: self._ask_axis_range(which, plot=plot)
        plot.on_context_menu = lambda event: self._show_canvas_menu(event, plot=plot)
        plot.on_status = self._set_status
        plot.on_view_changed = lambda: self._on_plot_view_changed(plot)
        plot.set_show_legend(self._show_legend)
        plot.set_show_data_dir(self._show_data_dir)
        return plot

    def _icon_tool(self, parent, icon: str, command, tooltip: str) -> IconButton:
        """画布头的视图工具图标按钮（统一尺寸/悬停/激活态，全部带 tooltip）。"""
        button = IconButton(parent, self.theme, icon, command, size="sm", tooltip=tooltip)
        button.pack(side="right", padx=(self.theme.S(2), 0))
        self._theme_buttons.append(button)
        return button

    # ---------------------------------------------------------------- 右栏
    def _build_right_pane(self) -> None:
        p = self.palette
        right = self._right_card = self._make_pane()
        body = self._pane_body(right, 14)

        head = tk.Frame(body, bg=p.surface)
        head.pack(fill="x")
        self._theme.add(head, bg="surface")
        self._right_title = tk.Label(
            head,
            text=i18n.t("检查器"),
            bg=p.surface,
            fg=p.text,
            font=self.theme.emphasis_font(),
            anchor="w",
        )
        self._right_title.pack(side="left")
        self._theme.add(self._right_title, bg="surface", fg="text")
        self._right_close = IconButton(
            head,
            self.theme,
            "chevron-right",
            self._toggle_right_panel,
            size="sm",
            tooltip="收起检查器（视图菜单可重新打开）",
        )
        self._right_close.pack(side="right")
        self._theme_buttons.append(self._right_close)

        self._right_tabs_host = body
        self._right_pages_host = tk.Frame(body, bg=p.surface)
        self._right_pages_host.pack(fill="both", expand=True)
        self._theme.add(self._right_pages_host, bg="surface")
        self._build_right_tabs()

        host = self._right_pages_host
        self._measure = MeasurePanel(
            host,
            self.theme,
            callbacks={
                "area": lambda: self.controller.remeasure("area"),
                "fwhm": lambda: self.controller.remeasure("fwhm"),
            },
        )
        self._log_panel = LogPanel(
            host,
            self.theme,
            callbacks={
                "export_log": self._export_log,
                "export_repro": self._export_repro,
                "copy_log": self._copy_log,
                "toggle_expand": self._toggle_log_expand,
            },
        )
        self._history = HistoryPanel(host, self.theme, callbacks={"jump": self._jump_history})
        self._right_pages = {
            "measure": self._measure,
            "log": self._log_panel,
            "history": self._history,
        }
        self._right_tab = "measure"
        self._show_right_tab("measure")
        if self._right_visible:
            self._add_right_pane()

    def _build_right_tabs(self) -> None:
        """构建检查器页签（测量 / 日志 / 历史），横向等分铺满。"""
        S = self.theme.S
        tabs = FillSegmentedControl(
            self._right_tabs_host,
            self.theme,
            [
                ("measure", i18n.t("测量")),
                ("log", i18n.t("日志")),
                ("history", i18n.t("历史")),
            ],
            value=getattr(self, "_right_tab", "measure"),
            command=self._show_right_tab,
            compact=False,
        )
        tabs.pack(fill="x", pady=(S(10), S(10)), before=self._right_pages_host)
        self._right_tabs = tabs

    def _rebuild_right_tabs(self) -> None:
        """切语言时重建页签文案（SegmentedControl 的文案在构造时固定）。"""
        old = getattr(self, "_right_tabs", None)
        if old is not None:
            try:
                old.destroy()
            except tk.TclError:
                pass
        self._build_right_tabs()

    def _show_right_tab(self, name: str) -> None:
        """切换右栏页面（同一时间只 pack 一个，状态与数据都保留）。"""
        pages = getattr(self, "_right_pages", {})
        page = pages.get(name)
        if page is None:
            return
        try:
            for other in pages.values():
                if other is not page and other.winfo_manager():
                    other.pack_forget()
            if not page.winfo_manager():
                page.pack(fill="both", expand=True)
        except tk.TclError:
            return
        self._right_tab = name
        tabs = getattr(self, "_right_tabs", None)
        if tabs is not None:
            try:
                tabs.set(name, notify=False)
            except tk.TclError:
                pass

    def _add_right_pane(self) -> None:
        S = self.theme.S
        try:
            self._paned.add(
                self._right_card, minsize=S(RIGHT_MIN), width=S(RIGHT_WIDTH), stretch="never"
            )
            self._right_visible = True
        except tk.TclError:
            self._right_visible = False
        self._sash_pending = True
        self._restore_sash_soon()

    # ---------------------------------------------------------------- 分栏位置
    def _on_sash_moved(self, _event=None) -> None:
        """拖动分栏后记下左栏宽度；真正落盘由 on_close 统一 save_config。"""
        try:
            x = int(self._paned.sash_coord(0)[0])
        except (tk.TclError, IndexError):
            return
        if x > 0:
            self.config.sash_x = x

    def _on_paned_configure(self, _event=None) -> None:
        """窗口第一次拿到真实宽度时补一次恢复（启动时 after_idle 可能还太早）。"""
        self._restore_sash()

    def _restore_sash_soon(self) -> None:
        """等布局完成再摆 sash：此时 winfo_width 才是真实宽度。"""
        try:
            self._paned.after_idle(self._restore_sash)
        except tk.TclError:
            pass

    def _restore_sash(self) -> None:
        """恢复上次的左栏宽度；对窗口尺寸做范围校验，越界就夹回安全区间。

        恢复是"一次性"的：成功摆好后清掉 pending，之后用户再拖 sash 不会被拽回去；
        切主题/重新展开右栏会重新置 pending 再恢复一次。
        """
        if not getattr(self, "_sash_pending", False) or not getattr(self, "_right_visible", False):
            return
        want = int(getattr(self.config, "sash_x", 0) or 0)
        if want <= 0:
            self._sash_pending = False
            return
        try:
            width = int(self._paned.winfo_width())
        except tk.TclError:
            return
        # 左/中/右三栏都留够 minsize，窗口被缩小时宁可放弃恢复也不能把画布挤没
        lo = self.theme.S(LEFT_MIN)
        hi = width - self.theme.S(RIGHT_MIN) - self.theme.S(CENTER_MIN) - self.theme.S(16)
        if width <= 0 or hi <= lo:
            return  # 还没布局完，等下一次 Configure / after_idle
        want = max(lo, min(want, hi))
        self._sash_pending = False
        try:
            self._paned.sash_place(0, want, 0)
        except tk.TclError:
            self._sash_pending = True

    # ================================================================ 状态栏
    def _build_statusbar(self) -> None:
        p = self.palette
        S = self.theme.S
        box = tk.Frame(self, bg=p.surface, bd=0, highlightthickness=0)
        box.pack(side="bottom", fill="x")
        self._theme.add(box, bg="surface")
        divider = Divider(box, self.theme)
        divider.pack(fill="x")
        self._dividers.append(divider)

        row = tk.Frame(box, bg=p.surface, height=S(STATUSBAR_HEIGHT))
        row.pack(fill="x")
        row.pack_propagate(False)
        self._theme.add(row, bg="surface")

        dot_size = S(8)
        self._status_dot = tk.Canvas(
            row,
            width=dot_size,
            height=dot_size,
            bg=p.surface,
            bd=0,
            highlightthickness=0,
        )
        self._status_dot.pack(side="left", padx=(S(12), S(7)))
        self._theme.add(self._status_dot, bg="surface")
        self._status_dot_color = p.success
        self._last_painted_dot_color = None
        self._paint_status_dot()

        self._status_var = tk.StringVar(value=i18n.t("就绪"))
        self._status_label = tk.Label(
            row,
            textvariable=self._status_var,
            bg=p.surface,
            fg=p.text_muted,
            font=self.theme.font(FONT_AUX),
            anchor="w",
        )
        self._status_label.pack(side="left", fill="x", expand=True)
        self._theme.add(self._status_label, bg="surface", fg="text_muted")

        # 右侧自右向左：语言 → F1 → 视图 Chip → 悬停读数（悬停读数落在中间偏右）
        self._status_lang_button = IconButton(
            row,
            self.theme,
            "globe",
            self._toggle_language,
            size="xs",
            tooltip="切换界面语言（中文 / English）",
        )
        self._status_lang_button.pack(side="right", padx=(0, S(10)))
        self._theme_buttons.append(self._status_lang_button)
        self._f1_kbd = Kbd(row, self.theme, "F1", tone="on_surface")
        self._f1_kbd.pack(side="right", padx=(0, S(8)))
        self._f1_kbd.configure(cursor="hand2")
        self._f1_kbd.bind("<Button-1>", lambda _e: self._show_shortcuts())
        self._view_chip = Chip(
            row,
            self.theme,
            i18n.tr("视图：自动", "View: Auto"),
            tone="outline",
            clickable=True,
            command=self._autoscale,
        )
        self._view_chip.pack(side="right", padx=(0, S(6)))
        self._view_var = tk.StringVar(value=i18n.tr("视图：自动", "View: Auto"))
        self._hover_var = tk.StringVar(value="")
        self._hover_label = tk.Label(
            row,
            textvariable=self._hover_var,
            bg=p.surface,
            fg=p.text,
            font=self.theme.font(FONT_AUX, mono=True),
            anchor="e",
            padx=S(10),
        )
        self._hover_label.pack(side="right")
        self._theme.add(self._hover_label, bg="surface", fg="text")

    def _paint_status_dot(self) -> None:
        """状态圆点：空闲=成功色，有工具/测量在进行=强调色（比粗竖条克制）。"""
        dot = getattr(self, "_status_dot", None)
        if dot is None:
            return
        try:
            dot.delete("all")
            size = float(self.theme.S(8))
            dot.create_oval(
                0.5, 0.5, size - 0.5, size - 0.5, fill=self._status_dot_color, outline=""
            )
        except tk.TclError:
            pass

    def _update_status_dot(self) -> None:
        active = (
            getattr(self, "_tool", Tool.IDLE) != Tool.IDLE
            or bool(getattr(self, "_measure_mode", None))
            or bool(getattr(self, "_pick_mode", None))
        )
        new_color = self.palette.accent if active else self.palette.success
        if (
            new_color == getattr(self, "_status_dot_color", None)
            and getattr(self, "_last_painted_dot_color", None) == new_color
        ):
            return
        self._status_dot_color = new_color
        self._last_painted_dot_color = new_color
        self._paint_status_dot()

    # ================================================================ 画布头：路径 / 模式条
    def _update_path_text(self) -> None:
        """路径按标签实际宽度加省略号（完整路径挂在 tooltip 上）。"""
        label = getattr(self, "_path_label", None)
        if label is None:
            return
        full = str(getattr(self, "_path_full", "") or "")
        text = full or i18n.t("尚未打开文件")
        try:
            width = label.winfo_width() - self.theme.S(2)
        except tk.TclError:
            return
        if width <= 1:
            width = self.theme.S(260)  # 首帧还没拿到真实宽度
        key = (text, width)
        if key == getattr(self, "_last_path_render", None):
            return
        self._last_path_render = key
        try:
            label.configure(text=ellipsize(self.theme.font_obj(FONT_MICRO), text, width))
        except tk.TclError:
            pass

    def _on_path_enter(self, event) -> None:
        full = str(getattr(self, "_path_full", "") or "")
        tooltip = getattr(self, "_path_tooltip", None)
        if full and tooltip is not None:
            tooltip.show_after(full, getattr(event, "x_root", 0), getattr(event, "y_root", 0))

    def _mode_icon_name(self) -> str:
        """模式条左侧图标（按当前工具/测量类型换，没在模式里就用 crosshair）。"""
        if getattr(self, "_pick_mode", None) == "baseline":
            return "baseline"
        mode = getattr(self, "_measure_mode", None)
        if mode == "area":
            return "area"
        if mode == "fwhm":
            return "width"
        return {
            Tool.DRAG_SHIFT: "drag",
            Tool.DRAG_SCALE: "resize",
            Tool.ZOOM_RANGE: "crop",
        }.get(getattr(self, "_tool", Tool.IDLE), "crosshair")

    def _draw_mode_icon(self, name: str) -> None:
        canvas = getattr(self, "_mode_icon", None)
        if canvas is None:
            return
        size = float(self.theme.S(14))
        try:
            canvas.delete("all")
            icons.draw_icon(canvas, name, size / 2.0, size / 2.0, size, self.palette.accent)
        except tk.TclError:
            pass
