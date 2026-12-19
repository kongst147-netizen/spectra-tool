"""用户动作：列表 / 画布事件、工具、处理、视图、文件、编辑、日志、主题。

所有方法都通过多继承读取 MainWindow 上的 self 状态（controller / canvas / 控件引用），
不新增实例属性，保证拆分前后行为与公开 API 不变。
"""

from __future__ import annotations

import os
import tkinter as tk
import traceback
from io import BytesIO
from tkinter import filedialog

from ..core.model import XMode
from ..core.repro import build_repro_script
from . import dialogs, exporters, i18n
from .canvas import Tool
from .clipboard import copy_image_to_clipboard
from .colors import DEFAULT_GRADIENT, gradient_colors, preset_for, resolve_spectrum_colors
from .menu import check, item, sep, show_context_menu
from .theme import get_palette


class ActionsMixin:
    """把用户动作翻译成 controller 调用。"""

    # ================================================================ 列表事件
    def _on_list_selection(self, ids, current_id) -> None:
        self.controller.set_selection(ids, current_id)

    def _on_list_visibility(self, sid: str, visible: bool) -> None:
        self.controller.set_visible(sid, visible)

    def _on_list_rename(self, sid: str, name: str) -> None:
        self.controller.rename_spectrum(sid, name)

    def _pick_curve_color(self, sid: str) -> None:
        state = self.controller.state
        spectrum = state.by_id(sid)
        if spectrum is None:
            return
        current = resolve_spectrum_colors(state.spectra, self.palette.series).get(
            sid, self.palette.accent
        )
        accepted, color = dialogs.pick_curve_color(
            self.root,
            self.theme,
            spectrum.name,
            current,
            getattr(self, "_last_gradient", DEFAULT_GRADIENT),
        )
        if not accepted:
            return
        changed = self.controller.set_curve_colors({sid: color})
        if not changed:
            return
        if color is None:
            self._toast.show(i18n.tr("已恢复自动配色。", "Curve colors reset to auto."), "success")
        else:
            self._toast.show(
                i18n.tr("已更新「%s」的曲线颜色。", "Curve color updated for “%s”.")
                % spectrum.name,
                "success",
            )

    def _pick_current_curve_color(self) -> None:
        state = self.controller.state
        current = state.current()
        if current is None and state.selected_ids:
            current = state.selected()[0]
        if current is None:
            self._toast.show(i18n.tr("先选择一条曲线。", "Select a curve first."), "warning")
            return
        self._pick_curve_color(current.id)

    def _reset_curve_color(self, sid: str) -> None:
        if self.controller.set_curve_colors({sid: None}):
            self._toast.show(i18n.tr("已恢复自动配色。", "Curve colors reset to auto."), "success")

    def _reset_all_curve_colors(self) -> None:
        state = self.controller.state
        if not state.spectra:
            self._toast.show("当前没有已打开的光谱。", "warning")
            return
        changed = self.controller.set_curve_colors(
            {spectrum.id: None for spectrum in state.spectra}
        )
        if changed:
            self._toast.show(i18n.tr("已恢复自动配色。", "Curve colors reset to auto."), "success")

    def _choose_gradient_colors(self) -> None:
        state = self.controller.state
        if not state.spectra:
            self._toast.show(i18n.tr("当前没有已打开的光谱。", "No spectra are open."), "warning")
            return
        selected = state.selected()
        choice = dialogs.choose_gradient(
            self.root,
            self.theme,
            selected_count=len(selected),
            total_count=len(state.spectra),
            preset_key=getattr(self, "_last_gradient", DEFAULT_GRADIENT),
        )
        if not choice:
            return
        targets = selected if choice.get("scope") == "selected" and selected else state.spectra
        colors = gradient_colors(
            choice["preset"], len(targets), reverse=bool(choice.get("reverse"))
        )
        mapping = {spectrum.id: color for spectrum, color in zip(targets, colors)}
        changed = self.controller.set_curve_colors(mapping)
        self._last_gradient = preset_for(choice["preset"]).key
        if changed:
            preset = preset_for(choice["preset"])
            label = i18n.tr(preset.label_zh, preset.label_en)
            self._toast.show(
                i18n.tr("已为 %d 条曲线应用「%s」渐变。", "Applied the “%s” gradient to %d curves.")
                % (label, changed),
                "success",
            )

    def _on_list_context_menu(self, event, spectrum, x_root: int, y_root: int) -> None:
        """列表右键菜单（自绘弹层）：显隐 / 配色 / 选中 / 删除 / 清空。"""
        entries: list = []
        if spectrum is not None:
            entries.extend(
                [
                    item(
                        i18n.t("隐藏该光谱") if spectrum.visible else i18n.t("显示该光谱"),
                        lambda: self.controller.set_visible(spectrum.id, not spectrum.visible),
                        icon="eye-off" if spectrum.visible else "eye",
                    ),
                    item(
                        i18n.t("曲线颜色…"),
                        lambda: self._pick_curve_color(spectrum.id),
                        icon="palette",
                    ),
                ]
            )
            if spectrum.color:
                entries.append(
                    item(
                        i18n.t("恢复自动配色"),
                        lambda: self._reset_curve_color(spectrum.id),
                        icon="refresh",
                    )
                )
            entries.append(
                item(
                    i18n.t("只选中此条"),
                    lambda: self.controller.set_selection([spectrum.id], spectrum.id),
                    icon="check",
                )
            )
            entries.append(
                item(
                    i18n.t("复制选中曲线数据"),
                    self._copy_selected_curves,
                    icon="copy",
                )
            )
            entries.append(item(i18n.t("导出所选曲线…"), self._save_selected, icon="export"))
            entries.append(sep())
        entries.extend(
            [
                item(i18n.t("全选光谱"), self.controller.select_all, icon="check"),
                item(i18n.t("删除选中的光谱"), self._delete_selected, icon="trash", danger=True),
                sep(),
                # 列表头部的"清空"按钮取消后，把入口放到右键菜单（文件菜单里也有一份）
                item(i18n.t("清空全部光谱"), self._clear_all, icon="trash", danger=True),
            ]
        )
        show_context_menu(self.root, self.theme, entries, int(x_root), int(y_root))

    # ================================================================ 画布事件
    def _on_canvas_clicked(self, spectrum, additive: bool) -> None:
        self.controller.select_spectrum(spectrum.id, additive)

    def _on_canvas_hover(self, nm, value, *, order: int = 0) -> None:
        if nm is None:
            self._hover_var.set("")
            return
        x = f"{nm:.3f} eV" if self.controller.state.x_mode == XMode.EV else f"{nm:.2f} nm"
        unit = {1: " a.u./nm", 2: " a.u./nm²"}.get(order, "")
        self._hover_var.set(f"{x} · {value:.4g}{unit}")

    def _on_plot_drag_commit(self, tool: str, value: float, *, order: int = 0) -> None:
        self._plot_drag_committing = True
        try:
            self.controller.apply_drag_transform(tool, value, order=order)
        finally:
            self._plot_drag_committing = False

    def _on_range_selected(self, x1: float, x2: float) -> None:
        mode = self._measure_mode
        if mode is None:
            return
        if abs(float(x2) - float(x1)) < 1e-12:
            # 几乎没有拖动 → 视为单击，手动输入区间
            lo, hi = self.canvas.get_xlim()
            if lo > hi:
                lo, hi = hi, lo
            unit = "eV" if self.controller.state.x_mode == XMode.EV else "nm"
            value = dialogs.ask_range(
                self.root,
                self.theme,
                i18n.tr("积分面积", "Area") if mode == "area" else i18n.tr("半高全宽", "FWHM"),
                i18n.tr("下限（%s）", "Lower (%s)") % unit,
                i18n.tr("上限（%s）", "Upper (%s)") % unit,
                lo,
                hi,
            )
            if value is None:
                self._exit_tool()
                return
            x1, x2 = value
        self._exit_tool()
        if mode == "area":
            self.controller.measure_area(x1, x2, source="框选")
        else:
            self.controller.measure_fwhm(x1, x2, source="框选")

    def _show_canvas_menu(self, event, *, plot=None) -> None:
        """图表右键菜单，包含曲线数据、图片输出和视图操作。"""
        order = plot.derivative_order if plot is not None else None
        has_spectra = bool(self.controller.state.spectra)
        entries = [
            item(
                i18n.t("复制曲线数据到剪贴板"),
                lambda: self._copy_selected_curves(order=order),
                icon="copy",
            ),
            item(
                i18n.tr("保存当前视图图片…", "Save current view as image…"),
                lambda: self._save_figure(plot=plot),
                icon="download",
                enabled=has_spectra,
            ),
            item(
                i18n.tr("复制图片到剪贴板", "Copy image to clipboard"),
                lambda: self._copy_figure(plot=plot),
                icon="copy",
                enabled=has_spectra and os.name == "nt",
            ),
            sep(),
            check(
                i18n.t("显示定位竖线"),
                self._toggle_vline,
                checked=lambda: bool(self.controller.state.vline_visible),
            ),
            check(
                i18n.tr("原谱纵轴用对数坐标 (log10)", "Log scale for original Y (log10)"),
                self._toggle_y_log,
                checked=lambda: self.controller.state.y_log,
            ),
            check(
                i18n.t("显示网格线"),
                self._toggle_grid,
                checked=lambda: bool(self.controller.state.show_grid),
            ),
            check(
                i18n.t("显示图例"),
                self._toggle_legend,
                checked=lambda: bool(self._show_legend),
            ),
            check(
                i18n.t("标注数据目录"),
                self._toggle_data_dir,
                checked=lambda: bool(self._show_data_dir),
            ),
            sep(),
            item(
                i18n.t("调整坐标范围（横 + 纵）…"),
                lambda: self._ask_axis_range("both", plot=plot),
                icon="resize",
            ),
            item(i18n.t("只调纵轴范围…"), lambda: self._ask_axis_range("y", plot=plot)),
            item(i18n.t("只调横轴范围…"), lambda: self._ask_axis_range("x", plot=plot)),
            sep(),
            item(i18n.t("自动适配坐标范围"), self._autoscale, icon="fit"),
            sep(),
            item(i18n.t("鼠标拖动平移"), lambda: self._toggle_drag_tool("shift"), icon="drag"),
            item(i18n.t("鼠标拖动缩放"), lambda: self._toggle_drag_tool("scale"), icon="resize"),
        ]
        x_root = y_root = 0
        try:
            gui = getattr(event, "guiEvent", None)
            if gui is not None and hasattr(gui, "x_root"):
                x_root, y_root = int(gui.x_root), int(gui.y_root)
            else:
                x_root, y_root = self.root.winfo_pointerxy()
        except (tk.TclError, AttributeError):
            pass
        show_context_menu(self.root, self.theme, entries, x_root, y_root)

    # ================================================================ 工具
    def _set_tool(self, tool: Tool) -> None:
        self._tool = tool
        shared = tool in (Tool.DRAG_SHIFT, Tool.DRAG_SCALE, Tool.ZOOM_RANGE)
        for plot in self._visible_plots():
            plot_tool = tool if plot is self.canvas or shared else Tool.IDLE
            if plot.get_tool() != plot_tool:
                plot.cancel_interaction()
                plot.set_tool(plot_tool)

    def _exit_tool(self, quiet: bool = False) -> None:
        self._measure_mode = None
        self._pick_mode = None
        self._set_tool(Tool.IDLE)
        self._refresh_actions()
        if not quiet:
            self._set_status(i18n.tr("已退出工具。", "Tool exited."))

    def _mode_text(self) -> str:
        """当前工具/测量模式的一行说明，空串表示没有模式。"""
        if self._pick_mode == "baseline":
            return i18n.tr(
                "扣基线 · 点击曲线取基准波长 · Esc 取消",
                "Baseline · click the curve to pick the reference · Esc to cancel",
            )
        if self._measure_mode == "area":
            return i18n.tr(
                "积分 · 在原谱图上拖拽框选区间 · Esc 取消",
                "Area · drag a range on the original plot · Esc to cancel",
            )
        if self._measure_mode == "fwhm":
            return i18n.tr(
                "半高全宽 · 在原谱图上拖拽框选区间 · Esc 取消",
                "FWHM · drag a range on the original plot · Esc to cancel",
            )
        return {
            Tool.DRAG_SHIFT: i18n.tr(
                "拖动平移 · 按住曲线拖动，松开应用 · Esc 退出",
                "Drag shift · drag the curve, release to apply · Esc to exit",
            ),
            Tool.DRAG_SCALE: i18n.tr(
                "拖动缩放 · 按住曲线拖动 · Esc 退出",
                "Drag scale · drag the curve · Esc to exit",
            ),
            Tool.ZOOM_RANGE: i18n.tr(
                "框选缩放 · 拖出要看的范围 · Esc 退出",
                "Zoom box · drag out the range to view · Esc to exit",
            ),
        }.get(self._tool, "")

    def _refresh_mode_banner(self) -> None:
        banner = getattr(self, "_mode_banner", None)
        if banner is None:
            return
        text = self._mode_text()
        # 模式条左侧图标跟着当前工具/测量类型换（拖拽/框选/积分/半高/取波长）
        self._draw_mode_icon(self._mode_icon_name())
        try:
            if text:
                self._mode_label.configure(text=text)
                if not banner.winfo_manager():
                    # 覆盖在画布上沿的空白边距里，而不是占布局高度：
                    # 显示/隐藏模式条不会改变画布尺寸，也就不会触发重绘。
                    banner.place(in_=self.canvas, x=0, y=0, relwidth=1)
                    banner.lift()
            elif banner.winfo_manager():
                banner.place_forget()
        except tk.TclError:
            pass

    def _toggle_drag_tool(self, key: str) -> None:
        tool = Tool.DRAG_SHIFT if key == "shift" else Tool.DRAG_SCALE
        if self._tool == tool:
            self._exit_tool()
            return
        if not self.controller.state.spectra:
            self._toast.show(
                i18n.tr(
                    "请先打开光谱，再使用拖动工具。", "Open a spectrum before using drag tools."
                ),
                "warning",
            )
            return
        self._measure_mode = None
        self._pick_mode = None
        self._set_tool(tool)
        self._refresh_actions()
        if key == "shift":
            self._set_status(
                i18n.tr(
                    "拖动平移：按住曲线上下拖动，松开应用（Esc 退出）",
                    "Drag shift: drag the curve vertically, release to apply (Esc to exit)",
                )
            )
        else:
            self._set_status(
                i18n.tr(
                    "拖动缩放：按住曲线上下拖动，抓点跟着光标走（Esc 退出）",
                    "Drag scale: drag vertically; the grabbed point follows the cursor "
                    "(Esc to exit)",
                )
            )

    def _ensure_inspector_for_measure(self) -> None:
        """开始测量时自动展开检查器并切到「测量」页，结果出来就能看到。"""
        if not getattr(self, "_right_visible", False):
            try:
                self._add_right_pane()
            except tk.TclError:
                pass
        self._show_right_tab("measure")

    def _start_area_measure(self) -> None:
        if not self.controller.state.selected():
            self._toast.show(
                i18n.tr("请先选择要积分的光谱。", "Select spectra to integrate first."), "warning"
            )
            return
        self._measure_mode = "area"
        self._pick_mode = None
        self._set_tool(Tool.MEASURE_AREA)
        self._ensure_inspector_for_measure()
        self._refresh_actions()
        self._show_toast(
            i18n.tr(
                "已进入积分测量：在图上拖拽框选区间（单击=手动输入，Esc 取消）",
                "Area measurement: drag a range on the plot (single click = type it; Esc cancels)",
            ),
            "info",
        )
        self._set_status(
            i18n.tr(
                "请在图上拖拽框选积分区间（单击=手动输入，Esc 取消）",
                "Drag an integration range on the plot (single click = type it; Esc cancels)",
            )
        )

    def _start_fwhm_measure(self) -> None:
        if not self.controller.state.selected():
            self._toast.show(
                i18n.tr("请先选择要测量的光谱。", "Select spectra to measure first."), "warning"
            )
            return
        self._measure_mode = "fwhm"
        self._pick_mode = None
        self._set_tool(Tool.MEASURE_FWHM)
        self._ensure_inspector_for_measure()
        self._refresh_actions()
        self._show_toast(
            i18n.tr(
                "已进入半高全宽测量：框选区间后自动找区间内最高峰（Esc 取消）",
                "FWHM measurement: drag a range; the highest peak inside is used (Esc cancels)",
            ),
            "info",
        )
        self._set_status(
            i18n.tr(
                "请框选半高全宽区间：自动找区间内最高峰（单击=手动输入，Esc 取消）",
                "Drag the FWHM range: the highest peak inside is used "
                "(single click = type it; Esc cancels)",
            )
        )

    def _clear_marks(self) -> None:
        self.controller.clear_area_highlight()
        self.controller.clear_fwhm_marks()

    # ================================================================ 处理动作
    def _normalize(self) -> None:
        """按波长归一化：与扣基线一致，点按钮后在图上点一次取波长。

        以前直接用竖线位置，竖线没打开时点了没反应（用户反馈"和扣基线不一样、
        不生效"）；现在改成和扣基线相同的心智模型：点哪就把哪一点的值当成 1。
        """
        if not self.controller.state.selected():
            self._toast.show(
                i18n.tr("请先选择要归一化的光谱。", "Select spectra to normalize first."), "warning"
            )
            return
        self._pick_mode = "normalize"
        self._measure_mode = None
        self.controller.set_vline(None, visible=False)
        self._set_tool(Tool.PICK_WAVELENGTH)
        self._refresh_actions()
        self._set_status(
            i18n.tr(
                "请在图上点击归一化波长（该处数值将被归一为 1；Esc 取消）",
                "Click the normalization wavelength on the plot (its value becomes 1; Esc cancels)",
            )
        )

    def _baseline(self) -> None:
        """扣基线：点按钮后，在图上点一次选定基准波长（以该处值为基线）。

        以前直接吃竖线位置，但界面上看不到"基线在哪"，用户没法判断对不对；
        改成点图取波长后，点哪扣哪，同时把竖线挪过去做视觉反馈。
        """
        if not self.controller.state.selected():
            self._toast.show(
                i18n.tr(
                    "请先选择要扣基线的光谱。", "Select spectra for baseline correction first."
                ),
                "warning",
            )
            return
        self._pick_mode = "baseline"
        self._measure_mode = None
        self.controller.set_vline(None, visible=False)
        self._set_tool(Tool.PICK_WAVELENGTH)
        self._refresh_actions()
        self._set_status(
            i18n.tr(
                "请在图上点击基准波长（扣基线用；Esc 取消）",
                "Click the baseline wavelength on the plot (Esc cancels)",
            )
        )

    def _on_wavelength_picked(self, nm: float) -> None:
        """画布点图回调：按当前"取波长"用途执行对应处理。"""
        mode = getattr(self, "_pick_mode", None)
        self._pick_mode = None
        self._exit_tool(quiet=True)
        if mode == "baseline" and nm:
            self.controller.apply_baseline(float(nm))
            self.controller.set_vline(None, visible=False)
        elif mode == "normalize" and nm:
            self.controller.apply_normalize(float(nm))

    def _scale(self) -> None:
        value = dialogs.ask_float(
            self.root,
            self.theme,
            i18n.tr("按波长缩放", "Scale at wavelength"),
            i18n.tr(
                "输入缩放倍数（整体乘以该数值）：",
                "Enter the scale factor (multiply every value):",
            ),
            initial=self.controller.last_factor,
            allow_zero=False,
        )
        if value is None:
            return
        self.controller.apply_scale(value)

    def _offset(self) -> None:
        value = dialogs.ask_float(
            self.root,
            self.theme,
            i18n.tr("上下平移", "Shift vertically"),
            i18n.tr(
                "输入平移量（正数向上、负数向下，Y 轴单位）：",
                "Enter the shift (positive up, negative down; Y units):",
            ),
            initial=self.controller.last_offset,
        )
        if value is None:
            return
        self.controller.apply_offset(value)

    def _first_peak(self) -> None:
        self.controller.apply_first_peak()

    def _set_first_peak_method(self, method: str) -> None:
        from .sidebar import ProcessingPanel

        chosen = self.controller.set_first_peak_method(method)
        panel = getattr(self, "_processing", None)
        if panel is not None and hasattr(panel, "set_first_peak_method_label"):
            panel.set_first_peak_method_label(chosen)
        label = ProcessingPanel.first_peak_method_label(chosen)
        self._toast.show(
            i18n.tr("寻峰方式已切换并记住：%s", "Peak detection method saved: %s") % label,
            "info",
        )
        self._set_status(i18n.tr("第一激子峰寻峰方式：%s", "First-peak method: %s") % label)

    def _jump_fix(self) -> None:
        self.controller.apply_jump_fix()

    def _smooth(self) -> None:
        spectra = self.controller.selected_spectra()
        if not spectra:
            self._toast.show(
                i18n.tr("请先选择要平滑的光谱。", "Select spectra to smooth first."), "warning"
            )
            return
        self._exit_tool(quiet=True)
        result = dialogs.ask_smooth(
            self.root, self.theme, [(sp.name, sp.wl.size) for sp in spectra]
        )
        if result is not None:
            self.controller.apply_smooth(*result)

    def _differentiate(self) -> None:
        spectra = self.controller.selected_spectra()
        if not spectra:
            self._toast.show(
                i18n.tr("请先选择要微分的光谱。", "Select spectra to differentiate first."),
                "warning",
            )
            return
        self._exit_tool(quiet=True)
        result = dialogs.ask_derivative(self.root, self.theme, [(sp.name, sp.wl) for sp in spectra])
        if result is not None:
            self.controller.apply_derivative(*result)

    # ================================================================ 视图动作
    def _select_derivative_view(self, value: str) -> None:
        if self._tool in (Tool.DRAG_SHIFT, Tool.DRAG_SCALE):
            for plot in self._visible_plots():
                plot.cancel_interaction()
        else:
            self._exit_tool(quiet=True)
        if not self.controller.set_derivative_order(int(value)):
            self._derivative_seg.set(str(self.controller.state.display_order), notify=False)

    def _autoscale(self) -> None:
        self._fit_plots()
        self._set_status(
            i18n.tr(
                "坐标范围已自动适配（退出框选锁定）。",
                "Axis range auto-fitted (zoom lock released).",
            )
        )

    def _toggle_zoom_tool(self) -> None:
        """框选缩放：按钮点一下，再在图上拖出要看的范围。"""
        if self._tool == Tool.ZOOM_RANGE:
            self._exit_tool()
            return
        if not self.controller.state.spectra:
            self._toast.show(
                i18n.tr("请先打开光谱，再框选缩放。", "Open a spectrum before zooming."), "warning"
            )
            return
        self._measure_mode = None
        self._pick_mode = None
        self._set_tool(Tool.ZOOM_RANGE)
        self._refresh_actions()
        self._set_status(
            i18n.tr(
                "框选缩放：在图上拖出要看的范围（Esc 取消）",
                "Zoom box: drag out the range to view on the plot (Esc cancels)",
            )
        )

    def _on_zoom_selected(self, x0, x1, y0, y1, *, plot=None) -> None:
        self._exit_tool(quiet=True)
        plot = self.canvas if plot is None else plot
        plot.apply_zoom(x0, x1, y0, y1)
        self._set_status(
            i18n.tr(
                "已锁定显示范围；后续处理不会自动缩放，点「适配」恢复自动范围。",
                "Display range locked; later operations will not auto-scale. "
                "Click “Fit” to restore auto range.",
            )
        )

    def _toggle_x_mode(self) -> None:
        self.controller.toggle_x_mode()

    def _toggle_grid(self) -> None:
        self.controller.set_grid(not self.controller.state.show_grid)

    def _toggle_y_log(self) -> None:
        self.controller.toggle_y_log()

    def _toggle_legend(self) -> None:
        self._show_legend = not self._show_legend
        self.config.show_legend = self._show_legend
        for plot in self._visible_plots():
            plot.set_show_legend(self._show_legend)
        self._refresh_actions()

    def _toggle_data_dir(self) -> None:
        """图片右上角标注数据目录（多目录逐行显示）；导出图片时一并带上。"""
        self._show_data_dir = not self._show_data_dir
        self.config.show_data_dir = self._show_data_dir
        for plot in self._visible_plots():
            plot.set_show_data_dir(self._show_data_dir)
        self._refresh_actions()
        dirs = self.canvas.data_dirs() if self._show_data_dir else []
        if self._show_data_dir and not dirs:
            self._set_status(
                i18n.tr(
                    "已开启数据目录标注，但当前光谱没有文件路径信息。",
                    "Data folder annotation is on, but the current spectra carry no file path.",
                )
            )
            return
        self._set_status(
            i18n.tr(
                "已在图片右上角标注数据目录（导出图片时一并带上）",
                "Data folder shown at the top-right and included in exported images",
            )
            if self._show_data_dir
            else i18n.tr("已隐藏数据目录标注", "Data folder annotation hidden")
        )

    def _toggle_vline(self) -> None:
        self.controller.toggle_vline()

    def _ask_axis_range(self, which: str = "both", *, plot=None) -> None:
        if not self.controller.state.spectra:
            self._toast.show(
                i18n.tr(
                    "请先打开光谱，再调整坐标范围。",
                    "Open a spectrum before setting the axis range.",
                ),
                "warning",
            )
            return
        state = self.controller.state
        plot = self.canvas if plot is None else plot
        unit = "eV" if state.x_mode == XMode.EV else "nm"
        result = dialogs.ask_axis_range(
            self.root,
            self.theme,
            i18n.tr("调整坐标范围", "Set axis range"),
            plot.get_xlim(),
            plot.get_ylim(),
            which,
            x_unit=unit,
            y_log=state.y_log and not plot.derivative_order,
        )
        if not result:
            return
        if result.get("auto"):
            self._autoscale()
            return
        if result.get("xlim"):
            plot.set_xlim(*result["xlim"])
        if result.get("ylim"):
            plot.set_ylim(*result["ylim"])
        self._set_status(
            i18n.tr(
                "坐标范围：x %.4g ~ %.4g　y %.4g ~ %.4g",
                "Axis range: x %.4g ~ %.4g, y %.4g ~ %.4g",
            )
            % (plot.get_xlim() + plot.get_ylim())
        )

    def _toggle_right_panel(self) -> None:
        try:
            if self._right_visible:
                self._on_sash_moved()  # 收起前先记住当前分栏，重新展开时恢复
                self._paned.forget(self._right_card)
                self._right_visible = False
            else:
                self._add_right_pane()
        except tk.TclError:
            self._right_visible = not self._right_visible
        self.config.right_panel = self._right_visible
        # 菜单里的勾选状态改成展开时现取，_right_var 只在不走菜单的旧入口里存在
        right_var = getattr(self, "_right_var", None)
        if right_var is not None:
            right_var.set(self._right_visible)
        self._refresh_actions()

    # ================================================================ 文件动作
    def _initial_dir(self) -> str:
        last = (self.config.last_dir or "").strip()
        if last and os.path.isdir(last):
            return last
        return os.path.expanduser("~")

    def _remember_dir(self, path: str) -> None:
        if not path:
            return
        try:
            self.config.last_dir = os.path.dirname(os.path.abspath(path))
        except OSError:
            pass

    def _asksave(
        self, title: str, defaultextension: str, initialfile: str, filetypes
    ) -> str | None:
        path = filedialog.asksaveasfilename(
            parent=self.root,
            title=title,
            defaultextension=defaultextension,
            initialfile=initialfile,
            initialdir=self._initial_dir(),
            filetypes=filetypes,
        )
        if path:
            self._remember_dir(path)
        return path or None

    def _open_files(self) -> None:
        paths = filedialog.askopenfilenames(
            parent=self.root,
            title=i18n.tr("选择光谱文件（可多选）", "Select spectrum files (multiple allowed)"),
            initialdir=self._initial_dir(),
            filetypes=[
                (i18n.tr("光谱数据", "Spectrum data"), "*.txt *.csv *.xlsx *.xlsm"),
                (i18n.tr("文本文件", "Text files"), "*.txt"),
                (i18n.tr("CSV 文件", "CSV files"), "*.csv"),
                (i18n.tr("Excel 工作簿", "Excel workbooks"), "*.xlsx *.xlsm"),
                (i18n.tr("所有文件", "All files"), "*.*"),
            ],
        )
        if not paths:
            return
        self._remember_dir(paths[0])
        self._set_status(i18n.tr("正在读取 %d 个文件…", "Reading %d files…") % len(paths))
        try:
            self.controller.open_paths(paths, on_progress=self._on_load_progress)
        except Exception:  # 兜底：读取阶段不应把窗口打崩
            self._show_error(
                i18n.tr("读取失败", "Failed to read"),
                i18n.tr("无法读取所选文件。", "The selected files could not be read."),
                traceback.format_exc(),
            )
        self._set_status(i18n.tr("就绪", "Ready"))

    def _on_load_progress(self, done: int, total: int) -> None:
        self._set_status(
            i18n.tr("正在读取 %d / %d 个文件…", "Reading %d / %d files…") % (done, total)
        )
        try:
            self.root.update_idletasks()
        except tk.TclError:
            pass

    def _save_current(self) -> None:
        self._save_spectra(
            i18n.tr("另存为当前光谱", "Save current spectrum as"),
            int(self.controller.state.current() is not None),
            XMode.NM,
            self.controller.save_current,
        )

    def _save_all_separate(self) -> None:
        self._save_spectra(
            i18n.tr("另存为（每条光谱一个文件）", "Save as (one file per spectrum)"),
            len(self.controller.state.spectra),
            XMode.NM,
            self.controller.save_all_separate,
        )

    def _save_all_pairwise(self) -> None:
        self._save_spectra(
            i18n.tr("另存为（单文件多 X-Y 对）", "Save as (single file, multiple X-Y pairs)"),
            len(self.controller.state.spectra),
            self.controller.state.x_mode,
            self.controller.save_all_pairwise,
        )

    def _save_selected(self) -> None:
        self._save_spectra(
            i18n.t("导出所选曲线"),
            len(self.controller.selected_spectra()),
            self.controller.state.x_mode,
            self.controller.save_selected_pairwise,
        )

    def _save_spectra(self, title: str, count: int, x_mode: XMode, save) -> None:
        if not count:
            self._toast.show(i18n.tr("没有可导出的曲线。", "No curves to export."), "warning")
            return
        unit = "eV" if x_mode == XMode.EV else "nm"
        if self.controller.state.display_order:
            title = i18n.tr("原谱 · %s", "Original · %s") % title
        title = i18n.tr("%s · %d 条曲线 · 横轴 %s", "%s · %d curve(s) · X axis %s") % (
            title,
            count,
            unit,
        )
        path = self._asksave(
            title,
            ".txt",
            "spectrum.txt",
            [
                (i18n.tr("文本文件", "Text files"), "*.txt"),
                (i18n.tr("CSV 文件", "CSV files"), "*.csv"),
            ],
        )
        if path:
            self._write_data_file(path, save)

    def _write_data_file(self, path: str, save) -> None:
        try:
            save(path)
        except exporters.SourceOverwriteError as exc:
            self._show_error(
                i18n.tr("保存失败", "Save failed"),
                i18n.tr(
                    "不能覆盖光谱源文件，请另选保存路径。",
                    "Choose a path other than a spectrum source file.",
                ),
                str(exc),
            )
        except FileExistsError as exc:
            self._show_error(
                i18n.tr("保存失败", "Save failed"),
                i18n.tr(
                    "目标文件已存在，请改用另一个文件名前缀。",
                    "The output file already exists. Choose another filename prefix.",
                ),
                str(exc),
            )
        except OSError as exc:
            self._show_error(
                i18n.tr("保存失败", "Save failed"),
                i18n.tr("无法写入文件。", "The file could not be written."),
                str(exc),
            )

    def _save_figure(self, *, plot=None) -> None:
        if not self.controller.state.spectra:
            self._toast.show("当前没有已打开的光谱。", "warning")
            return
        path = self._asksave(
            i18n.tr("保存光谱图片", "Save figure"),
            ".png",
            "spectrum.png",
            [
                (i18n.tr("PNG 图片", "PNG image"), "*.png"),
                (i18n.tr("SVG 矢量图", "SVG vector"), "*.svg"),
                (i18n.tr("PDF 文档", "PDF document"), "*.pdf"),
                (i18n.tr("高分辨率 TIFF", "High-resolution TIFF"), "*.tif"),
            ],
        )
        if not path:
            return
        try:
            source = self._visible_plots()[-1] if plot is None else plot
            self.controller.export_figure(path, source.save_figure)
        except Exception:
            self._show_error(
                i18n.tr("保存失败", "Failed to save"),
                i18n.tr("图片保存失败。", "The figure could not be saved."),
                traceback.format_exc(),
            )

    def _copy_figure(self, *, plot=None) -> None:
        if not self.controller.state.spectra:
            self._toast.show(i18n.tr("当前没有已打开的光谱。", "No spectra are open."), "warning")
            return
        source = self._visible_plots()[-1] if plot is None else plot
        try:
            with BytesIO() as png:
                source.save_figure(png, image_format="png")
                copy_image_to_clipboard(self.root.winfo_id(), png)
        except Exception:
            self._show_error(
                i18n.tr("复制失败", "Failed to copy"),
                i18n.tr(
                    "无法将图片复制到剪贴板。", "The figure could not be copied to the clipboard."
                ),
                traceback.format_exc(),
            )
            return
        message = i18n.tr("已复制图片到剪贴板。", "Figure copied to the clipboard.")
        self._toast.show(message, "success")
        self._set_status(message)

    def _export_word(self) -> None:
        if not self.controller.state.spectra:
            self._toast.show("当前没有已打开的光谱。", "warning")
            return
        path = self._asksave(
            i18n.tr("保存 Word 报告", "Save Word report"),
            ".docx",
            "spectrum_report.docx",
            [(i18n.tr("Word 文档", "Word document"), "*.docx")],
        )
        if not path:
            return
        try:
            self.controller.export_word(path, self._visible_plots()[-1].save_figure)
        except ImportError:
            self._show_error(
                i18n.tr("缺少依赖", "Missing dependency"),
                i18n.tr(
                    "输出 Word 需要 python-docx 库。",
                    "Exporting Word requires the python-docx package.",
                ),
                "pip install python-docx",
            )
        except Exception:
            self._show_error(
                i18n.tr("保存失败", "Failed to save"),
                i18n.tr("Word 报告生成失败。", "The Word report could not be generated."),
                traceback.format_exc(),
            )

    def _export_log(self) -> None:
        if not self.controller.log.entries:
            self._toast.show("当前还没有任何日志记录。", "warning")
            return
        path = self._asksave(
            i18n.tr("导出处理日志", "Export processing log"),
            ".txt",
            i18n.tr("处理日志.txt", "processing_log.txt"),
            [
                (i18n.tr("文本日志", "Text log"), "*.txt"),
                (i18n.tr("JSON 日志", "JSON log"), "*.json"),
                (i18n.tr("CSV 表格", "CSV table"), "*.csv"),
            ],
        )
        if not path:
            return
        try:
            self.controller.export_log(path)
        except OSError as exc:
            self._show_error(
                i18n.tr("导出失败", "Export failed"),
                i18n.tr("无法写入日志文件。", "The log file could not be written."),
                str(exc),
            )

    def _export_repro(self) -> None:
        path = self._asksave(
            i18n.tr("保存复现脚本", "Save repro script"),
            ".py",
            i18n.tr("复现脚本.py", "repro_script.py"),
            [(i18n.tr("Python 脚本", "Python script"), "*.py")],
        )
        if not path:
            return
        try:
            self.controller.export_repro_script(path)
        except OSError as exc:
            self._show_error(
                i18n.tr("生成失败", "Generation failed"),
                i18n.tr("无法写入复现脚本。", "The repro script could not be written."),
                str(exc),
            )

    def _confirm_measurement_export(self, result: dict) -> bool:
        return not self.controller.measurement_is_stale(result) or dialogs.confirm(
            self.root,
            self.theme,
            i18n.tr("测量结果待重测", "Measurement results out of date"),
            i18n.tr(
                "曲线已变更。你可以返回测量页按原区间重测，或继续导出上次的结果。",
                "The curves have changed. Remeasure in the inspector or export the previous results.",
            ),
            confirm_text=i18n.tr("仍导出旧结果", "Export previous results"),
            danger=False,
        )

    def _export_area_csv(self) -> None:
        if not self.controller.last_areas:
            self._toast.show("还没有积分结果，请先做一次积分。", "warning")
            return
        if not self._confirm_measurement_export(self.controller.last_areas):
            return
        path = self._asksave(
            i18n.tr("导出积分面积结果", "Export area results"),
            ".csv",
            i18n.tr("积分面积.csv", "area_results.csv"),
            [
                (i18n.tr("CSV 表格", "CSV table"), "*.csv"),
                (i18n.tr("文本文件", "Text files"), "*.txt"),
            ],
        )
        if not path:
            return
        self._write_data_file(path, self.controller.export_area_csv)

    def _export_fwhm_csv(self) -> None:
        if not self.controller.last_fwhm:
            self._toast.show("还没有半高全宽结果，请先测量一次。", "warning")
            return
        if not self._confirm_measurement_export(self.controller.last_fwhm):
            return
        path = self._asksave(
            i18n.tr("导出半高全宽结果", "Export FWHM results"),
            ".csv",
            i18n.tr("半高全宽.csv", "fwhm_results.csv"),
            [
                (i18n.tr("CSV 表格", "CSV table"), "*.csv"),
                (i18n.tr("文本文件", "Text files"), "*.txt"),
            ],
        )
        if not path:
            return
        self._write_data_file(path, self.controller.export_fwhm_csv)

    # ================================================================ 编辑动作
    def _undo(self) -> None:
        self.controller.undo()

    def _redo(self) -> None:
        self.controller.redo()

    def _delete_selected(self) -> None:
        selected = self.controller.state.selected()
        if not selected:
            self._toast.show("请先在左侧选择要删除的光谱。", "warning")
            return
        if len(selected) == 1:
            message = (
                i18n.tr(
                    "确定删除「%s」？可用 Ctrl+Z 撤销。",
                    "Delete “%s”? You can undo it with Ctrl+Z.",
                )
                % selected[0].name
            )
        else:
            message = i18n.tr(
                "确定删除选中的 %d 条光谱？可用 Ctrl+Z 撤销。",
                "Delete the %d selected spectra? You can undo it with Ctrl+Z.",
            ) % len(selected)
        if dialogs.confirm(
            self.root,
            self.theme,
            i18n.tr("删除光谱", "Delete spectra"),
            message,
            confirm_text=i18n.tr("删除", "Delete"),
            danger=True,
        ):
            self.controller.remove_selected()

    def _clear_all(self) -> None:
        if not self.controller.state.spectra:
            return
        if dialogs.confirm(
            self.root,
            self.theme,
            i18n.tr("清空全部光谱", "Clear all spectra"),
            i18n.tr(
                "确定移除当前全部 %d 条光谱？此操作不可撤销。",
                "Remove all %d spectra? This cannot be undone.",
            )
            % len(self.controller.state.spectra),
            confirm_text=i18n.tr("清空", "Clear"),
            danger=True,
        ):
            self.controller.clear_all()

    # ================================================================ 日志/复现
    def _save_pipeline(self) -> None:
        path = self._asksave(
            i18n.tr("保存 Pipeline", "Save Pipeline"),
            ".json",
            "pipeline.json",
            [(i18n.tr("Pipeline 文件", "Pipeline file"), "*.json")],
        )
        if path:
            self._write_data_file(path, self.controller.export_pipeline)

    def _clear_pipeline(self) -> None:
        if dialogs.confirm(
            self.root,
            self.theme,
            i18n.tr("清除 Pipeline", "Clear Pipeline"),
            i18n.tr(
                "这会清除当前处理记录，保留图上的曲线。要记录新的可复现流程，请重新打开原始光谱。",
                "This clears the current processing record and keeps the plotted curves. "
                "Reopen the source spectra to record a new reproducible pipeline.",
            ),
            confirm_text=i18n.tr("清除", "Clear"),
        ):
            self.controller.clear_log()

    def _show_log(self) -> None:
        dialogs.show_text(
            self.root,
            self.theme,
            i18n.tr("处理日志", "Processing log"),
            self.controller.log_text(),
            subtitle=i18n.tr(
                "共 %d 步 —— 可按顺序复现整个处理过程",
                "%d steps — the whole process can be replayed in order",
            )
            % len(self.controller.log.entries),
        )

    def _copy_log(self) -> None:
        self._log_panel.copy_log(self.root)
        self._toast.show(i18n.tr("日志已复制到剪贴板。", "Log copied to the clipboard."))

    def _toggle_log_file(self) -> None:
        if not self._log_file_var.get():
            self.controller.log.auto_file = False
            self._set_status(
                i18n.tr(
                    "已停止实时写日志（内存记录仍保留）。",
                    "Live log writing stopped (in-memory log is kept).",
                )
            )
            return
        path = self._asksave(
            i18n.tr(
                "选择日志文件（之后每步都会实时追加）",
                "Choose a log file (appended live from now on)",
            ),
            ".txt",
            i18n.tr("处理日志.txt", "processing_log.txt"),
            [(i18n.tr("文本日志", "Text log"), "*.txt")],
        )
        if not path:
            self._log_file_var.set(False)
            return
        try:
            exporters.write_text(path, self.controller.log.text())
        except OSError as exc:
            self._log_file_var.set(False)
            self._show_error(
                i18n.tr("无法写入", "Cannot write"),
                i18n.tr("无法创建日志文件。", "The log file could not be created."),
                str(exc),
            )
            return
        self.controller.log.file_path = path
        self.controller.log.auto_file = True
        self._set_status(i18n.tr("日志实时记录中：%s", "Writing the log live: %s") % path)

    def _set_clipboard_text(self, text: str) -> None:
        """把文本放进剪贴板（Origin 回退路径 / 复制曲线数据用）。"""
        self.root.clipboard_clear()
        self.root.clipboard_append(text)

    def _copy_selected_curves(self, *, order: int | None = None) -> None:
        """复制选中曲线的 X-Y 数据到剪贴板（TAB 分隔，可直接粘进 Excel / Origin）。"""
        text = self.controller.curves_clipboard_text(order=order)
        if not text:
            self._toast.show(
                i18n.tr(
                    "请先打开并选中光谱，再复制曲线数据。",
                    "Open and select spectra before copying curve data.",
                ),
                "warning",
            )
            return
        self._set_clipboard_text(text)
        header = text.split("\n", 1)[0]
        n_curves = len(header.split("\t")) // 2
        rows = text.count("\n")
        self._toast.show(
            i18n.tr(
                "已复制 %d 条曲线的数据（%d 行）到剪贴板，可直接粘贴进 Excel / Origin。",
                "Copied %d curve(s) — %d rows — to the clipboard; paste into Excel / Origin.",
            )
            % (n_curves, rows)
        )
        self._set_status(i18n.tr("已复制曲线数据到剪贴板。", "Curve data copied to the clipboard."))

    def _import_to_origin(self) -> None:
        """把选中光谱导入 Origin；没装 originpro / Origin 没开时自动回退。"""
        result = self.controller.import_to_origin(clipboard=self._set_clipboard_text)
        if not result or not result.get("message"):
            return
        title = (
            i18n.tr("导入 Origin", "Import to Origin")
            if result.get("ok")
            else i18n.tr("导入 Origin（已回退）", "Import to Origin (fallback)")
        )
        dialogs.show_text(
            self.root,
            self.theme,
            title,
            result["message"],
            subtitle=i18n.tr(
                "每条光谱一对 X/Y 列，各自保留自己的横轴，不做统一插值",
                "One X/Y column pair per spectrum, each keeps its own axis; no resampling",
            ),
        )

    def _replay_log(self) -> None:
        path = filedialog.askopenfilename(
            parent=self.root,
            title=i18n.tr("选择处理日志文件", "Select a processing log"),
            initialdir=self._initial_dir(),
            filetypes=[
                (i18n.tr("处理日志", "Processing log"), "*.txt *.json"),
                (i18n.tr("所有文件", "All files"), "*.*"),
            ],
        )
        if not path:
            return
        self._remember_dir(path)
        try:
            report = self.controller.replay_log(path)
        except Exception:
            self._show_error(
                i18n.tr("复现失败", "Replay failed"),
                i18n.tr(
                    "读取日志或重放时出错。",
                    "An error occurred while reading or replaying the log.",
                ),
                traceback.format_exc(),
            )
            return
        self.controller._log_add("重放日志并校验", detail=path)
        dialogs.show_text(
            self.root,
            self.theme,
            i18n.tr("复现校验结果", "Replay validation"),
            report,
            subtitle=i18n.tr(
                "已按日志重放并写出 reproduced/ 文件；同时与自动生成的复现脚本逐点对拍",
                "Replayed the log and wrote reproduced/ files; also cross-checked against "
                "the generated repro script",
            ),
        )

    def _repro_from_log(self) -> None:
        src = filedialog.askopenfilename(
            parent=self.root,
            title=i18n.tr("选择处理日志文件", "Select a processing log"),
            initialdir=self._initial_dir(),
            filetypes=[
                (i18n.tr("处理日志", "Processing log"), "*.txt *.json"),
                (i18n.tr("所有文件", "All files"), "*.*"),
            ],
        )
        if not src:
            return
        out = self._asksave(
            i18n.tr("保存复现脚本", "Save repro script"),
            ".py",
            i18n.tr("复现脚本.py", "repro_script.py"),
            [(i18n.tr("Python 脚本", "Python script"), "*.py")],
        )
        if not out:
            return
        try:
            plan = self.controller.plan_from_log_file(src)
            script = build_repro_script(plan, source_note="历史日志：%s" % src)
            exporters.write_text(out, script)
        except Exception:
            self._show_error(
                i18n.tr("生成失败", "Generation failed"),
                i18n.tr(
                    "无法根据日志生成复现脚本。",
                    "The repro script could not be generated from the log.",
                ),
                traceback.format_exc(),
            )
            return
        self.controller._log_add("读取日志并生成复现脚本", detail=out)
        self._toast.show(i18n.tr("复现脚本已生成：%s", "Repro script generated: %s") % out)

    # ================================================================ 帮助/主题
    def _toggle_theme(self, name: str) -> None:
        if name == self.palette.name:
            return
        self.config.palette = name
        self.config.save_config()
        self._rebuild_ui(get_palette(name))

    def _toggle_theme_button(self) -> None:
        """应用栏主题按钮：在明暗两套主题之间来回切（与视图菜单里的单选项等价）。"""
        self._toggle_theme("dark" if self.palette.name == "light" else "light")

    def _toggle_language(self) -> None:
        """中英文切换：只换界面静态文案，不重建控件、不丢当前数据。"""
        target = "en" if i18n.get_language() == "zh" else "zh"
        i18n.apply_language(self.root, target)
        try:
            from .. import __version__

            self.root.title(
                "%s · v%s" % (i18n.tr("光谱处理工具", "Spectra Workbench"), __version__)
            )
        except tk.TclError:
            pass
        self.config.language = target
        # 记下"用户主动切过语言"，以后启动就按用户的选择来，不再回落到默认英文
        self.config.language_user_set = True
        self.config.save_config()
        self._spectrum_list.refresh_language()
        self._count_chip.set_text(i18n.count_text(len(self.controller.state.spectra)))
        # 自绘页签的文案在构造时固定，语言变了就原地重建这一条分段控件
        self._rebuild_right_tabs()
        # 动态内容（测量指标卡 / 日志按钮 / 历史提示 / 画布路径）按新语言重算一次
        self._update_path_text()
        self._refresh_measure()
        self._refresh_log()
        self._refresh_history()
        self._refresh_view_lock()
        self._refresh_actions()
        # 状态栏里的带参数消息是"当时那门语言"拼好的，切语言后不能原样留着
        try:
            current = self._status_var.get()
        except (AttributeError, tk.TclError):
            current = ""
        has_cjk = any("\u4e00" <= ch <= "\u9fff" for ch in current)
        if (target == "en" and has_cjk) or (target == "zh" and not has_cjk and current):
            self._set_status(
                i18n.tr("就绪 · 请打开光谱文件（Ctrl+O）", "Ready · Open a spectrum (Ctrl+O)")
            )
        self._toast.show("Language: English" if target == "en" else "语言：中文")
