"""主窗口：应用栏 + 三栏布局 + 菜单 + 快捷键 + 状态栏。

职责边界：这里只做"把用户动作翻译成 controller 调用"和"把 controller 状态画到
控件上"，不写数值算法、不直接写文件（导出统一走 controller → exporters）。

拆分后的边界（公开 API 与拆分前一致）：
  menus.py      MenuMixin      —— 应用栏菜单条：每个菜单的条目 spec
  layout.py     LayoutMixin    —— 应用栏 / 三栏 / 画布头 / 检查器页签 / 状态栏与信号接线
  shortcuts.py  ShortcutMixin  —— 快捷键 / Esc / F1 / 关于
  actions.py    ActionsMixin   —— 列表、画布、工具、处理、视图、文件、编辑、日志、主题
  本文件只保留：初始化、状态刷新、主题重建、关闭。

布局（v3）：
  应用栏：logo + 应用名 + 自绘菜单条 + 主题/语言/F1 图标按钮
  左栏：光谱列表 + 处理工具面板
  中央：画布头（标题 / 路径 / nm·eV / 视图工具 / 锁定 Chip）+ 画布
  右栏：检查器（测量 / 日志 / 历史 三个页签，默认收起，从「视图」菜单打开）
  状态栏：状态圆点 + 消息 + 悬停读数 + 视图 Chip + F1 + 语言
"""

from __future__ import annotations

import queue
import threading
import tkinter as tk

from ..config import AppConfig
from . import dialogs, i18n
from .actions import ActionsMixin
from .canvas import PlotCanvas, Tool
from .colors import DEFAULT_GRADIENT
from .controller import AppController
from .layout import LayoutMixin
from .menus import MenuMixin
from .shortcuts import APP_TITLE, SHORTCUTS, ShortcutMixin
from .theme import Palette, apply_theme
from .widgets import Toast

__all__ = ["APP_TITLE", "SHORTCUTS", "MainWindow"]


