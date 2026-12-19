"""画布渲染管线：matplotlib 嵌入 Tk。

与 v1 的关键区别（也是"更流畅"的来源）：
- 首次为每条光谱建一条 Line2D，之后只用 set_data 增量更新，绝不 ax.clear()；
- 显示层按画布像素宽度做 min-max 抽稀（保峰形、保极值），导出/测量用全量数据；
- 选中高亮只改 linewidth/alpha/zorder，O(选中数)；
- 竖线、十字光标、框选矩形用 blit 局部刷新，拖动时不整图重绘。

交互状态机紧挨着画布：任意时刻只有一个 Tool，避免 v1 七个布尔量互相抢事件。
实现上拆成 canvas_style（常量/纯函数）、canvas_render（渲染）、
canvas_interaction（交互）三个模块，本文件只负责组装初始化与公开 API。
"""

from __future__ import annotations

import tkinter as tk

import matplotlib

matplotlib.use("TkAgg")  # 必须在导入后端之前指定，避免无头环境选到 Agg 后端

from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg  # noqa: E402
from matplotlib.figure import Figure  # noqa: E402

from ..core.model import XMode  # noqa: E402
from . import i18n  # noqa: E402
from .canvas_interaction import InteractionMixin  # noqa: E402
from .canvas_render import RenderMixin  # noqa: E402
from .canvas_style import EXPORT_FIGSIZE, Tool, _configure_matplotlib  # noqa: E402
from .theme import ThemeContext  # noqa: E402

__all__ = ["PlotCanvas", "Tool"]


