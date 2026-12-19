"""画布交互 mixin：工具状态机、鼠标事件、命中测试、框选/拖动与状态文字。

交互只改画布状态，或通过 on_* 回调把动作交给 controller；不直接修改光谱数据。
用到的 _tool / _drag / _lines 等属性由 PlotCanvas.__init__ 统一初始化。
"""

from __future__ import annotations

import time
import tkinter as tk
from types import SimpleNamespace

import numpy as np
from matplotlib.colors import to_rgba
from matplotlib.patches import Rectangle

from ..core.model import XMode
from .canvas_style import CURSORS, Tool
from .i18n import tr


class InteractionMixin:
    """画布交互：工具状态机、鼠标事件、命中/框选/拖动与状态文字。

    事件按当前 Tool 分派，任意时刻只有一个工具生效；
    on_* 回调由 MainWindow 注入，这里只负责调用与状态栏文字。
    """

    # ================================================================ 工具
    def set_tool(self, tool) -> None:
        try:
            tool = Tool(tool)
        except ValueError:
            tool = Tool.IDLE
        if tool in (Tool.MEASURE_AREA, Tool.MEASURE_FWHM) and self._drag.get("tool"):
            self._cancel_drag()
        self._tool = tool
        self._set_cursor(CURSORS.get(tool, ""))
        if tool not in (Tool.MEASURE_AREA, Tool.MEASURE_FWHM, Tool.ZOOM_RANGE):
            self._hide_crosshair()
            self._hide_selection_rect()
        if tool != Tool.PICK_WAVELENGTH:
            self._hide_pick_dot()
        # 换工具只影响光标/动态图元，静态图形没变：用 blit 清掉残留，
        # 不整图重绘（否则进入测量/框选时会闪一下）。
        self._blit_dynamic()

    def get_tool(self) -> Tool:
        return self._tool

    def cancel_interaction(self) -> bool:
        """Esc 统一入口：取消拖动预览 / 框选；返回是否真的取消了什么。"""
        changed = False
        if self._drag.get("tool"):
            self._cancel_drag()
            changed = True
        if self._drag.get("selection"):
            self._drag.pop("selection", None)
            self._hide_selection_rect()
            self.canvas.draw_idle()
            changed = True
        if self._drag.get("zoom"):
            self._drag.pop("zoom", None)
            self._zoom_start = None
            self._hide_selection_rect()
            self._blit_dynamic()
            changed = True
        if self._drag.get("vline"):
            self._drag.pop("vline", None)
            changed = True
        self._hide_crosshair()
        if self._pick_dot is not None and self._pick_dot.get_visible():
            self._hide_pick_dot()
            changed = True
        return changed

    def _set_cursor(self, cursor: str) -> None:
        if cursor == self._cursor:
            return
        self._cursor = cursor
        try:
            self.canvas_widget.configure(cursor=cursor)
        except tk.TclError:
            pass

    # ================================================================ 事件
    def _emit(self, name: str, *args) -> None:
        cb = getattr(self, name, None)
        if cb is not None:
            try:
                cb(*args)
            except Exception:
                pass

    def _on_draw(self, event=None) -> None:
        """整图重绘后缓存两层背景：_bg（纯静态底图）与 _stable_bg（含选中线和 FWHM 标注）。

        TkAgg 在 Figure.draw() 结束时会自己 blit 一次，这里只把动态图元
        draw_artist 到缓冲区、不再重复 blit，避免一次重绘刷两遍整图。
        """
        if self._exporting:
            return
        try:
            self._bg = self.canvas.copy_from_bbox(self.fig.bbox)
        except (ValueError, RuntimeError, tk.TclError):
            self._bg = None
            self._stable_bg = None
            self._dynamic_drawn = False
            return
        if self._drag.get("tool"):
            self._stable_bg = None
            self._dynamic_drawn = self._paint_drag_frame()
        else:
            self._rebuild_stable_bg()
            self._dynamic_drawn = self._paint_ephemeral_frame()

    def _stable_overlay_artists(self) -> list:
        """拖动选框/十字线/竖线期间保持不变的动画叠加层（选中线 + FWHM 标注）。"""
        artists = list(self._sel_lines.values())
        artists.extend(self._fwhm_artists)
        return [a for a in artists if a is not None]

    def _ephemeral_artists(self) -> list:
        """高频变化的临时交互图元（选框 / 竖线 / 十字光标 / 吸附点）。"""
        return [
            a
            for a in (
                self._selection_rect,
                self._vline,
                self._xhair_v,
                self._xhair_h,
                self._vline_text,
                self._xhair_text,
                self._pick_dot,
            )
            if a is not None
        ]

    def _dragged_line_artists(self) -> list:
        """拖动曲线预览期间标成 animated 的基础曲线。"""
        return [line for line in self._lines.values() if line is not None and line.get_animated()]

    def _dynamic_artists(self) -> list:
        """兼容入口：按层级返回全部动画图元。"""
        artists = [self._selection_rect]
        artists.extend(self._dragged_line_artists())
        artists.extend(self._stable_overlay_artists())
        artists.extend((self._vline, self._xhair_v, self._xhair_h))
        artists.extend((self._vline_text, self._xhair_text, self._pick_dot))
        return [a for a in artists if a is not None]

    def _rebuild_stable_bg(self) -> None:
        """把选中高亮线与 FWHM 标注烘焙到 _stable_bg，避免交互时反复栅格化。"""
        if self._bg is None:
            self._stable_bg = None
            return
        stable = [a for a in self._stable_overlay_artists() if a.get_visible()]
        if not stable:
            self._stable_bg = self._bg
            return
        try:
            self.canvas.restore_region(self._bg)
            for artist in stable:
                try:
                    self.ax.draw_artist(artist)
                except (ValueError, RuntimeError):
                    continue
            self._stable_bg = self.canvas.copy_from_bbox(self.fig.bbox)
        except (ValueError, RuntimeError, tk.TclError):
            self._stable_bg = self._bg

    def _paint_ephemeral_frame(self) -> bool:
        """在 _stable_bg 之上仅绘制临时交互图元。"""
        if self._bg is None:
            return False
        if getattr(self, "_stable_bg", None) is None:
            self._rebuild_stable_bg()
        base = getattr(self, "_stable_bg", None) or self._bg
        artists = [a for a in self._ephemeral_artists() if a.get_visible()]
        try:
            self.canvas.restore_region(base)
            for artist in artists:
                try:
                    self.ax.draw_artist(artist)
                except (ValueError, RuntimeError):
                    continue
            return bool(artists)
        except (ValueError, RuntimeError, tk.TclError):
            self._bg = None
            self._stable_bg = None
            return False

    def _paint_drag_frame(self) -> bool:
        """拖动曲线预览帧：从纯静态 _bg 重绘被拖动曲线 + 标注 + 临时图元。"""
        if self._bg is None:
            return False
        artists = [a for a in self._dragged_line_artists() if a.get_visible()]
        artists.extend(a for a in self._fwhm_artists if a is not None and a.get_visible())
        artists.extend(a for a in self._ephemeral_artists() if a.get_visible())
        if not artists:
            return False
        try:
            self.canvas.restore_region(self._bg)
            for artist in artists:
                try:
                    self.ax.draw_artist(artist)
                except (ValueError, RuntimeError):
                    continue
            return True
        except (ValueError, RuntimeError, tk.TclError):
            self._bg = None
            self._stable_bg = None
            return False

    def _paint_dynamic(self) -> bool:
        """把当前帧动态图元画到 Agg 缓冲区；返回是否画了东西。"""
        if self._drag.get("tool"):
            return self._paint_drag_frame()
        return self._paint_ephemeral_frame()

    def _blit_bbox(self):
        """只有竖线顶部标签可能越出 ax.bbox 时才 blit 整个 fig.bbox。"""
        vline_text = getattr(self, "_vline_text", None)
        if vline_text is not None and vline_text.get_visible():
            return self.fig.bbox
        return self.fig.bbox

    def _blit_dynamic(self) -> None:
        if self._exporting:
            return
        if self._bg is None:
            self.canvas.draw_idle()
            return
        dragging = bool(self._drag.get("tool"))
        had_dynamic = bool(self._dynamic_drawn)
        has_dynamic = self._paint_drag_frame() if dragging else self._paint_ephemeral_frame()
        if self._bg is None:
            self.canvas.draw_idle()
            return
        if has_dynamic or had_dynamic:
            try:
                self.canvas.blit(self._blit_bbox())
                self._dynamic_drawn = has_dynamic
                self._last_blit_t = time.perf_counter()
            except (ValueError, RuntimeError, tk.TclError):
                self._bg = None
                self._stable_bg = None
                self.canvas.draw_idle()

    def _request_blit_dynamic(self) -> None:
        """按 ~60 FPS 合并高频鼠标移动触发的 blit 请求。"""
        if self._exporting:
            return
        if getattr(self, "_blit_job", None) is not None:
            return
        now = time.perf_counter()
        elapsed = now - float(getattr(self, "_last_blit_t", 0.0))
        if elapsed >= 0.016:
            try:
                self._blit_job = self.after_idle(self._flush_blit_dynamic)
            except tk.TclError:
                self._blit_dynamic()
        else:
            delay_ms = max(1, int((0.016 - elapsed) * 1000))
            try:
                self._blit_job = self.after(delay_ms, self._flush_blit_dynamic)
            except tk.TclError:
                self._blit_dynamic()

    def _flush_blit_dynamic(self) -> None:
        self._blit_job = None
        if self._exporting:
            return
        self._blit_dynamic()

    def _invalidate_bg(self) -> None:
        self._bg = None
        self._stable_bg = None

    def _on_canvas_tk_resize(self, event=None) -> None:
        """防抖版 TkAgg <Configure>：拖动边框/分栏期间不逐像素全量重绘。"""
        if self._exporting or event is None:
            return
        try:
            w, h = int(event.width), int(event.height)
        except (AttributeError, TypeError, ValueError):
            return
        if w <= 1 or h <= 1:
            return
        if (w, h) == getattr(self, "_last_canvas_px", None):
            return
        self._pending_resize = (w, h)
        job = getattr(self, "_resize_apply_job", None)
        if job is not None:
            try:
                self.after_cancel(job)
            except tk.TclError:
                pass
        try:
            self._resize_apply_job = self.after(60, self._flush_resize)
        except tk.TclError:
            self._flush_resize()

    def _flush_resize(self) -> None:
        self._resize_apply_job = None
        if self._exporting:
            return
        pending = getattr(self, "_pending_resize", None)
        if not pending:
            return
        self._pending_resize = None
        w, h = pending
        if (w, h) == getattr(self, "_last_canvas_px", None):
            return
        self._last_canvas_px = (w, h)
        if self._resize_job is not None:
            try:
                self.after_cancel(self._resize_job)
            except tk.TclError:
                pass
            self._resize_job = None
        orig = getattr(self, "_orig_canvas_resize", None)
        if orig is not None:
            try:
                orig(SimpleNamespace(width=w, height=h))
            except (ValueError, RuntimeError, tk.TclError):
                pass
        self._fit_margins()
        if self._target_width() != self._last_width:
            self._refresh_all_data()
        self._refresh_marks()
        self._invalidate_bg()
        self.canvas.draw_idle()

    def _on_resize(self, event=None) -> None:
        if self._exporting:
            return
        if self._resize_job is not None:
            try:
                self.after_cancel(self._resize_job)
            except tk.TclError:
                pass
        self._resize_job = self.after(60, self._after_resize)

    def _after_resize(self) -> None:
        self._resize_job = None
        if self._exporting:
            return
        if self._fit_margins():
            self._invalidate_bg()
            self.canvas.draw_idle()
        if self._target_width() != self._last_width:
            self._refresh_all_data()
            self._invalidate_bg()
            self.canvas.draw_idle()
        # 窗口尺寸本身不改 xlim/ylim，标注的数据坐标不会错位；这里仍补一次刷新，
        # 范围没变时 _refresh_marks 只做一次元组比较就返回，几乎零成本。
        self._refresh_marks()

    def _on_press(self, event) -> None:
        # 整个画布（含绘图区边缘）都可打开右键菜单。
        if event.button == 3:
            self._emit("on_context_menu", event)
            return
        if event.button == 1 and getattr(event, "dblclick", False):
            if self._handle_double_click(event):
                return
        if event.inaxes != self.ax or event.button != 1:
            return

        if self._tool in (Tool.MEASURE_AREA, Tool.MEASURE_FWHM):
            point = self._data_at(event)
            clamp = self._clamp_to_axes(event)
            if point is None or clamp is None:
                return
            self._start_selection(point[0], clamp[0])
            return

        if self._tool == Tool.PICK_WAVELENGTH:
            # 点一次图面取波长：交给 MainWindow 决定用这个波长做什么（扣基线）
            if event.xdata is None:
                return
            wl = self._display_to_wl(float(event.xdata))
            if np.isfinite(wl):
                # 吸附点：留一个小圆点，让用户看清刚才取的是哪个位置
                self._show_pick_dot(
                    float(event.xdata), float(event.ydata if event.ydata is not None else 0.0)
                )
                self._emit("on_wavelength_picked", float(wl))
            return

        if self._tool == Tool.ZOOM_RANGE:
            self._start_zoom(event)
            return

        if self._vline_hit(event) and event.xdata is not None:
            self._drag["vline"] = True
            self._vline_nm = self._display_to_wl(float(event.xdata))
            self._sync_vline()
            self._emit_status(self._vline_status_text())
            self._blit_dynamic()
            return

        if self._tool in (Tool.DRAG_SHIFT, Tool.DRAG_SCALE):
            hit = self._spectrum_at(event)
            if hit is None:
                self._emit(
                    "on_status",
                    tr(
                        "请把光标移到曲线上再按住拖动（Esc 退出）",
                        "Move the cursor onto a curve, then drag (Esc to cancel)",
                    ),
                )
                return
            if hit.id not in self._selected:
                self._emit("on_spectrum_clicked", hit, False)
            self._begin_drag(event, hit)
            return

        hit = self._spectrum_at(event)
        if hit is not None:
            additive = bool(event.key and ("control" in event.key or "shift" in event.key))
            self._emit("on_spectrum_clicked", hit, additive)

    def _on_motion(self, event) -> None:
        if self._drag.get("tool"):
            self._drag_to(event)
            return
        if self._drag.get("selection"):
            self._update_selection_rect(event)
            return
        if self._drag.get("zoom"):
            self._update_zoom(event)
            return
        if self._drag.get("vline"):
            if event.inaxes != self.ax or event.xdata is None:
                return
            self._vline_nm = self._display_to_wl(float(event.xdata))
            self._sync_vline()
            self._emit_status(self._vline_status_text())
            self._request_blit_dynamic()
            return
        if event.inaxes != self.ax or event.xdata is None or event.ydata is None:
            was_visible = self._xhair_v.get_visible()
            self._hide_crosshair()
            self._update_hover_cursor(event)
            if was_visible:
                self._emit("on_hover", None, None)
            return
        self._update_hover_cursor(event)
        now = time.perf_counter()
        if now - self._hover_t < 0.04:
            return
        self._hover_t = now
        self._show_crosshair(event)

    def _emit_view_changed(self) -> None:
        """视图锁定状态可能变化时通知 MainWindow（顶部「视图已锁定」提示）。"""
        if self.on_view_changed is not None:
            try:
                self.on_view_changed()
            except tk.TclError:
                pass

    def _on_scroll(self, event) -> None:
        """滚轮缩放：以光标为中心；Shift 只缩横轴（纵轴常是任意强度）。

        缩放即视为"用户手动定了视图"，与框选缩放一样锁住范围，
        后面改处理参数不会再自动适配；点「适配」或按 F 解锁。
        """
        if event.inaxes != self.ax or not self._spectra:
            return
        # 拖动进行中滚轮缩放：先按旧量程提交拖动，否则位移会按新量程换算
        self.commit_pending_drag()
        step = int(getattr(event, "step", 0) or 0)
        if step == 0:
            return
        x0, x1 = self.ax.get_xlim()
        if not (x1 > x0):
            return
        factor = 0.8 if step > 0 else 1.25
        cx = float(event.xdata) if event.xdata is not None else (x0 + x1) / 2.0
        nx0, nx1 = cx - (cx - x0) * factor, cx + (x1 - cx) * factor
        if not (nx1 > nx0):
            return
        self.ax.set_xlim(nx0, nx1)

        y0, y1 = self.ax.get_ylim()
        if "shift" not in (event.key or "") and y1 > y0:
            cy = float(event.ydata) if event.ydata is not None else (y0 + y1) / 2.0
            if self._y_log and y0 > 0 and y1 > 0 and cy > 0:
                l0, l1, lc = np.log(y0), np.log(y1), np.log(cy)
                ny0 = float(np.exp(lc - (lc - l0) * factor))
                ny1 = float(np.exp(lc + (l1 - lc) * factor))
            else:
                ny0 = cy - (cy - y0) * factor
                ny1 = cy + (y1 - cy) * factor
            if ny1 > ny0:
                self.ax.set_ylim(ny0, ny1)

        self._view_locked = True
        self._scrolling = True
        self._schedule_scroll_preview()
        self._schedule_scroll_settle()
        self._emit_status(
            tr(
                "滚轮缩放（Shift 只缩横轴）· 点「适配」恢复自动范围",
                "Scroll to zoom (Shift: x-axis only) · click Fit to restore auto range",
            )
        )

    def _schedule_scroll_preview(self) -> None:
        if getattr(self, "_scroll_preview_job", None) is not None:
            return
        try:
            self._scroll_preview_job = self.after_idle(self._flush_scroll_preview)
        except (tk.TclError, AttributeError):
            self._flush_scroll_preview()

    def _flush_scroll_preview(self) -> None:
        self._scroll_preview_job = None
        if self._exporting:
            return
        # 交互快路径：只重画坐标区内部底色和曲线并 blit(ax.bbox)，跳过昂贵的刻度文字布局
        if hasattr(self.canvas, "blit") and hasattr(self.ax, "patch"):
            try:
                self.ax.draw_artist(self.ax.patch)
                for line in self._lines.values():
                    if line.get_visible():
                        self.ax.draw_artist(line)
                for hi in self._sel_lines.values():
                    if hi.get_visible():
                        self.ax.draw_artist(hi)
                self.canvas.blit(self.ax.bbox)
                return
            except (ValueError, RuntimeError, tk.TclError, AttributeError):
                pass
        self._invalidate_bg()
        self.canvas.draw_idle()

    def _schedule_scroll_settle(self) -> None:
        job = getattr(self, "_scroll_settle_job", None)
        if job is not None:
            try:
                self.after_cancel(job)
            except (tk.TclError, AttributeError):
                pass
        try:
            self._scroll_settle_job = self.after(100, self._finish_scroll_zoom)
        except (tk.TclError, AttributeError):
            self._finish_scroll_zoom()

    def _finish_scroll_zoom(self) -> None:
        self._scroll_settle_job = None
        self._scrolling = False
        if self._exporting:
            return
        self._refresh_marks()
        self._invalidate_bg()
        self.canvas.draw_idle()
        self._emit_view_changed()

    def _on_release(self, event) -> None:
        if self._drag.get("tool"):
            self._finish_drag(event)
            return
        if self._drag.get("selection"):
            self._finish_selection(event)
            return
        if self._drag.get("zoom"):
            self._finish_zoom(event)
            return
        if self._drag.get("vline"):
            self._drag.pop("vline", None)
            if self._vline_nm is not None:
                self._emit("on_vline_moved", float(self._vline_nm))
            self._invalidate_bg()
            self.canvas.draw_idle()
            return

    # ---------------------------------------------------------- 双击/右键
    def _axis_hit(self, event, tol_px: float = 48.0):
        """鼠标是否落在坐标轴附近（刻度标签在框外，所以框外一圈也算）。"""
        if getattr(event, "x", None) is None or getattr(event, "y", None) is None:
            return None
        bb = self.ax.bbox
        near_y = (bb.x0 - tol_px) <= event.x <= (bb.x0 + 8) and (bb.y0 - tol_px) <= event.y <= (
            bb.y1 + 8
        )
        near_x = (bb.y0 - tol_px) <= event.y <= (bb.y0 + 8) and (bb.x0 - tol_px) <= event.x <= (
            bb.x1 + 8
        )
        if near_y and near_x:
            return "y" if abs(event.x - bb.x0) <= abs(event.y - bb.y0) else "x"
        if near_y:
            return "y"
        if near_x:
            return "x"
        return None

    def _handle_double_click(self, event) -> bool:
        if self._tool in (
            Tool.MEASURE_AREA,
            Tool.MEASURE_FWHM,
            Tool.ZOOM_RANGE,
            Tool.PICK_WAVELENGTH,
        ):
            return False
        which = self._axis_hit(event)
        if which is None:
            if event.inaxes != self.ax:
                return False
            if self._spectrum_at(event) is not None:
                return False
            which = "both"
        self._emit("on_double_click", which)
        return True

    def _spectrum_at(self, event, tol_px: float = 8.0):
        """按屏幕像素距离找光标附近最近的曲线（用抽稀后的显示点，够快）。"""
        if getattr(event, "x", None) is None or getattr(event, "y", None) is None:
            return None
        best, best_d = None, float(tol_px)
        for s in self._spectra:
            if not s.visible:
                continue
            line = self._lines.get(s.id)
            if line is None:
                continue
            x = line.get_xdata()
            y = line.get_ydata()
            if len(x) == 0:
                continue
            try:
                pts = self.ax.transData.transform(np.column_stack([x, y]))
            except (ValueError, TypeError):
                continue
            d = np.hypot(pts[:, 0] - event.x, pts[:, 1] - event.y)
            i = int(np.argmin(d))
            if float(d[i]) < best_d:
                best_d = float(d[i])
                best = s
        return best

    def _vline_hit(self, event, tol_px: float = 9.0) -> bool:
        if self._vline_nm is None or not self._vline.get_visible():
            return False
        if getattr(event, "x", None) is None:
            return False
        try:
            px = float(
                self.ax.get_xaxis_transform().transform((self._wl_to_display(self._vline_nm), 0.0))[
                    0
                ]
            )
        except (ValueError, TypeError):
            return False
        return abs(float(event.x) - px) <= tol_px

    # ---------------------------------------------------------- 十字光标
    def _show_crosshair(self, event) -> None:
        x, y = float(event.xdata), float(event.ydata)
        self._xhair_v.set_xdata([x, x])
        self._xhair_h.set_ydata([y, y])
        nm = self._display_to_wl(x)
        if self._x_mode == XMode.EV:
            text = "%.3f eV   %.4g" % (x, y)
        else:
            text = "%.2f nm   %.4g" % (x, y)
        try:
            self._xhair_text.set_position((x, y))
            self._xhair_text.set_text(text)
        except (ValueError, TypeError):
            return
        for artist in (self._xhair_v, self._xhair_h, self._xhair_text):
            artist.set_visible(True)
        self._blit_dynamic()
        self._emit("on_hover", float(nm), float(y))

    def _hide_crosshair(self) -> None:
        changed = False
        for artist in (self._xhair_v, self._xhair_h, self._xhair_text):
            if artist.get_visible():
                artist.set_visible(False)
                changed = True
        if changed and self._bg is not None:
            self._blit_dynamic()

    def _update_hover_cursor(self, event) -> None:
        if self._tool in (
            Tool.MEASURE_AREA,
            Tool.MEASURE_FWHM,
            Tool.ZOOM_RANGE,
            Tool.PICK_WAVELENGTH,
        ):
            self._set_cursor("crosshair")
            return
        if self._tool in (Tool.DRAG_SHIFT, Tool.DRAG_SCALE):
            self._set_cursor("sb_v_double_arrow")
            return
        want = "sb_h_double_arrow" if self._vline_hit(event) else ""
        self._set_cursor(want)

    # ---------------------------------------------------------- 坐标换算
    def _clamp_to_axes(self, event):
        """鼠标像素坐标夹到坐标区 bbox 内，返回 (px, py)；定位不到时返回 None。

        鼠标拖到坐标区外时 Tk 仍会继续派发 motion（按下时有隐式 grab），
        但 matplotlib 给的 xdata/ydata 会变成 None；框选/测量全靠这两个值的话
        一出图就卡住。这里统一用像素坐标先夹到 bbox，再由调用方反算数据坐标。
        """
        x, y = getattr(event, "x", None), getattr(event, "y", None)
        if x is None or y is None:
            return None
        try:
            bb = self.ax.bbox
            return (
                min(max(float(x), bb.x0), bb.x1),
                min(max(float(y), bb.y0), bb.y1),
            )
        except (AttributeError, TypeError, ValueError):
            return None

    def _data_at(self, event):
        """鼠标位置 → 数据坐标 (x, y)：像素先夹到坐标区内再反算，拖出图也有效。"""
        point = self._clamp_to_axes(event)
        if point is None:
            return None
        try:
            gx, gy = self.ax.transData.inverted().transform(point)
        except (AttributeError, TypeError, ValueError):
            return None
        gx, gy = float(gx), float(gy)
        if not (np.isfinite(gx) and np.isfinite(gy)):
            return None
        return gx, gy

    # ---------------------------------------------------------- 框选区间
    def _selection_patch(self, x0: float, y0: float, w: float, h: float) -> Rectangle:
        """框选/缩放矩形：accent 虚线边 + 10% 填充（颜色全部来自主题令牌）。"""
        p = self.palette
        rect = Rectangle(
            (x0, y0),
            w,
            h,
            facecolor=to_rgba(p.accent, 0.10),
            edgecolor=p.accent,
            linewidth=1.0,
            linestyle=(0, (4, 3)),
            zorder=1.5,
            animated=True,
        )
        self.ax.add_patch(rect)
        return rect

    def _start_selection(self, x0: float, x0_px: float) -> None:
        y0, y1 = self.ax.get_ylim()
        rect = self._selection_patch(x0, y0, 0.0, y1 - y0)
        self._selection_rect = rect
        self._selection_x0 = x0
        self._selection_x0_px = x0_px
        self._drag["selection"] = True
        # 选框是 animated 图元，直接 blit 出来即可，不必整图重绘。
        self._blit_dynamic()

    def _update_selection_rect(self, event) -> None:
        if self._selection_rect is None:
            return
        point = self._data_at(event)
        if point is None:
            return
        x0 = self._selection_x0
        x1 = point[0]
        lo, hi = (x0, x1) if x0 <= x1 else (x1, x0)
        y0, y1 = self.ax.get_ylim()
        self._selection_rect.set_bounds(lo, y0, max(hi - lo, 1e-12), y1 - y0)
        self._emit_status(
            tr(
                "框选区间 %.4g ~ %.4g",
                "Select range %.4g ~ %.4g",
            )
            % (lo, hi)
        )
        self._request_blit_dynamic()

    def _finish_selection(self, event) -> None:
        self._drag.pop("selection", None)
        x0 = self._selection_x0
        x0_px = self._selection_x0_px
        point = self._data_at(event)
        clamp = self._clamp_to_axes(event)
        x1 = point[0] if point is not None else x0
        px = clamp[0] if clamp is not None else float(x0_px or 0.0)
        clicked = abs(px - float(x0_px or 0.0)) <= 3.0
        self._hide_selection_rect()
        # 先把选框所在区域恢复成背景；测量标注随后只需要一次整图重绘。
        self._blit_dynamic()
        if x0 is None:
            return
        lo, hi = (x0, x1) if x0 <= x1 else (x1, x0)
        if clicked:
            # 几乎没有拖动 → 视为单击，由 controller 打开手动输入
            self._emit("on_range_selected", lo, lo)
        else:
            self._emit("on_range_selected", lo, hi)

    def _hide_selection_rect(self) -> None:
        if self._selection_rect is not None:
            try:
                self._selection_rect.remove()
            except (ValueError, AttributeError):
                pass
            self._selection_rect = None
        self._selection_x0 = None
        self._selection_x0_px = None

    # ---------------------------------------------------------- 框选缩放
    def _start_zoom(self, event) -> None:
        """按下：记录起点，先画一个零大小的选框。

        起点同样走像素夹取：贴边按下时 xdata/ydata 偶尔为 None，统一换算更稳。
        """
        point = self._data_at(event)
        clamp = self._clamp_to_axes(event)
        if point is None or clamp is None:
            return
        x0, y0 = point
        rect = self._selection_patch(x0, y0, 0.0, 0.0)
        self._selection_rect = rect
        self._zoom_start = {"x": x0, "y": y0, "px": clamp[0], "py": clamp[1]}
        self._drag["zoom"] = True
        self._blit_dynamic()

    def _update_zoom(self, event) -> None:
        rect = self._selection_rect
        start = self._zoom_start
        if rect is None or start is None:
            return
        point = self._data_at(event)
        if point is None:
            return
        x0, y0 = start["x"], start["y"]
        x1, y1 = point
        rect.set_bounds(min(x0, x1), min(y0, y1), abs(x1 - x0), abs(y1 - y0))
        self._emit_status(
            tr(
                "框选范围 %.4g ~ %.4g",
                "Zoom range %.4g ~ %.4g",
            )
            % (min(x0, x1), max(x0, x1))
        )
        self._request_blit_dynamic()

    def _finish_zoom(self, event) -> None:
        """松开：横向拖 → 只看该 x 区间；斜着拖 → 连 y 一起收紧。"""
        self._drag.pop("zoom", None)
        start = self._zoom_start
        self._zoom_start = None
        self._hide_selection_rect()
        self._blit_dynamic()
        if start is None:
            return
        point = self._data_at(event)
        clamp = self._clamp_to_axes(event)
        if point is None or clamp is None:
            return
        x0, x1 = sorted((start["x"], point[0]))
        if x1 - x0 <= 0:
            return
        y0 = y1 = None
        # 用夹取后的像素 y 判断"是否真的竖着拖了"，拖出坐标区也能按边界处理
        if abs(clamp[1] - start["py"]) >= 8.0:
            y0, y1 = sorted((start["y"], point[1]))
        self._emit("on_zoom_selected", x0, x1, y0, y1)

    # ---------------------------------------------------------- 拖动曲线
    def _begin_drag(self, event, hit) -> None:
        """按住曲线拖动：记录抓点与原始数据，把参与拖动的线标成动画图元。"""
        moved = [
            s
            for s in self._spectra
            if s.id in self._selected and (not self.derivative_order or s.derivatives is not None)
        ]
        if not moved:
            moved = [hit]
        tool = self._tool
        try:
            inv = self.ax.transData.inverted()
            gx, gy = inv.transform((event.x, event.y))
        except (ValueError, TypeError):
            gx, gy = float(event.xdata or 0.0), float(event.ydata or 0.0)
        orig = {}
        orig_dec = {}
        for s in moved:
            data = self._full.get(s.id)
            if data is not None:
                orig[s.id] = np.array(data[1], dtype=float, copy=True)
            dec = self._dec.get(s.id)
            if dec is not None:
                orig_dec[s.id] = np.array(dec[1], dtype=float, copy=True)
        self._drag = {
            "tool": tool,
            "grab": (float(gx), float(gy)),
            "grab_px": (float(event.x), float(event.y)),
            "moved": [s.id for s in moved if s.id in self._lines],
            "orig": orig,
            "orig_dec": orig_dec,
            "value": 1.0 if tool == Tool.DRAG_SCALE else 0.0,
        }
        for sid in self._drag["moved"]:
            line = self._lines.get(sid)
            if line is not None:
                line.set_animated(True)
            # 拖动预览期间隐藏高亮叠加线：它还是旧数据，会和拖动结果错位
            hi = self._sel_lines.get(sid)
            if hi is not None:
                hi.set_visible(False)
        self._cancel_queued_draw()  # 立即重建背景，别再补一次排队重绘
        self._invalidate_bg()
        self.canvas.draw()  # 重建"不含动画曲线"的背景缓存
        self._emit_status(
            tr(
                "正在拖动 %d 条曲线（松开鼠标应用，Esc 取消）",
                "Dragging %d curve(s) — release to apply, Esc to cancel",
            )
            % len(moved)
        )

    def _drag_to(self, event) -> None:
        if getattr(event, "x", None) is None or getattr(event, "y", None) is None:
            return
        try:
            inv = self.ax.transData.inverted()
            y_now = float(inv.transform((event.x, event.y))[1])
        except (ValueError, TypeError):
            return
        is_scale = self._drag.get("tool") == Tool.DRAG_SCALE
        grab_y = float(self._drag.get("grab", (0.0, 0.0))[1])
        grab_px_y = float(self._drag.get("grab_px", (0.0, 0.0))[1])
        if is_scale:
            if abs(grab_y) > 1e-12:
                value = y_now / grab_y
            else:
                # 抓点就在 0 附近：改用像素指数映射（向上拖变大，100px 约 ×2）
                value = 2.0 ** ((float(event.y) - grab_px_y) / 100.0)
            value = min(max(value, 0.002), 500.0)
        else:
            value = y_now - grab_y
        self._drag["value"] = value

        orig_dec_map = self._drag.get("orig_dec", {})
        for sid in self._drag.get("moved", []):
            line = self._lines.get(sid)
            dec_y = orig_dec_map.get(sid)
            if line is None or dec_y is None:
                continue
            try:
                if is_scale:
                    line.set_ydata(dec_y * value)
                else:
                    line.set_ydata(dec_y + value)
            except (ValueError, TypeError):
                continue
        if is_scale:
            self._emit_status(
                tr(
                    "缩放 ×%.4g（松开鼠标应用，Esc 取消）",
                    "Scale ×%.4g — release to apply, Esc to cancel",
                )
                % value
            )
        else:
            self._emit_status(
                tr(
                    "上下平移 %+.4g（松开鼠标应用，Esc 取消）",
                    "Shift %+.4g — release to apply, Esc to cancel",
                )
                % value
            )
        self._request_blit_dynamic()

    def _finish_drag(self, event=None) -> None:
        drag = self._drag or {}
        tool = drag.get("tool")
        value = float(drag.get("value", 0.0))
        moved = list(drag.get("moved", []))
        for sid in moved:
            line = self._lines.get(sid)
            if line is not None:
                try:
                    line.set_animated(False)
                except (ValueError, AttributeError):
                    pass
        self._drag = {}
        # 先把预览还原，等 controller 应用命令后统一刷新（避免双重叠加）
        for sid in moved:
            line = self._lines.get(sid)
            dec = self._dec.get(sid)
            if line is not None and dec is not None:
                try:
                    line.set_data(*dec)
                except (ValueError, TypeError):
                    pass
        # 高亮叠加线恢复显示并同步数据
        self.set_selected(self._selected, redraw=False)
        y0, y1 = self.ax.get_ylim()
        span = abs(y1 - y0) or 1.0
        tiny = (
            (abs(value - 1.0) < 0.002) if tool == Tool.DRAG_SCALE else (abs(value) < 0.002 * span)
        )
        if not moved or tiny:
            self._invalidate_bg()
            self.canvas.draw_idle()
            return
        name = "scale" if tool == Tool.DRAG_SCALE else "shift"
        self._emit("on_drag_commit", name, float(value))
        self._invalidate_bg()
        self.canvas.draw_idle()

    def _cancel_drag(self) -> None:
        drag = self._drag or {}
        for sid in drag.get("moved", []):
            line = self._lines.get(sid)
            dec = self._dec.get(sid)
            if line is None:
                continue
            try:
                if dec is not None:
                    line.set_data(*dec)
                line.set_animated(False)
            except (ValueError, TypeError):
                pass
        self._drag = {}
        self.set_selected(self._selected, redraw=False)
        self._invalidate_bg()
        self.canvas.draw_idle()

    # ---------------------------------------------------------- 吸附点 / 销毁
    def _show_pick_dot(self, x: float, y: float) -> None:
        """在取到的坐标上留一个 accent 小圆点（animated，blit 局部刷新）。"""
        dot = self._pick_dot
        if dot is None:
            return
        try:
            dot.set_data([float(x)], [float(y)])
            dot.set_visible(True)
        except (ValueError, TypeError):
            return
        self._blit_dynamic()

    def _hide_pick_dot(self) -> None:
        dot = self._pick_dot
        if dot is None:
            return
        try:
            if not dot.get_visible():
                return
            dot.set_visible(False)
        except (ValueError, AttributeError):
            return
        self._blit_dynamic()

    def _on_destroy(self, event=None) -> None:
        """控件销毁时取消所有定时任务，避免回调打到已销毁的窗口上。"""
        if event is not None and getattr(event, "widget", self) is not self:
            return
        for attr in (
            "_lang_job",
            "_blit_job",
            "_resize_job",
            "_resize_apply_job",
            "_scroll_preview_job",
            "_scroll_settle_job",
            "_draw_job",
        ):
            job = getattr(self, attr, None)
            if job is not None:
                setattr(self, attr, None)
                try:
                    self.after_cancel(job)
                except tk.TclError:
                    pass

    # ---------------------------------------------------------- 状态文字
    def _emit_status(self, text: str) -> None:
        now = time.perf_counter()
        if now - self._status_t < 0.08:
            return
        self._status_t = now
        self._emit("on_status", text)

    def _vline_status_text(self) -> str:
        if self._vline_nm is None:
            return ""
        color_sid = None
        for sid in self._selected:
            if sid in self._by_id:
                color_sid = sid
                break
        if color_sid is None:
            for s in self._spectra:
                if s.visible:
                    color_sid = s.id
                    break
        if self._x_mode == XMode.EV:
            head = tr(
                "竖线 @ %.3f eV",
                "Guide line @ %.3f eV",
            ) % self._wl_to_display(self._vline_nm)
        else:
            head = (
                tr(
                    "竖线 @ %.2f nm",
                    "Guide line @ %.2f nm",
                )
                % self._vline_nm
            )
        if color_sid is not None:
            try:
                val = self._by_id[color_sid].value_at(self._vline_nm)
                return "%s   %.4g" % (head, val)
            except (ValueError, TypeError):
                pass
        return head