class MainWindow(MenuMixin, LayoutMixin, ShortcutMixin, ActionsMixin, tk.Frame):
    """应用主窗口。所有按钮/菜单动作最终都落到 AppController。"""

    def __init__(self, root: tk.Misc, config: AppConfig, palette: Palette, theme=None):
        self.root = root
        self.config = config
        self.theme = theme or apply_theme(root, palette)
        self.palette = self.theme.palette
        # 先把语言定下来再建控件：构建期的 i18n.t() 直接给出正确语言，
        # 之后 apply_language 只做兜底刷新（例如 Quartz 菜单/动态控件）。
        i18n.set_language(config.language)
        super().__init__(root, bg=self.palette.bg)
        self.pack(fill="both", expand=True)

        self.controller = AppController(config)
        self.controller.state.show_grid = bool(config.show_grid)
        self._toast = Toast(root, self.theme)
        self._tool = Tool.IDLE
        self._plot_drag_committing = False
        self._measure_mode: str | None = None
        self._pick_mode: str | None = None  # "baseline"：下一步点图取波长
        self._right_visible = bool(config.right_panel)
        # 日志很长时右栏只显示末尾 N 行；用户可以点"展开"看完整日志
        self._log_expanded = False
        self._show_legend = bool(config.show_legend)
        self._show_data_dir = bool(config.show_data_dir)
        self._last_gradient = DEFAULT_GRADIENT
        self._shortcut_win: tk.Toplevel | None = None
        self._destroyed = False
        # 分栏位置恢复是"一次性"的：布局还没拿到真实宽度时会保持 pending，等 Configure
        self._sash_pending = True
        # 可选本地控制桥（--bridge 启动时启用）：后台 HTTP 线程通过队列派发到 Tk 主线程
        self._bridge_server = None
        self._bridge_queue: queue.Queue | None = None
        self._bridge_poll_job: str | None = None

        self._wire_controller()
        # 先搭外壳（应用栏里含菜单条宿主），再往里填菜单条目
        self._build_layout()
        self._build_menu()
        i18n.apply_language(root, config.language)
        self._bind_shortcuts()
        self._init_window()
        self._refresh_all()
        self._set_status(
            i18n.tr("就绪 · 请打开光谱文件（Ctrl+O）", "Ready · Open a spectrum (Ctrl+O)")
        )

    # ================================================================ 初始化
    def _wire_controller(self) -> None:
        self.controller.on_state_changed = self._on_state_changed
        self.controller.on_log_changed = self._refresh_log
        self.controller.on_status = self._set_status
        self.controller.on_toast = self._show_toast
        self.controller.on_error = self._show_error

    def _init_window(self) -> None:
        try:
            # 版本号从包元数据取，避免标题栏写死后和真实版本脱节
            from .. import __version__

            self.root.title("%s · v%s" % (i18n.tr(APP_TITLE, "Spectra Workbench"), __version__))
        except tk.TclError:
            pass
        self.root.protocol("WM_DELETE_WINDOW", self.on_close)
        try:
            screen_w = self.root.winfo_screenwidth()
            screen_h = self.root.winfo_screenheight()
        except tk.TclError:
            screen_w, screen_h = 1280, 800
        # 最小尺寸也要按屏幕夹一下：125%/150% 缩放下 S(1020)×S(680) 可能比屏幕还大，
        # 那样窗口一启动就被窗口管理器裁掉一截（左栏底部内容看不见）
        min_w = min(self.theme.S(1020), max(screen_w - self.theme.S(40), 640))
        min_h = min(self.theme.S(680), max(screen_h - self.theme.S(80), 480))
        geometry = (self.config.window_geometry or "").strip()
        if geometry:
            try:
                self.root.geometry(geometry)
            except tk.TclError:
                geometry = ""
        if not geometry:
            self.root.update_idletasks()
            width = max(min_w, min(self.theme.S(1240), screen_w - self.theme.S(40)))
            height = max(min_h, min(self.theme.S(820), screen_h - self.theme.S(80)))
            x = max((screen_w - width) // 2, 0)
            y = max((screen_h - height) // 2 - 20, 0)
            self.root.geometry("%dx%d+%d+%d" % (width, height, x, y))
        self.root.minsize(min_w, min_h)

    # ================================================================ 状态刷新
    def _on_state_changed(self, kind: str) -> None:
        if self._destroyed:
            return
        if kind == "all":
            self._refresh_all()
        elif kind == "data":
            self._refresh_data()
            self._refresh_measure()
        elif kind == "selection":
            self._refresh_selection()
        elif kind == "colors":
            self._refresh_colors()
        elif kind == "view":
            self._refresh_view()
        elif kind == "xmode":
            self._refresh_view(autoscale=True)
        elif kind == "measure":
            self._refresh_marks()
            self._refresh_measure()
        elif kind == "log":
            self._refresh_log()
        self._refresh_actions()

    def _refresh_all(self) -> None:
        self._refresh_data()
        self._refresh_view()
        self._refresh_measure()
        self._refresh_log()
        self._refresh_actions()

    def _visible_plots(self) -> tuple[PlotCanvas, ...]:
        derivative = self._derivative_canvas
        if derivative is not None and derivative.winfo_manager():
            return self.canvas, derivative
        return (self.canvas,)

    def _on_plot_view_changed(self, source: PlotCanvas) -> None:
        plots = self._visible_plots()
        if len(plots) == 2 and source in plots:
            other = plots[1] if source is self.canvas else self.canvas
            other.sync_x_view(source.get_xlim(), source.is_view_locked())
        self._refresh_view_lock()

    def _fit_plots(self) -> None:
        plots = self._visible_plots()
        for plot in plots:
            plot.commit_pending_drag()
        for plot in plots:
            plot.autoscale(y_only=plot is not self.canvas)

    def _refresh_data(self) -> None:
        state = self.controller.state
        order = state.display_order
        revision = self.controller.revision
        self._spectrum_list.set_items(state.spectra, state.selected_ids, state.current_id)
        self.canvas.set_spectra(state.spectra, state.selected_ids, revision)
        self.canvas.set_x_labels(not order)
        self._derivative_seg.set(str(order), notify=False)

        derivative = self._derivative_canvas
        if not order and derivative is not None and derivative.winfo_manager():
            derivative.cancel_interaction()
            derivative.grid_remove()
            self._plot_stack.rowconfigure(1, weight=0, uniform="")
        # 松手提交时保留视口，让曲线留在拖到的位置。
        if not self._plot_drag_committing:
            self.canvas.refit_after_data_change()
        if order:
            if derivative is None:
                derivative = self._derivative_canvas = self._create_plot()
            showing = bool(derivative.winfo_manager())
            order_changed = not showing or order != derivative.derivative_order
            if order_changed:
                derivative.cancel_interaction()
            derivative.set_spectra(
                state.spectra, state.selected_ids, revision, derivative_order=order
            )
            derivative.sync_x_view(self.canvas.get_xlim(), self.canvas.is_view_locked())
            derivative.set_view(
                state.x_mode, False, state.show_grid, self.controller.effective_vline(), fit_x=False
            )
            if order_changed and derivative.is_view_locked():
                derivative.apply_zoom(*derivative.get_xlim())
            elif order_changed or (
                not self._plot_drag_committing and not derivative.is_view_locked()
            ):
                derivative.autoscale(y_only=True)
            if not showing:
                derivative.set_show_legend(self._show_legend)
                derivative.set_show_data_dir(self._show_data_dir)
                self._plot_stack.rowconfigure(1, weight=1, uniform="plots")
                derivative.grid(row=1, column=0, sticky="nsew")
                self._set_tool(self._tool)
        self._refresh_marks()
        self._refresh_path_label()
        self._count_chip.set_text(i18n.count_text(len(state.spectra)))

    def _refresh_selection(self) -> None:
        state = self.controller.state
        self._spectrum_list.sync_selection(state.selected_ids, state.current_id)
        for plot in self._visible_plots():
            plot.set_selected(state.selected_ids)
        self._refresh_path_label()
        self._refresh_measure()

    def _refresh_colors(self) -> None:
        state = self.controller.state
        self._spectrum_list.refresh_colors(state.spectra)
        for plot in self._visible_plots():
            plot.refresh_colors()

    def _refresh_view(self, autoscale: bool = False) -> None:
        state = self.controller.state
        for plot in self._visible_plots():
            original = plot is self.canvas
            plot.set_view(
                state.x_mode,
                original and state.y_log,
                state.show_grid,
                self.controller.effective_vline(),
                fit_x=original,
            )
        if autoscale:
            self._fit_plots()
        try:
            self._xmode_seg.set(str(state.x_mode.value), notify=False)
        except tk.TclError:
            pass
        self._refresh_path_label()

    def _refresh_marks(self) -> None:
        state = self.controller.state
        is_stale = self.controller.measurement_is_stale
        area = self.controller.last_areas
        area_range = None if is_stale(area) else state.area_range_nm
        area_ids = (
            tuple(row["spectrum_id"] for row in area["rows"]) if area and area_range else None
        )
        marks = [mark for mark in state.fwhm_marks if not is_stale(mark)]
        self.canvas.set_marks(area_range, marks, area_spectrum_ids=area_ids)

    def _refresh_measure(self) -> None:
        panel = getattr(self, "_measure", None)
        if panel is None:
            return
        setter = getattr(panel, "set_measurements", None)
        if setter is not None:
            # 面板组交付的新接口：直接传结构化结果，排版交给面板
            try:
                area, fwhm = self.controller.last_areas, self.controller.last_fwhm
                setter(
                    area=area,
                    fwhm=fwhm,
                    area_stale=self.controller.measurement_is_stale(area),
                    fwhm_stale=self.controller.measurement_is_stale(fwhm),
                )
                return
            except TypeError:
                pass
        panel.set_results(self._area_text(), self._fwhm_text())

    def _area_text(self) -> str:
        """积分结果的可读文本（老面板 set_results 的回退路径）。"""
        data = self.controller.last_areas
        if not data:
            return i18n.t("尚未测量")
        lines = [
            i18n.tr("积分 %s ~ %s %s", "Area %s ~ %s %s")
            % ("%.4g" % data["x1"], "%.4g" % data["x2"], data["unit"])
        ]
        for row in data["rows"][:3]:
            lines.append(
                i18n.tr("· %s  净 %s", "· %s  net %s") % (row["name"], "%.4g" % row["net"])
            )
        if len(data["rows"]) > 3:
            lines.append(i18n.tr("…共 %d 条", "…%d items in total") % len(data["rows"]))
        return "\n".join(lines)

    def _fwhm_text(self) -> str:
        """半高全宽结果的可读文本（老面板 set_results 的回退路径）。"""
        data = self.controller.last_fwhm
        if not data:
            return i18n.t("尚未测量")
        lines = []
        for row in data["rows"][:3]:
            lines.append("· %s  FWHM %s nm" % (row["name"], "%.3f" % row["fwhm_nm"]))
        if len(data["rows"]) > 3:
            lines.append(i18n.tr("…共 %d 条", "…%d items in total") % len(data["rows"]))
        return "\n".join(lines)

    def _refresh_log(self) -> None:
        if not hasattr(self, "_log_panel"):
            return
        text = self.controller.log_text()
        lines = text.splitlines()
        limit = 0 if self._log_expanded else 120
        truncated = bool(limit) and len(lines) > limit
        shown = "\n".join(lines[-limit:]) if truncated else text
        self._log_panel.set_log_text(shown, truncated=truncated)
        self._log_panel.set_expanded(self._log_expanded)
        self._refresh_history()

    def _toggle_log_expand(self) -> None:
        """日志面板"展开 / 收起"：展开时显示完整日志，收起时只留末尾 120 行。"""
        self._log_expanded = not self._log_expanded
        self._refresh_log()
        self._set_status(
            i18n.tr("日志已展开", "Log expanded")
            if self._log_expanded
            else i18n.tr("日志已收起", "Log collapsed")
        )

    def _refresh_history(self) -> None:
        """撤销/重做栈变化后刷新历史面板。"""
        if not hasattr(self, "_history"):
            return
        try:
            self._history.set_items(self.controller.history_items())
        except tk.TclError:
            pass

    def _jump_history(self, position: int) -> None:
        """双击历史项：回退/前进到该步。"""
        if self.controller.jump_history(position):
            self._toast.show(
                i18n.tr("已跳转到历史第 %d 步", "Jumped to history step %d") % (position + 1)
            )

    def _refresh_path_label(self) -> None:
        cur = self.controller.state.current()
        path = (cur.path or "") if cur is not None else ""
        self._path_full = path
        self._update_path_text()
        self.canvas.set_path_label(path)

    def _refresh_actions(self) -> None:
        if self._destroyed:
            return
        state = self.controller.state
        self._processing.set_undo_enabled(self.controller.can_undo())
        self._processing.set_redo_enabled(self.controller.can_redo())
        panel_tool = {
            Tool.DRAG_SHIFT: "drag_shift",
            Tool.DRAG_SCALE: "drag_scale",
        }.get(self._tool)
        self._processing.set_tool_active(panel_tool)
        self._processing.set_measure_active(self._measure_mode)
        self._crop_button.set_active(self._tool == Tool.ZOOM_RANGE)
        self._grid_button.set_active(bool(state.show_grid))
        self._log_button.set_active(state.y_log)
        self._legend_button.set_active(bool(self._show_legend))
        data_dir_button = getattr(self, "_data_dir_button", None)
        if data_dir_button is not None:
            data_dir_button.set_active(bool(self._show_data_dir))
        inspector = getattr(self, "_inspector_button", None)
        if inspector is not None:
            inspector.set_active(bool(self._right_visible))
        self._refresh_mode_banner()
        self._refresh_view_lock()
        self._update_status_dot()

    def _refresh_view_lock(self) -> None:
        """视图被滚轮/框选锁住时：画布头出现"已锁定" Chip，状态栏 Chip 同步变警告色。"""
        try:
            locked = bool(self.controller.state.spectra) and self.canvas.is_view_locked()
        except (tk.TclError, AttributeError):
            return
        state_key = (locked, self.palette.name, i18n.get_language())
        if state_key == getattr(self, "_last_view_lock_key", None):
            return
        self._last_view_lock_key = state_key
        text = (
            i18n.tr("视图：已锁定", "View: Locked")
            if locked
            else i18n.tr("视图：自动", "View: Auto")
        )
        try:
            self._view_var.set(text)
        except (tk.TclError, AttributeError):
            pass
        try:
            self._view_chip.set_text(text)
            self._view_chip.set_tone("warning" if locked else "outline")
            if locked:
                if not self._lock_chip.winfo_manager():
                    self._lock_chip.pack(side="right")
            elif self._lock_chip.winfo_manager():
                self._lock_chip.pack_forget()
        except tk.TclError:
            pass

    def _set_status(self, text: str) -> None:
        if text == getattr(self, "_last_status_text", None):
            return
        self._last_status_text = text
        try:
            self._status_var.set(text)
        except (tk.TclError, AttributeError):
            pass
        self._update_status_dot()

    def _show_toast(self, text: str, kind: str = "success") -> None:
        self._toast.show(text, kind)

    def _show_error(self, title: str, message: str, detail: str = "") -> None:
        dialogs.show_error(self.root, self.theme, title, message, detail)

    # ================================================================ 主题重建
    def _rebuild_ui(self, palette: Palette) -> None:
        """换主题：原地重刷颜色，不销毁控件。

        P3-5 之前是"销毁整个视图层再重建"，窗口会闪一下、滚动位置/分栏位置都会丢。
        现在按控件角色原地重配：主题上下文、ttk 样式、零散 tk 控件（ThemeBindings）、
        菜单条、各面板 on_theme、画布 update_theme。数据/选中/缩放/撤销/日志天然保留。
        """
        if palette.name == self.palette.name:
            return
        # 快捷键窗口是旧配色且是独立 Toplevel，直接关掉
        if self._shortcut_win is not None:
            try:
                self._shortcut_win.destroy()
            except tk.TclError:
                pass
            self._shortcut_win = None
        self.palette = palette
        self.theme = apply_theme(self.root, palette)
        self._toast.set_theme(self.theme)
        try:
            self.configure(bg=palette.bg)
        except tk.TclError:
            pass
        self._restyle_menu()
        self._last_view_lock_key = None
        self._last_path_render = None
        self._last_painted_dot_color = None
        self._apply_theme_to_layout()
        # 只刷新"显示什么"，不调用 _refresh_all：那会触发 autoscale 把用户缩放位置重置
        self._refresh_view()
        self._refresh_marks()
        self._refresh_measure()
        self._refresh_log()
        self._refresh_actions()
        try:
            self.canvas.canvas.draw_idle()
        except (tk.TclError, AttributeError):
            pass
        theme_name = i18n.tr("暗色", "dark") if palette.name == "dark" else i18n.tr("浅色", "light")
        self._set_status(i18n.tr("已切换到%s主题。", "Switched to the %s theme.") % theme_name)

    # ================================================================ Bridge 桥接
    def attach_bridge(self, server) -> None:
        """绑定 BridgeServer 并在 Tk 主线程启动队列轮询。"""
        self._bridge_server = server
        self._bridge_queue = queue.Queue()
        if self._bridge_poll_job is None:
            self._bridge_poll_job = self.root.after(20, self._poll_bridge)

    def invoke_on_main(self, fn, timeout: float = 55.0):
        """从后台线程同步投递一个回调到 Tk 主线程执行并返回结果。"""
        q = self._bridge_queue
        if q is None or self._destroyed:
            raise RuntimeError("Bridge main-thread queue is not active.")
        done = threading.Event()
        box: dict = {}
        q.put((fn, box, done))
        if not done.wait(timeout=timeout):
            raise TimeoutError("Timed out waiting for Tk main thread.")
        if "error" in box:
            raise box["error"]
        return box.get("result")

    def _poll_bridge(self) -> None:
        self._bridge_poll_job = None
        if self._destroyed or self._bridge_queue is None:
            return
        while True:
            try:
                fn, box, done = self._bridge_queue.get_nowait()
            except queue.Empty:
                break
            try:
                box["result"] = fn()
            except Exception as exc:
                box["error"] = exc
            finally:
                done.set()
        if not self._destroyed:
            try:
                self._bridge_poll_job = self.root.after(20, self._poll_bridge)
            except tk.TclError:
                self._bridge_poll_job = None

    def focus_window(self) -> None:
        """唤醒并尽量置顶当前窗口（Windows 下用瞬时 topmost 突破焦点限制）。"""
        if self._destroyed:
            return
        try:
            self.root.deiconify()
            self.root.lift()
            self.root.attributes("-topmost", True)
            self.root.after(
                150,
                lambda: None if self._destroyed else self.root.attributes("-topmost", False),
            )
            self.root.focus_force()
        except tk.TclError:
            pass

    # ================================================================ 关闭
    def on_close(self) -> None:
        if self._bridge_poll_job is not None:
            try:
                self.root.after_cancel(self._bridge_poll_job)
            except tk.TclError:
                pass
            self._bridge_poll_job = None
        if self._bridge_server is not None:
            server = self._bridge_server
            self._bridge_server = None
            try:
                server.stop()
            except Exception:
                pass
        try:
            self.config.window_geometry = self.root.geometry()
        except tk.TclError:
            pass
        # 分栏位置：只在右栏展开时才有意义（收起时 sash 0 指向的已经不是左右分界）
        try:
            if self._right_visible:
                self.config.sash_x = int(self._paned.sash_coord(0)[0])
        except (tk.TclError, IndexError):
            pass
        self.config.right_panel = self._right_visible
        self.config.show_grid = bool(self.controller.state.show_grid)
        self.config.show_legend = bool(self._show_legend)
        self.config.show_data_dir = bool(self._show_data_dir)
        self.config.save_config()
        self._destroyed = True
        try:
            self.root.destroy()
        except tk.TclError:
            pass