class PlotCanvas(RenderMixin, InteractionMixin, tk.Frame):
    """光谱画布。只负责"把状态画出来"，不写文件、不弹框、不做数值算法。"""

    def __init__(self, parent, theme: ThemeContext):
        p = theme.palette
        super().__init__(parent, bg=p.surface, bd=0, highlightthickness=0)
        self.theme = theme
        self.palette = p
        _configure_matplotlib(theme)

        # DPI 我们自己在两处折算：figure.dpi 乘 scale（字体/线宽按物理像素放大）、
        # theme.S() 乘 scale（控件内边距）。TkAgg 在窗口 <Map> 时还会按 tk scaling
        # 再乘一次 device pixel ratio（_update_device_pixel_ratio），叠起来就是双重放大：
        # 画布缓冲区比控件大 25%/50%，显示时被裁切（125% 下坐标轴右/下会被切掉）。
        # 这里把 TkAgg 的 ratio 更新关掉，DPI 完全由我们这层负责。
        self.fig = Figure(
            figsize=EXPORT_FIGSIZE, dpi=100.0 * max(1.0, float(theme.scale)), facecolor=p.canvas_bg
        )
        # 初始留白先给保守值，真正的位置由 _fit_margins() 按像素需求算（留白收紧）
        self.fig.subplots_adjust(left=0.075, right=0.985, bottom=0.095, top=0.965)
        self.ax = self.fig.add_subplot(111)

        self.canvas = FigureCanvasTkAgg(self.fig, master=self)
        # 关掉 TkAgg 的 HiDPI 二次放大（见上面 figure dpi 的注释）
        self.canvas._set_device_pixel_ratio = lambda *_a, **_k: False
        self.canvas_widget = self.canvas.get_tk_widget()
        self.canvas_widget.configure(bg=p.surface, bd=0, highlightthickness=0)
        self.canvas_widget.pack(fill="both", expand=True)

        # ---- 回调（由 MainWindow 注入；默认空实现，避免到处判空） ----
        self.on_spectrum_clicked = None  # (spectrum, additive)
        self.on_vline_moved = None  # (nm)
        self.on_range_selected = None  # (x1, x2) 当前横轴显示坐标；x1==x2 表示单击
        self.on_wavelength_picked = None  # (nm) 点图取波长（扣基线用）
        self.on_zoom_selected = None  # (x0, x1, y0|None, y1|None) 框选缩放
        self.on_hover = None  # (nm, y)
        self.on_drag_commit = None  # (tool: "shift"|"scale", value: float)
        self.on_double_click = None  # (which: "x"|"y"|"both")
        self.on_context_menu = None  # (event)
        self.on_status = None  # (text)
        self.on_view_changed = None  # () 视图锁定状态可能变化（滚轮缩放/适配/框选）

        # ---- 数据 ----
        self._spectra: list = []
        self._by_id: dict = {}
        self._lines: dict = {}  # id -> Line2D（基础线，始终"未选中"样式）
        self._sel_lines: dict = {}  # id -> Line2D（选中高亮叠加线，animated/blit 刷新）
        self._full: dict = {}  # id -> (x, y) 全量显示坐标
        self._dec: dict = {}  # id -> (x, y) 抽稀显示坐标
        self._dec_idx: dict = {}  # id -> 抽稀点在 full 中的索引
        self._signature: dict = {}  # id -> 数据指纹（判断是否需要 set_data）
        self._colors: dict = {}
        self._selected: set = set()
        self._dimmed = False  # 有选中集合时基础线整体压淡（只在空/非空切换时重绘）
        self._last_width = 0
        self._last_revision = None

        # ---- 视图状态 ----
        self._x_mode = XMode.NM
        self.derivative_order = 0
        self._show_x_labels = True
        self._y_log = False
        self._show_grid = False
        self._show_legend = False
        self._legend = None
        self._show_data_dir = False
        self._dir_label = None  # 图片右上角的"数据目录"标注（figure 级文本，导出会带上）
        self._vline_nm: float | None = None
        self._tool = Tool.IDLE
        # 用户框选/手动设过范围后锁定视图：处理数据不再自动适配，只有"适配"能解锁
        self._view_locked = False
        self._zoom_start: dict | None = None

        # ---- 动态图元（blit） ----
        self._bg = None
        self._stable_bg = None  # _bg + 静态叠加层（选中高亮线 + FWHM 标注）
        self._dynamic_drawn = False
        self._draw_job = None
        self._blit_job = None
        self._last_blit_t = 0.0
        self._in_draw_loop = False
        self._draw_again = False
        self._exporting = False
        self._pending_resize: tuple[int, int] | None = None
        self._last_canvas_px: tuple[int, int] | None = None
        self._resize_apply_job = None
        self._scroll_preview_job = None
        self._scroll_settle_job = None
        self._scrolling = False
        self._vline = None
        self._vline_text = None
        self._xhair_v = None
        self._xhair_h = None
        self._xhair_text = None
        self._pick_dot = None
        self._selection_rect = None
        self._selection_x0 = None
        self._selection_x0_px = None
        self._resize_job = None
        self._hover_t = 0.0
        self._status_t = 0.0
        self._cursor = ""
        self._drag: dict = {}
        self._area_artists: list = []
        self._fwhm_artists: list = []
        self._area_range = None
        self._area_spectrum_ids: tuple[str, ...] | None = None
        self._fwhm_marks: list = []
        self._marks_key = None  # 上次画标注时的可见范围 (xlim, ylim)，用于变化检测

        # ---- 静态标注（空状态 / 路径文本） ----
        self._empty_artists: list = []  # 幽灵光谱 + 提示文字，无光谱时显示
        self._empty_visible = None
        self._empty_title = None
        self._empty_hint = None
        self._empty_help = None
        self._path_text = ""  # 仅保留兼容：路径改由外壳在窗口头部显示，画布不再渲染

        self._build_empty_state()
        self._build_overlay_artists()
        self._fit_margins()
        self._restyle_axes()
        self._update_placeholder()

        # 语言切换由外壳触发，而画布的文案是 matplotlib 文本（i18n 只遍历 Tk 控件），
        # 这里用一个 0.9s 的轻量轮询兜底：只在语言真的变了时才重排文字。
        self._lang = i18n.get_language()
        self._lang_job = None
        self._lang_job = self.after(900, self._watch_language)
        self.bind("<Destroy>", self._on_destroy, add="+")

        # matplotlib 3.7 的 draw_idle() 是"立即重绘"，一次交互里多次调用就会连续
        # 整图重绘（每次上百毫秒），在 Windows 上表现为画面突闪。这里把画布的
        # draw_idle 换成按空闲队列合并：同一轮事件里的多次请求只真正画一次。
        self.canvas.draw_idle = self._queue_draw

        self.canvas.mpl_connect("draw_event", self._on_draw)
        self.canvas.mpl_connect("button_press_event", self._on_press)
        self.canvas.mpl_connect("motion_notify_event", self._on_motion)
        self.canvas.mpl_connect("button_release_event", self._on_release)
        self.canvas.mpl_connect("scroll_event", self._on_scroll)
        # 替换 FigureCanvasTkAgg.__init__ 里直接绑定的 <Configure> -> self.resize：
        # 拖动窗口边框/分栏时不再每像素执行一次全量 draw()，改为 60ms 防抖一次落位。
        self._orig_canvas_resize = self.canvas.resize
        self.canvas_widget.bind("<Configure>", self._on_canvas_tk_resize)
        self.canvas.draw()
