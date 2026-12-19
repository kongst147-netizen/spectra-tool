"""画布渲染 mixin：图元、数据、视图、标注、缩放与导出。

只操作 self.fig / self.ax / self.canvas 等画布状态，不处理鼠标事件；
用到的 _lines / _full / _dec 等属性由 PlotCanvas.__init__ 统一初始化。
"""

from __future__ import annotations

import os
import tkinter as tk
from typing import TYPE_CHECKING, BinaryIO

import numpy as np
from matplotlib import ticker as mticker
from matplotlib.colors import to_rgba
from matplotlib.transforms import Bbox

from ..core.model import XMode
from .canvas_style import (
    AREA_ALPHA,
    AXIS_LABEL_SIZE,
    CURVE_DIM_ALPHA,
    CURVE_SELECTED_WIDTH,
    CURVE_WIDTH,
    DATA_DIR_SIZE,
    DISPLAY_POINT_BUDGET,
    EMPTY_BASELINE_ALPHA,
    EMPTY_GHOST_ALPHA,
    EXPORT_FIGSIZE,
    EXPORT_PAD_INCHES,
    FWHM_HALF_SPAN_RATIO,
    FWHM_LABEL_SIZE,
    GRID_MAJOR_ALPHA,
    GRID_MAJOR_LW,
    GRID_MINOR_ALPHA,
    GRID_MINOR_LW,
    LEGEND_SIZE,
    SPINE_WIDTH,
    TICK_LABEL_SIZE,
    TICK_LEN,
    TICK_WIDTH,
    VLINE_DASH,
    VLINE_LABEL_SIZE,
    VLINE_WIDTH,
    _configure_matplotlib,
    _fmt_width,
    _get_field,
    decimate,
)
from .colors import resolve_spectrum_colors
from .i18n import get_language, tr

if TYPE_CHECKING:
    from .theme import ThemeContext


class RenderMixin:
    """画布渲染：图元、数据、视图、标注、缩放与导出。

    只操作 self.fig / self.ax / self.canvas 等画布状态，不处理鼠标事件；
    _lines / _full / _dec 等属性由 PlotCanvas.__init__ 统一初始化。
    """

    def _queue_draw(self, *_args, **_kwargs) -> None:
        """合并同一轮事件里的重绘请求，避免连续整图重绘造成闪烁。"""
        if self._exporting or self._draw_job is not None:
            return
        if self._in_draw_loop:
            self._draw_again = True
            return
        try:
            self._draw_job = self.after_idle(self._flush_draw)
        except tk.TclError:
            self._draw_job = None

    def _cancel_queued_draw(self) -> None:
        job = self._draw_job
        self._draw_job = None
        if job is None:
            return
        try:
            self.after_cancel(job)
        except tk.TclError:
            pass

    def _flush_draw(self) -> None:
        self._draw_job = None
        if self._exporting:
            return
        self._in_draw_loop = True
        try:
            self.canvas.draw()
        except (tk.TclError, RuntimeError, ValueError):
            pass
        finally:
            self._in_draw_loop = False
            if self._draw_again:
                self._draw_again = False
                self._queue_draw()

    # ================================================================ 图元
    def _build_overlay_artists(self) -> None:
        """创建一次动态图元，之后只改属性/坐标，不再重复创建。

        定位竖线用 accent 虚线 + 顶部圆角小标签；十字光标用 text_subtle 细虚线；
        取波长时留一个 accent 小圆点（吸附点）。全部是 animated 图元，走 blit。
        """
        p = self.palette
        ax = self.ax
        self._vline = ax.axvline(
            0.0,
            color=p.accent,
            linestyle=VLINE_DASH,
            linewidth=VLINE_WIDTH,
            animated=True,
            visible=False,
            zorder=8,
        )
        self._vline_text = ax.text(
            0.0,
            1.012,
            "",
            transform=ax.get_xaxis_transform(),
            ha="center",
            va="bottom",
            color=p.on_accent,
            fontsize=VLINE_LABEL_SIZE,
            animated=True,
            visible=False,
            clip_on=False,
            zorder=9,
            bbox=dict(boxstyle="round,pad=0.3", fc=p.accent, ec=p.accent),
        )
        self._xhair_v = ax.axvline(
            0.0,
            color=p.text_subtle,
            linewidth=0.6,
            linestyle=(0, (3, 3)),
            alpha=0.6,
            animated=True,
            visible=False,
            zorder=7,
        )
        self._xhair_h = ax.axhline(
            0.0,
            color=p.text_subtle,
            linewidth=0.6,
            linestyle=(0, (3, 3)),
            alpha=0.6,
            animated=True,
            visible=False,
            zorder=7,
        )
        self._xhair_text = ax.text(
            0.0,
            0.0,
            "",
            transform=ax.transData,
            ha="left",
            va="bottom",
            fontsize=8.5,
            color=p.text,
            animated=True,
            visible=False,
            clip_on=False,
            zorder=10,
            bbox=dict(boxstyle="round,pad=0.28", fc=p.overlay_bg, ec=p.border, alpha=0.95),
        )
        # 取波长/拖动竖线时的吸附点：小圆点 + 画布底色的描边，压在任何曲线上都能看清
        (self._pick_dot,) = ax.plot(
            [],
            [],
            marker="o",
            markersize=5.5,
            color=p.accent,
            markeredgecolor=p.canvas_bg,
            markeredgewidth=0.9,
            linestyle="none",
            animated=True,
            visible=False,
            zorder=9,
        )

    def _apply_static_colors(self) -> None:
        """换主题时刷新那些不是"按行/按列"生成的静态图元颜色。"""
        p = self.palette
        self.configure(bg=p.surface)
        self.canvas_widget.configure(bg=p.surface)
        self.fig.set_facecolor(p.canvas_bg)
        self._vline.set_color(p.accent)
        self._vline_text.set_color(p.on_accent)
        bbox_patch = self._vline_text.get_bbox_patch()
        if bbox_patch is not None:
            bbox_patch.set_facecolor(p.accent)
            bbox_patch.set_edgecolor(p.accent)
        for artist in (self._xhair_v, self._xhair_h):
            artist.set_color(p.text_subtle)
        self._xhair_text.set_color(p.text)
        bbox_patch = self._xhair_text.get_bbox_patch()
        if bbox_patch is not None:
            bbox_patch.set_facecolor(p.overlay_bg)
            bbox_patch.set_edgecolor(p.border)
        if self._pick_dot is not None:
            self._pick_dot.set_color(p.accent)
            self._pick_dot.set_markeredgecolor(p.canvas_bg)
        if self._selection_rect is not None:
            self._selection_rect.set_facecolor(to_rgba(p.accent, AREA_ALPHA))
            self._selection_rect.set_edgecolor(p.accent)
        self._style_empty_state()
        self._restyle_axes()
        self._update_legend()

    def update_theme(self, theme: ThemeContext) -> None:
        """主题切换：只重配颜色/字体，不重建曲线与数据。"""
        self.theme = theme
        self.palette = theme.palette
        _configure_matplotlib(theme)
        self._apply_static_colors()
        # 曲线颜色也随主题换（暗色用提亮版 series）；自定义色保持不变；图例是克隆图元，需重建
        colors = resolve_spectrum_colors(self._spectra, self.palette.series)
        for s in self._spectra:
            color = colors.get(s.id, self.palette.accent)
            if self._colors.get(s.id) == color:
                continue
            line = self._lines.get(s.id)
            if line is not None:
                line.set_color(color)
            sel_line = self._sel_lines.get(s.id)
            if sel_line is not None:
                sel_line.set_color(color)
            self._colors[s.id] = color
        if self._legend is not None:
            self._update_legend()
        self._update_data_dir_label(force=True)
        self._fit_margins()
        self._invalidate_bg()
        self.canvas.draw_idle()

    # ================================================================ 数据
    def set_spectra(
        self, spectra, selected_ids=None, revision: int | None = None, *, derivative_order: int = 0
    ) -> None:
        """把当前光谱集合画出来：新增建线、删除移除、数据变了 set_data。"""
        spectra = list(spectra or [])
        new_ids = [s.id for s in spectra]
        old_ids = [s.id for s in self._spectra]
        names_changed = [s.name for s in spectra] != [s.name for s in self._spectra]
        visibility_changed = [bool(s.visible) for s in spectra] != [
            bool(s.visible) for s in self._spectra
        ]
        structural = (new_ids != old_ids) or names_changed or visibility_changed
        order_changed = derivative_order != self.derivative_order
        self.derivative_order = derivative_order

        # 1) 删除已不存在的曲线及其缓存
        keep = set(new_ids)
        for sid in [k for k in self._lines if k not in keep]:
            line = self._lines.pop(sid, None)
            if line is not None:
                try:
                    line.remove()
                except (ValueError, AttributeError):
                    pass
            for cache in (self._full, self._dec, self._dec_idx, self._signature, self._colors):
                cache.pop(sid, None)

        width = self._target_width()
        redraw_all = width != self._last_width
        colors = resolve_spectrum_colors(spectra, self.palette.series)

        for s in spectra:
            color = colors.get(s.id, self.palette.accent)
            line = self._lines.get(s.id)
            sig = self._signature_of(s, revision)
            if line is None:
                x, y = self._display_xy(s)
                dx, dy, idx = self._decimate(x, y, width)
                (line,) = self.ax.plot(
                    dx,
                    dy,
                    color=color,
                    linewidth=CURVE_WIDTH,
                    alpha=CURVE_DIM_ALPHA if self._dimmed else 1.0,
                    solid_capstyle="butt",
                    solid_joinstyle="miter",
                    zorder=2.0,
                    label=s.name,
                )
                self._lines[s.id] = line
                self._full[s.id] = (x, y)
                self._dec[s.id] = (dx, dy)
                self._dec_idx[s.id] = idx
                self._signature[s.id] = sig
            elif redraw_all or sig != self._signature.get(s.id):
                x, y = self._display_xy(s)
                dx, dy, idx = self._decimate(x, y, width)
                line.set_data(dx, dy)
                self._full[s.id] = (x, y)
                self._dec[s.id] = (dx, dy)
                self._dec_idx[s.id] = idx
                self._signature[s.id] = sig

            if self._colors.get(s.id) != color:
                line.set_color(color)
                self._colors[s.id] = color
            line.set_label(s.name)
            visible = bool(s.visible) and (not derivative_order or s.derivatives is not None)
            structural = structural or line.get_visible() != visible
            line.set_visible(visible)

        self._last_width = width
        self._last_revision = revision
        self._spectra = spectra
        self._by_id = {s.id: s for s in spectra}

        if structural:
            self._update_legend()
        if order_changed:
            self._restyle_axes()
        # 目录标注随光谱集合/可见性变化；行数变了要重算上边距，避免压住坐标区
        had_text = getattr(self, "_dir_text_cache", "")
        self._update_data_dir_label()
        if getattr(self, "_dir_text_cache", "") != had_text:
            self._fit_margins()
        self._update_placeholder()
        self.set_selected(self._selected if selected_ids is None else selected_ids, redraw=False)
        if self._vline_nm is not None and not any(s.visible for s in spectra):
            self._sync_vline()
        self._invalidate_bg()
        self.canvas.draw_idle()

    def refresh_colors(self) -> None:
        """只刷新曲线/选中叠加线/图例颜色，不重算数据、不改坐标范围。"""
        colors = resolve_spectrum_colors(self._spectra, self.palette.series)
        for spectrum in self._spectra:
            color = colors.get(spectrum.id, self.palette.accent)
            line = self._lines.get(spectrum.id)
            if line is not None:
                try:
                    line.set_color(color)
                except (ValueError, AttributeError):
                    pass
            selected_line = self._sel_lines.get(spectrum.id)
            if selected_line is not None:
                try:
                    selected_line.set_color(color)
                except (ValueError, AttributeError):
                    pass
            self._colors[spectrum.id] = color
        if self._legend is not None:
            self._update_legend()
        self._invalidate_bg()
        self.canvas.draw_idle()

    def set_selected(self, selected_ids, redraw: bool = True) -> None:
        """选中高亮：额外画一条"叠加线"，用 blit 局部刷新，不整图重绘。

        为什么不直接改原线样式再重绘：整图重绘要重画坐标轴/刻度/文字，100 条光谱
        时几百毫秒；而高亮只影响被选中的那几条线，用 animated 叠加线 + blit
        每次只要十几毫秒。基础线永远保持固定的"未选中"样式，避免两套状态不一致。

        唯一需要整图重绘的情形是"选中集合从空变非空 / 从非空变空"：这时所有基础线
        要在 1.0 与 0.35 透明度之间整体切换（基础线不是动画图元，blit 覆盖不到），
        只发生在选第一条 / 取消最后一条时，之后任选选都是局部刷新。
        """
        ids = set(selected_ids or ())
        changed = ids != self._selected
        dim_changed = bool(ids) != bool(self._selected)
        self._selected = ids
        self._dimmed = bool(ids)
        # 1) 取消选中的：移除叠加线
        for sid in [k for k in self._sel_lines if k not in ids]:
            line = self._sel_lines.pop(sid)
            try:
                line.remove()
            except (ValueError, AttributeError):
                pass
        # 2) 选中的：新建叠加线，或同步已有叠加线的数据/颜色/可见性
        created = False
        for sid in ids:
            base = self._lines.get(sid)
            dec = self._dec.get(sid)
            if base is None or dec is None:
                continue
            hi = self._sel_lines.get(sid)
            if hi is None:
                try:
                    (hi,) = self.ax.plot(
                        dec[0],
                        dec[1],
                        color=base.get_color(),
                        linewidth=CURVE_SELECTED_WIDTH,
                        alpha=1.0,
                        solid_capstyle="butt",
                        solid_joinstyle="miter",
                        zorder=3.5,
                        animated=True,
                        label="_nolegend_",
                    )
                except (ValueError, TypeError):
                    continue
                self._sel_lines[sid] = hi
                created = True
            else:
                hi.set_data(dec[0], dec[1])
                hi.set_color(base.get_color())
            try:
                hi.set_visible(bool(base.get_visible()))
            except AttributeError:
                pass
        # 3) 基础线统一"未选中"样式（高亮全部由叠加线负责）；
        #    透明度只在"有选中集合 / 无选中集合"之间切换，便于一眼看清层次
        base_alpha = CURVE_DIM_ALPHA if self._dimmed else 1.0
        for line in self._lines.values():
            try:
                line.set_linewidth(CURVE_WIDTH)
                line.set_alpha(base_alpha)
                line.set_zorder(2.0)
            except AttributeError:
                pass
        if not redraw:
            return
        if dim_changed:
            # 基础线不是动画图元：整体透明度变了只能整图重绘一次
            self._invalidate_bg()
            self.canvas.draw_idle()
            return
        if not changed and not created:
            return
        if self._bg is not None:
            rebuild = getattr(self, "_rebuild_stable_bg", None)
            if rebuild is not None:
                rebuild()
            self._blit_dynamic()
        else:
            self._invalidate_bg()
            self.canvas.draw_idle()

    def set_view(
        self, x_mode, y_log: bool, show_grid: bool, vline_nm: float | None, *, fit_x: bool = True
    ) -> None:
        """视图状态（横轴单位/对数纵轴/网格/竖线位置）变化后增量刷新。"""
        mode = self._as_mode(x_mode)
        mode_changed = str(mode) != str(self._x_mode)
        y_changed = bool(y_log) != self._y_log
        grid_changed = bool(show_grid) != self._show_grid
        self._x_mode = mode
        self._y_log = bool(y_log)
        self._show_grid = bool(show_grid)
        self._vline_nm = None if vline_nm is None else float(vline_nm)

        if mode_changed:
            self._refresh_all_data()
        if mode_changed or y_changed or grid_changed:
            self._restyle_axes()
        self._sync_vline()
        if mode_changed or y_changed:
            # 换横轴单位 / 切对数轴后数据量级完全变了，必须重算范围，
            # 否则会像 v1 早期那样出现"标签是 eV、坐标还是 nm"的错位（v1 在这里也 autoscale）
            self.autoscale(y_only=not fit_x)
        self._invalidate_bg()
        self.canvas.draw_idle()

    def set_show_legend(self, show: bool) -> None:
        self._show_legend = bool(show)
        self._update_legend()
        self._invalidate_bg()
        self.canvas.draw_idle()

    def set_x_labels(self, show: bool) -> None:
        if show != self._show_x_labels:
            self._show_x_labels = show
            self._restyle_axes()
            self._fit_margins()
            self._invalidate_bg()
            self.canvas.draw_idle()

    def set_show_data_dir(self, show: bool) -> None:
        """显示/隐藏"图片右上角的数据目录"标注；导出图片时会一并带上。"""
        self._show_data_dir = bool(show)
        self._update_data_dir_label(force=True)
        if self._fit_margins():
            self._invalidate_bg()
        self.canvas.draw_idle()

    def data_dirs(self) -> list[str]:
        """当前显示中的光谱所在目录（去重）；供界面状态提示复用。"""
        return self._data_dirs()

    def _data_dirs(self) -> list[str]:
        """当前显示中的光谱涉及的目录（去重、保持出现顺序）。

        同一目录的多条光谱只占一行；不同目录各占一行——用户要求"都显示出来"。
        隐藏（不可见）的光谱不参与，避免标注了图上根本没有的目录。
        """
        dirs: list[str] = []
        seen: set[str] = set()
        for spectrum in getattr(self, "_spectra", []):
            if not getattr(spectrum, "visible", True):
                continue
            if getattr(self, "derivative_order", 0) and spectrum.derivatives is None:
                continue
            path = str(getattr(spectrum, "path", "") or "").strip()
            if not path:
                continue
            folder = os.path.dirname(path) or path
            if folder in seen:
                continue
            seen.add(folder)
            dirs.append(folder)
        return dirs

    def _update_data_dir_label(self, force: bool = False) -> None:
        """维护右上角的目录标注（figure 级文本）。

        为什么用 figure 坐标：用户要的是"图片右上角"，而且 figure 级文本会被
        fig.savefig 一起写进导出的 PNG/PDF/SVG，不需要在导出路径里额外复制一份。
        多个目录时一行一个；文字用 text_subtle + 画布同色半透明底，避免压住曲线。
        """
        text = "\n".join(self._data_dirs()) if getattr(self, "_show_data_dir", False) else ""
        if not force and text == getattr(self, "_dir_text_cache", ""):
            return
        self._dir_text_cache = text
        if getattr(self, "_dir_label", None) is not None:
            try:
                self._dir_label.remove()
            except (ValueError, AttributeError):
                pass
            self._dir_label = None
        if not text:
            return
        p = self.palette
        try:
            self._dir_label = self.fig.text(
                0.995,
                0.995,
                text,
                ha="right",
                va="top",
                fontsize=DATA_DIR_SIZE,
                color=p.text_subtle,
                multialignment="right",
                linespacing=1.3,
                zorder=9,
                bbox={
                    "boxstyle": "round,pad=0.25",
                    "facecolor": p.canvas_bg,
                    "edgecolor": "none",
                    "alpha": 0.82,
                },
            )
        except (ValueError, TypeError):
            self._dir_label = None

    @staticmethod
    def _as_mode(x_mode) -> XMode:
        if isinstance(x_mode, XMode):
            return x_mode
        return XMode.EV if str(x_mode).lower().endswith("ev") else XMode.NM

    def _display_xy(self, s):
        """取当前横轴模式的显示数组（core 负责 eV 换算/排序）。"""
        if self.derivative_order:
            return s.display_xy(self._x_mode, self.derivative_order)
        try:
            x, y = s.display_xy(self._x_mode)
        except (AttributeError, ValueError):
            x, y = s.wl, s.values
        x = np.asarray(x, dtype=float)
        y = np.asarray(y, dtype=float)
        n = min(x.size, y.size)
        return x[:n], y[:n]

    def _signature_of(self, s, revision) -> tuple:
        """轻量数据指纹：数组对象身份 + 端点 + revision（命令执行后递增）。"""
        v = s.values
        w = s.wl
        return (
            revision,
            id(v),
            v.size,
            float(v[0]) if v.size else 0.0,
            float(v[-1]) if v.size else 0.0,
            w.size,
            float(w[0]) if w.size else 0.0,
            float(w[-1]) if w.size else 0.0,
            str(self._x_mode),
            self.derivative_order,
            bool(s.visible),
            s.name,
        )

    def _refresh_all_data(self) -> None:
        width = self._target_width()
        for sid, line in self._lines.items():
            s = self._by_id.get(sid)
            if s is None:
                continue
            x, y = self._display_xy(s)
            dx, dy, idx = self._decimate(x, y, width)
            line.set_data(dx, dy)
            self._full[sid] = (x, y)
            self._dec[sid] = (dx, dy)
            self._dec_idx[sid] = idx
        self._last_width = width
        # 叠加高亮线跟着新的抽稀数组走（切 nm/eV 后位置才对）
        self.set_selected(self._selected, redraw=False)
        # 标注位置按 nm 存储，重绘时由 set_marks 重新换算，这里无需处理

    def _target_width(self) -> int:
        """抽稀目标点数 ~ 2 倍画布像素宽；光谱多时再按总显示点数预算压一档。

        单条 2×像素宽是"保峰形"的合适值（每桶留 min/max，峰不会被抹平）。
        但 100 条 × 8000 点全按这个值抽会到十几万显示点，整图重绘明显变慢；
        按总预算封顶后单条压缩率略大，但极值仍在，肉眼几乎无差别。
        """
        try:
            width = int(self.ax.bbox.width)
        except (AttributeError, ValueError):
            width = 0
        if width < 120:
            width = 1400
        target = max(200, min(2 * width, 4000))
        n_visible = sum(1 for s in self._spectra if s.visible)
        if n_visible > 1:
            target = min(target, max(300, DISPLAY_POINT_BUDGET // (2 * n_visible)))
        return max(200, target)

    @staticmethod
    def _decimate(x: np.ndarray, y: np.ndarray, target: int):
        """min-max 分桶抽稀，额外返回原始索引（拖动预览按索引取全量 y）。"""
        return decimate(x, y, target, with_index=True)

    # ================================================================ 视图
    def _fit_margins(self) -> bool:
        """按画布像素尺寸自适应子图留白（修高 DPI / 窄窗口下轴标签被裁）。

        原来固定 left=0.11：550px 宽画布只留 60px，y 轴标签 + 刻度标签放不下，
        "Abs (a.u.)" 的左边会被画布边缘裁掉（实测 label.x0 < 0）。这里按像素
        需求（随 DPI 缩放）算比例并夹在安全区间；返回是否真的改了。
        """
        try:
            width = float(self.fig.bbox.width)
            height = float(self.fig.bbox.height)
        except (AttributeError, ValueError):
            return False
        if width < 80 or height < 80:
            return False
        scale = max(1.0, float(getattr(self.theme, "scale", 1.0)))
        # 留白只要放得下"刻度标签 + 轴标签"：像素需求固定，按画布尺寸折算成比例；
        # 上下限保证窄窗口不裁字、宽窗口不浪费一整圈空白（曲线尽量占满画布）。
        left = min(0.24, max(0.072, 70.0 * scale / width))
        bottom = (
            min(0.30, max(0.092, 54.0 * scale / height))
            if getattr(self, "_show_x_labels", True)
            else max(0.04, 12.0 * scale / height)
        )
        right, top = 0.985, 0.965
        # 右上角目录标注要占几行就往下让出几行的高度（多目录时不让字压到曲线上）
        if getattr(self, "_show_data_dir", False):
            extra_lines = max(0, len(self._data_dirs()) - 1)
            top -= min(0.20, 0.026 * extra_lines)
        current = self.fig.subplotpars
        if (
            abs(current.left - left) < 1e-3
            and abs(current.bottom - bottom) < 1e-3
            and abs(current.right - right) < 1e-3
            and abs(current.top - top) < 1e-3
        ):
            return False
        try:
            self.fig.subplots_adjust(left=left, right=right, bottom=bottom, top=top)
        except (ValueError, TypeError):
            return False
        return True

    def _restyle_axes(self) -> None:
        """经典科研风格：只留左/下 spine、刻度朝外、短线，可选主/次网格。

        空状态（还没有光谱）时把刻度标签和轴标签收起来，只留极淡的左/下轴线，
        让"幽灵光谱 + 引导文字"成为视觉中心。
        """
        p = self.palette
        ax = self.ax
        empty = not self._spectra
        ax.set_facecolor(p.canvas_bg)
        for name, spine in ax.spines.items():
            spine.set_visible(name in ("left", "bottom"))
            spine.set_color(p.border if empty else p.axis)
            spine.set_linewidth(0.9 if empty else SPINE_WIDTH)
        ax.set_axisbelow(True)  # 网格永远在曲线下方
        try:
            ax.set_yscale("log" if self._y_log else "linear")
        except ValueError:
            ax.set_yscale("linear")

        for axis in (ax.xaxis, ax.yaxis):
            if not self._show_grid:
                # 网格关闭时次刻度不可见（length=0），用 NullLocator 免除每次 draw 里的无效布局/绘制
                axis.set_minor_locator(mticker.NullLocator())
            elif self._y_log and axis is ax.yaxis:
                axis.set_minor_locator(mticker.LogLocator(base=10.0, subs=(2, 3, 4, 5, 6, 7, 8, 9)))
            else:
                axis.set_minor_locator(mticker.AutoMinorLocator(5))
            axis.set_minor_formatter(mticker.NullFormatter())

        if empty:
            # 空画布：刻度与轴标签全部隐去（留白也不浪费在无意义的 0~1 刻度上）
            ax.tick_params(axis="both", which="both", length=0, width=0, colors=p.border)
            ax.tick_params(axis="x", labelbottom=False, labeltop=False)
            ax.tick_params(axis="y", labelleft=False, labelright=False)
            ax.set_xlabel("")
            ax.set_ylabel("")
        else:
            ax.tick_params(
                axis="both",
                which="major",
                direction="out",
                length=TICK_LEN,
                width=TICK_WIDTH,
                colors=p.axis,
                labelcolor=p.text_muted,
                labelsize=TICK_LABEL_SIZE,
                pad=3,
            )
            show_x = getattr(self, "_show_x_labels", True)
            ax.tick_params(axis="x", top=False, bottom=True, labeltop=False, labelbottom=show_x)
            ax.tick_params(axis="y", right=False, left=True, labelright=False, labelleft=True)
            ax.tick_params(
                axis="both",
                which="minor",
                direction="out",
                length=TICK_LEN * 0.5 if self._show_grid else 0.0,
                width=TICK_WIDTH * 0.9,
                colors=p.axis,
                top=False,
                bottom=True,
                left=True,
                right=False,
            )
            xlabel, ylabel = self._axis_label_texts()
            ax.set_xlabel(
                xlabel if show_x else "", fontsize=AXIS_LABEL_SIZE, color=p.text, labelpad=6
            )
            ax.set_ylabel(ylabel, fontsize=AXIS_LABEL_SIZE, color=p.text, labelpad=6)

        if self._show_grid:
            ax.grid(
                True,
                which="major",
                axis="both",
                linestyle="-",
                linewidth=GRID_MAJOR_LW,
                color=p.grid,
                alpha=GRID_MAJOR_ALPHA,
            )
            ax.grid(
                True,
                which="minor",
                axis="both",
                linestyle="-",
                linewidth=GRID_MINOR_LW,
                color=p.grid_minor,
                alpha=GRID_MINOR_ALPHA,
            )
        else:
            ax.grid(False, which="major")
            ax.grid(False, which="minor")
        if self._legend is not None:
            for text in self._legend.get_texts():
                text.set_color(p.text)

    def _axis_label_texts(self) -> tuple[str, str]:
        """横/纵轴标签：中英文随语言切换，横轴文案随 nm/eV 切换。"""
        if self._x_mode == XMode.EV:
            xlabel = tr("能量 (eV)", "Energy (eV)")
        else:
            xlabel = tr("波长 (nm)", "Wavelength (nm)")
        if self.derivative_order == 1:
            return xlabel, "dI/dλ (a.u./nm)"
        if self.derivative_order == 2:
            return xlabel, "d²I/dλ² (a.u./nm²)"
        return xlabel, tr("吸光度 (a.u.)", "Abs (a.u.)")

    def _update_legend(self) -> None:
        """图例只跟随结构变化（新增/删除/改名/可见性），选中状态不重建。

        条目顺序按光谱列表顺序（而不是 Line2D 的创建顺序），保证与左栏列表一致；
        默认关，打开时是一张 1px 描边的圆角小卡片，不挡曲线。
        """
        if self._legend is not None:
            try:
                self._legend.remove()
            except (ValueError, AttributeError):
                pass
            self._legend = None
        if not self._show_legend:
            return
        handles = [
            self._lines[s.id]
            for s in self._spectra
            if s.id in self._lines and self._lines[s.id].get_visible()
        ]
        if not handles:
            return
        p = self.palette
        try:
            self._legend = self.ax.legend(
                handles=handles,
                labels=[h.get_label() for h in handles],
                fontsize=LEGEND_SIZE,
                loc="best",
                frameon=True,
                fancybox=True,
                framealpha=0.95,
                facecolor=p.overlay_bg,
                edgecolor=p.border,
                borderpad=0.5,
                labelspacing=0.4,
                handlelength=1.6,
                handletextpad=0.6,
                borderaxespad=0.6,
                labelcolor=p.text,
            )
        except (ValueError, TypeError):
            self._legend = None
        if self._legend is not None:
            try:
                self._legend.set_zorder(12)
            except AttributeError:
                pass

    # ================================================================ 空状态
    def _build_empty_state(self) -> None:
        """空画布：两条极淡的"幽灵光谱" + 虚线基线 + 居中引导文字。

        没有数据时坐标轴只作示意（不显示刻度/轴标签），这里用 0~1 的归一化坐标
        画一个典型吸收谱轮廓，透明度压到 0.12：既能说明"这里将来会是曲线"，
        又不会抢走居中说明文字的注意力。
        """
        p = self.palette
        ax = self.ax
        xs = np.linspace(0.0, 1.0, 600)
        profile = (
            0.62 * np.exp(-0.5 * ((xs - 0.30) / 0.026) ** 2)
            + 0.30 * np.exp(-0.5 * ((xs - 0.43) / 0.030) ** 2)
            + 0.12 * np.exp(-0.5 * ((xs - 0.58) / 0.045) ** 2)
        )
        baseline = 0.13 + 0.06 * xs
        self._ghost_lines: list = []
        for scale in (1.0, 0.82):
            (ghost,) = ax.plot(
                xs,
                baseline + scale * profile,
                color=p.text_subtle,
                alpha=EMPTY_GHOST_ALPHA,
                linewidth=2.2,
                solid_capstyle="round",
                zorder=1.1,
            )
            self._ghost_lines.append(ghost)
            self._empty_artists.append(ghost)
        self._empty_baseline = ax.axhline(
            float(baseline[0]),
            color=p.text_subtle,
            alpha=EMPTY_BASELINE_ALPHA,
            linewidth=0.8,
            linestyle=(0, (4, 4)),
            zorder=1.0,
        )
        self._empty_artists.append(self._empty_baseline)
        # 三行文案：标题 12pt / 说明 9.5pt / 操作提示 8.5pt（都居中叠在坐标区里）
        self._empty_title = ax.text(
            0.5,
            0.60,
            "",
            transform=ax.transAxes,
            ha="center",
            va="center",
            fontsize=12,
            color=p.text_muted,
            zorder=3,
            clip_on=False,
        )
        self._empty_hint = ax.text(
            0.5,
            0.525,
            "",
            transform=ax.transAxes,
            ha="center",
            va="center",
            fontsize=9.5,
            color=p.text_subtle,
            zorder=3,
            clip_on=False,
        )
        self._empty_help = ax.text(
            0.5,
            0.445,
            "",
            transform=ax.transAxes,
            ha="center",
            va="center",
            fontsize=8.5,
            color=p.text_subtle,
            zorder=3,
            clip_on=False,
        )
        self._empty_artists.extend((self._empty_title, self._empty_hint, self._empty_help))

    def _style_empty_state(self) -> None:
        """换主题时刷新空状态图元颜色（幽灵曲线 / 虚线基线 / 三行文字）。"""
        p = self.palette
        for line in getattr(self, "_ghost_lines", []):
            line.set_color(p.text_subtle)
        baseline = getattr(self, "_empty_baseline", None)
        if baseline is not None:
            baseline.set_color(p.text_subtle)
        if self._empty_title is not None:
            self._empty_title.set_color(p.text_muted)
        for text in (self._empty_hint, self._empty_help):
            if text is not None:
                text.set_color(p.text_subtle)

    def _empty_texts(self) -> None:
        """空状态三行文案（中英随语言切换）。"""
        if self._empty_title is None:
            return
        self._empty_title.set_text(tr("打开光谱文件开始", "Open a spectrum file to start"))
        self._empty_hint.set_text(
            tr(
                "支持 txt / csv / xlsx　·　可一次多选，或把文件拖到启动脚本上",
                "Supports txt / csv / xlsx · Multi-select, or drop files onto the launcher",
            )
        )
        self._empty_help.set_text(
            tr(
                "滚轮缩放 · 右键菜单 · 双击坐标轴调整范围",
                "Scroll to zoom · Right-click menu · Double-click an axis to set its range",
            )
        )

    def _update_placeholder(self) -> None:
        """按"有没有光谱"切换空状态：幽灵光谱 + 引导文字 / 正常坐标轴。"""
        empty = not self._spectra
        if empty != getattr(self, "_empty_visible", None):
            self._empty_visible = empty
            self._restyle_axes()
            if empty:
                try:
                    self.ax.set_xlim(0.0, 1.0)
                    self.ax.set_ylim(0.0, 1.02)
                except (ValueError, TypeError):
                    pass
        for artist in self._empty_artists:
            try:
                artist.set_visible(empty)
            except (AttributeError, ValueError):
                pass
        if empty:
            self._empty_texts()

    def refresh_language(self) -> None:
        """语言切换后刷新画布内的 matplotlib 文案（空状态 + 轴标签）。"""
        self._empty_texts()
        self._restyle_axes()
        self._invalidate_bg()
        self.canvas.draw_idle()

    def _watch_language(self) -> None:
        """语言兜底轮询：i18n 只遍历 Tk 控件，matplotlib 文本只能自己发现变化。

        每 0.9s 比一次字符串，几乎零成本；不在绘制路径上，也不影响交互性能。
        """
        self._lang_job = None
        try:
            if not self.winfo_exists():
                return
        except tk.TclError:
            return
        lang = get_language()
        if lang != getattr(self, "_lang", lang):
            self._lang = lang
            self.refresh_language()
        try:
            self._lang_job = self.after(900, self._watch_language)
        except tk.TclError:
            self._lang_job = None

    def set_path_label(self, text: str) -> None:
        """兼容旧接口：只保存路径文本，不在画布上渲染。

        路径已改由外壳放在窗口头部显示；保留这个方法是为了 MainWindow 的调用
        不用改（画布不再为它丢背景缓存，也不再画 fig.text）。
        """
        self._path_text = str(text or "")

    def _wl_to_display(self, nm: float) -> float:
        if self._x_mode == XMode.EV:
            return 1240.0 / float(nm) if nm else float("inf")
        return float(nm)

    def _display_to_wl(self, x: float) -> float:
        if self._x_mode == XMode.EV:
            return 1240.0 / float(x) if x else float("inf")
        return float(x)

    def _sync_vline(self) -> None:
        """把竖线放到当前显示坐标；无光谱时隐藏（避免空图上一条竖线）。

        顶部标注是一个 accent 实底圆角小标签（文字用 on_accent），
        既压得住曲线，也不会像裸文字那样被曲线干扰。
        """
        visible = self._vline_nm is not None and bool(self._spectra)
        for artist in (self._vline, self._vline_text):
            artist.set_visible(visible)
        if not visible:
            return
        x_disp = self._wl_to_display(self._vline_nm)
        self._vline.set_xdata([x_disp, x_disp])
        self._vline_text.set_x(x_disp)
        if self._x_mode == XMode.EV:
            self._vline_text.set_text("%.2f eV" % x_disp)
        else:
            self._vline_text.set_text("%.2f nm" % self._vline_nm)

    # ================================================================ 标注
    def _range_key(self) -> tuple:
        """当前可见范围的指纹 (xlim, ylim)，用来判断标注是否需要重画。"""
        try:
            return (
                tuple(float(v) for v in self.ax.get_xlim()),
                tuple(float(v) for v in self.ax.get_ylim()),
            )
        except (AttributeError, TypeError, ValueError):
            return ()

    def _refresh_marks(self) -> None:
        """按当前可见范围重画积分/FWHM 标注；范围真的变了才重建。

        标注依赖当前可见范围：积分填充的基线取 ylim 下界，FWHM 两条半高短线取
        可见 y 高度的固定比例，所以缩放/平移/设范围之后必须重画才能贴住曲线。
        但重建要 remove + 新建几个 artist，不能每次鼠标移动或重复刷新都做，
        因此用 _marks_key 记住"上次画标注时的范围"，范围没变就直接返回。
        """
        if not self._area_range and not self._fwhm_marks:
            return
        key = self._range_key()
        if key and key == getattr(self, "_marks_key", None):
            return
        self.set_marks(
            self._area_range, self._fwhm_marks, area_spectrum_ids=self._area_spectrum_ids
        )

    def set_marks(
        self, area_range, fwhm_marks, *, area_spectrum_ids: tuple[str, ...] | None = None
    ) -> None:
        """积分区间高亮 + FWHM 标注。

        area_range 用 (lo_nm, hi_nm) 传波长，这样切换 nm/eV 后位置仍然正确；
        area_spectrum_ids 指定实际参与积分的曲线，重测时可独立于当前选区；
        fwhm_marks 是 [{"rows": [FwhmResult | dict, ...], ...}]。
        每次都用当前 ax 的可见范围重建（填充基线 = ylim 下界），
        范围变化后由 _refresh_marks() 统一触发，调用方不必自己判断。
        """
        for artist in self._area_artists + self._fwhm_artists:
            try:
                artist.remove()
            except (ValueError, AttributeError):
                pass
        self._area_artists = []
        self._fwhm_artists = []
        self._area_range = area_range
        self._area_spectrum_ids = area_spectrum_ids
        self._fwhm_marks = list(fwhm_marks or [])
        # 记录"这批标注画在什么范围上"，供 _refresh_marks 做变化检测
        self._marks_key = self._range_key()

        p = self.palette
        ax = self.ax
        y_bottom = float(ax.get_ylim()[0])
        if self._y_log:
            y_bottom = max(y_bottom, 1e-12)

        if area_range:
            try:
                lo_nm, hi_nm = float(area_range[0]), float(area_range[1])
            except (TypeError, ValueError, IndexError):
                lo_nm = hi_nm = None
            if lo_nm is not None:
                a = self._wl_to_display(min(lo_nm, hi_nm))
                b = self._wl_to_display(max(lo_nm, hi_nm))
                a, b = min(a, b), max(a, b)
                envelope = self._area_envelope(a, b)
                if envelope is not None:
                    env_x, env_y, base_y = envelope
                    # 积分区统一用 accent 的 10% 淡填充：语义是"这块区域被测量了"，
                    # 不该跟着某条曲线的颜色走；多条曲线只填一次（取包络），避免叠加糊掉
                    try:
                        poly = ax.fill_between(
                            env_x,
                            base_y,
                            env_y,
                            color=to_rgba(p.accent, AREA_ALPHA),
                            linewidth=0,
                            zorder=1.2,
                        )
                        self._area_artists.append(poly)
                    except (ValueError, TypeError):
                        envelope = None
                if envelope is not None:
                    top_y = float(np.nanmax(envelope[1]))
                    if np.isfinite(top_y) and top_y > y_bottom:
                        # 1px 虚边界：只描积分区间的两条竖边，不描曲线本身（避免噪点感）
                        try:
                            bounds = ax.vlines(
                                [a, b],
                                y_bottom,
                                top_y,
                                colors=p.accent,
                                alpha=0.55,
                                linestyles=(0, (3, 3)),
                                linewidth=0.9,
                                zorder=1.3,
                            )
                            self._area_artists.append(bounds)
                        except (ValueError, TypeError):
                            pass

        # 多条光谱同时标 FWHM 时文字会互相压住：先收集所有行，统一算一组竖直
        # 偏移做阶梯错开，行数 > 1 时文案精简成 "FWHM 17.64 nm"（去掉峰位）减小宽度
        rows = []
        for mark in self._fwhm_marks:
            rows.extend(_get_field(mark, "rows", []) or [])
        offsets = self._fwhm_label_offsets(rows)
        compact = len(rows) > 1
        for i, row in enumerate(rows):
            self._draw_fwhm_row(row, offsets[i], compact)

        self._invalidate_bg()
        self.canvas.draw_idle()

    def _area_envelope(self, a: float, b: float):
        """积分区间的公共包络：参与测量的光谱在 [a, b] 上的最大强度曲线。

        返回 (x, y, 基线)；没有可用数据时返回 None。多条曲线只填一块 accent 淡色，
        而不是每条各填一层 10% —— 6~10 层叠起来会变成一块看不清曲线的色块。
        """
        base_y = float(self.ax.get_ylim()[0])
        if self._y_log:
            base_y = max(base_y, 1e-12)
        lo, hi = (a, b) if a <= b else (b, a)
        if hi - lo <= 0:
            return None
        grid = np.linspace(lo, hi, 400)
        env = np.full(grid.shape, -np.inf)
        used = False
        ids = self._area_spectrum_ids
        if ids is None:
            ids = self._selected or self._lines
        for sid in ids:
            if sid not in self._lines:
                continue
            data = self._full.get(sid)
            if data is None:
                continue
            x, y = data
            if x is None or x.size < 2:
                continue
            lo_c = max(lo, float(np.min(x)))
            hi_c = min(hi, float(np.max(x)))
            if hi_c <= lo_c:
                continue
            order = np.argsort(x)
            ys = np.interp(grid, np.asarray(x)[order], np.asarray(y)[order])
            mask = (grid >= lo_c) & (grid <= hi_c)
            if not np.any(mask):
                continue
            if self._y_log:
                ys = np.clip(ys, base_y, None)
            env[mask] = np.fmax(env[mask], ys[mask])
            used = True
        if not used:
            return None
        valid = np.isfinite(env)
        if int(np.count_nonzero(valid)) < 2:
            return None
        return grid[valid], env[valid], base_y

    def _fwhm_label_offsets(self, rows) -> list:
        """给每条 FWHM 标签算竖直偏移（pt）：单行保持 12pt，多行按屏幕高度错开。

        为什么不是简单地 12 + 16*序号：行序是光谱顺序，相邻光谱的半高高度差可能
        远小于一个步长（实测 6 行里第 1/3 行还是会叠字）。这里把 half_y 换算成
        像素高度后从上往下排，每行保证比上一行低至少"字高 + 行距"；最上面一行
        夹在坐标区上沿以内，最下面一行夹在下沿以内——不会为了错开把标签画到轴外。
        """
        base_pt = 12.0
        if len(rows) <= 1:
            return [base_pt for _ in rows]
        try:
            dpi = float(self.fig.dpi) or 100.0
            y_top, y_bottom = float(self.ax.bbox.y1), float(self.ax.bbox.y0)
            transform = self.ax.transData
        except (AttributeError, TypeError, ValueError):
            return [base_pt for _ in rows]
        px_per_pt = dpi / 72.0
        # bbox 圆角内边距约 0.32 字号；行距再留 4pt，保证两行文字之间有空隙
        text_h = (FWHM_LABEL_SIZE + 6.0) * px_per_pt
        gap = text_h + 4.0 * px_per_pt
        py = []
        for row in rows:
            half_y = _get_field(row, "half_y")
            try:
                py.append(float(transform.transform((0.0, float(half_y)))[1]))
            except (TypeError, ValueError):
                py.append(float("nan"))
        offsets = [base_pt for _ in rows]
        # 从半高位置最高的一行开始往下排；高度相同时按行号稳定排序
        order = sorted(
            (i for i in range(len(rows)) if np.isfinite(py[i])),
            key=lambda i: (-py[i], i),
        )
        prev_bottom = None
        for i in order:
            bottom = py[i] + base_pt * px_per_pt
            bottom = min(bottom, y_top - text_h)  # 文字顶边不越过坐标区上沿
            if prev_bottom is not None:
                bottom = min(bottom, prev_bottom - gap)  # 至少隔一行字高
            bottom = max(bottom, y_bottom + 2.0)  # 不越过坐标区下沿
            prev_bottom = bottom
            offsets[i] = (bottom - py[i]) / px_per_pt
        return offsets

    def _draw_fwhm_row(self, row, label_dy: float = 12.0, compact: bool = False) -> None:
        """画一行 FWHM：半高短虚线 + 双向箭头 + 峰位三角 + 圆角文字标注。

        统一用语义色 success（而不是曲线色）：FWHM 是"测量结果"，不该和"这条
        曲线是什么颜色"混在一起。文字标注带 surface 底 + border 边的圆角 bbox，
        并向上偏移几个点，避免压在曲线上读不清；label_dy 由 _fwhm_label_offsets
        给出（单行 12pt 不变，多行阶梯错开），compact=True 时省略峰位让标签更窄。
        """
        unit = "eV" if self._x_mode == XMode.EV else "nm"
        peak_nm = _get_field(row, "peak_nm")
        peak_y = _get_field(row, "peak_y")
        left_nm = _get_field(row, "left_nm")
        right_nm = _get_field(row, "right_nm")
        half_y = _get_field(row, "half_y")
        if None in (peak_nm, peak_y, left_nm, right_nm, half_y):
            return
        color = self.palette.success
        ax = self.ax
        xl = self._wl_to_display(float(left_nm))
        xr = self._wl_to_display(float(right_nm))
        xp = self._wl_to_display(float(peak_nm))
        a_lo, a_hi = (xl, xr) if xl <= xr else (xr, xl)
        width = abs(xr - xl)
        # 半高竖虚线只在 half_y 附近画一小段（上下各取可见 y 高度的 4%），
        # 不再从轴底一路连到半高：长竖线看起来像"边界/基线"，反而抢读数；
        # 短线只标出"半高在哪个高度"，和 <-> 双向箭头含义一致。
        y_lo, y_hi = float(ax.get_ylim()[0]), float(ax.get_ylim()[1])
        span = (y_hi - y_lo) * FWHM_HALF_SPAN_RATIO
        seg_lo = max(y_lo, float(half_y) - span)
        seg_hi = min(y_hi, float(half_y) + span)
        try:
            # 全部标为 animated：选中高亮的叠加线也是 animated，绘制顺序里排在标注
            # 之前，这样标注（虚线/箭头/文字）永远压在曲线之上，不会被曲线糊掉。
            if seg_hi > seg_lo:
                coll = ax.vlines(
                    [a_lo, a_hi],
                    seg_lo,
                    seg_hi,
                    colors=color,
                    linestyles=":",
                    linewidth=0.9,
                    zorder=4.4,
                    animated=True,
                    clip_on=True,
                )
                self._fwhm_artists.append(coll)
            arrow = ax.annotate(
                "",
                xy=(a_hi, float(half_y)),
                xytext=(a_lo, float(half_y)),
                arrowprops=dict(arrowstyle="<->", color=color, lw=1.2, shrinkA=0, shrinkB=0),
                zorder=6,
                animated=True,
            )
            self._fwhm_artists.append(arrow)
            (marker,) = ax.plot(
                [xp],
                [float(peak_y)],
                marker="^",
                ms=4.5,
                color=color,
                zorder=6,
                animated=True,
            )
            self._fwhm_artists.append(marker)
            if compact:
                # 多行时省略"（峰 …）"：标签宽度减半，错开后更容易读
                label = "FWHM %s %s" % (_fmt_width(width), unit)
            else:
                label = tr("FWHM %s %s（峰 %s %s）", "FWHM %s %s (peak %s %s)") % (
                    _fmt_width(width),
                    unit,
                    _fmt_width(xp),
                    unit,
                )
            txt = ax.annotate(
                label,
                xy=((a_lo + a_hi) / 2.0, float(half_y)),
                # 默认 12pt：<-> 双向箭头画在 half_y 上，标签贴太近会把箭头盖住；
                # 多行时用 label_dy 阶梯错开（已夹在坐标区内，不会画到轴外）
                xytext=(0, label_dy),
                textcoords="offset points",
                annotation_clip=True,
                ha="center",
                va="bottom",
                fontsize=FWHM_LABEL_SIZE,
                color=self.palette.text,
                zorder=6.5,
                animated=True,
                bbox=dict(
                    boxstyle="round,pad=0.32",
                    fc=self.palette.surface,
                    ec=self.palette.border,
                    alpha=0.95,
                ),
            )
            self._fwhm_artists.append(txt)
        except (ValueError, TypeError):
            pass

    # ================================================================ 缩放
    def commit_pending_drag(self) -> bool:
        """有未完成的曲线拖动时，先把它当作"松手"提交。

        为什么要这个入口：拖动过程中如果用户按 F / 点「适配」或滚轮缩放，
        视口会瞬间变化；此时仍按旧抓点换算会让提交的位移与屏幕上看到的不一致
        （看起来就像"这次拖动被取消了"）。所以在任何改范围的操作之前先提交，
        保证"拖动多少就应用多少"。
        """
        if not getattr(self, "_drag", {}).get("tool"):
            return False
        finish = getattr(self, "_finish_drag", None)
        if finish is None:  # 只带渲染 mixin 的测试替身：没有交互状态
            return False
        finish(None)
        return True

    def autoscale(self, *, y_only: bool = False) -> None:
        """按全量数据自动适配坐标范围（不用抽稀数组，保证范围准确）。"""
        # 拖动进行中按「适配」：先把这次拖动按旧量程提交，再适配，避免位移错乱
        self.commit_pending_drag()
        if not y_only:
            self._view_locked = False  # "适配"是唯一的解锁入口
        visible = [s for s in self._spectra if s.visible]
        xs, ys = [], []
        for s in visible:
            x, y = self._full.get(s.id, (None, None))
            if x is None or x.size == 0:
                continue
            xs.append(np.asarray(x, dtype=float))
            ys.append(np.asarray(y, dtype=float))
        if not xs:
            self._emit_view_changed()
            return
        all_y = np.concatenate(ys)
        new_xlim = self.get_xlim()
        if not y_only:
            all_x = np.concatenate(xs)
            xmin, xmax = float(np.nanmin(all_x)), float(np.nanmax(all_x))
            if not np.isfinite(xmin) or not np.isfinite(xmax) or xmax <= xmin:
                return
            pad_x = (xmax - xmin) * 0.03 or 1.0
            new_xlim = (xmin - pad_x, xmax + pad_x)
        new_ylim = self.ax.get_ylim()
        if self._y_log:
            pos = all_y[(all_y > 0) & np.isfinite(all_y)]
            if pos.size:
                lo, hi = float(pos.min()), float(pos.max())
                if hi <= lo:
                    hi = lo * 10.0
                span = (hi / lo) ** 0.04
                new_ylim = (lo / span, hi * span)
        else:
            finite = all_y[np.isfinite(all_y)]
            if finite.size:
                ymin, ymax = float(finite.min()), float(finite.max())
                pad_y = (ymax - ymin) * 0.05 or 1.0
                new_ylim = (ymin - pad_y, ymax + pad_y)

        changed = not (
            np.allclose(self.ax.get_xlim(), new_xlim, rtol=1e-9, atol=0.0)
            and np.allclose(self.ax.get_ylim(), new_ylim, rtol=1e-9, atol=0.0)
        )
        if changed:
            if not y_only:
                self.ax.set_xlim(*new_xlim)
            self.ax.set_ylim(*new_ylim)
            # 标注的填充基线/半高短线都依赖可见范围，范围真的变了才重建
            self._refresh_marks()
            self._invalidate_bg()
            self.canvas.draw_idle()
        self._emit_view_changed()

    def set_ylim(self, lo: float, hi: float) -> None:
        self.commit_pending_drag()  # 拖动中改范围：先按旧量程提交，避免位移错乱
        self.ax.set_ylim(lo, hi)
        self._view_locked = True  # 手动/框选设过范围：处理数据不再自动适配
        self._refresh_marks()
        self._invalidate_bg()
        self.canvas.draw_idle()
        self._emit_view_changed()

    def set_xlim(self, lo: float, hi: float) -> None:
        self.commit_pending_drag()
        self.ax.set_xlim(lo, hi)
        self._view_locked = True
        self._refresh_marks()
        self._invalidate_bg()
        self.canvas.draw_idle()
        self._emit_view_changed()

    def sync_x_view(self, limits: tuple[float, float], locked: bool) -> None:
        """同步另一图区的横轴范围和锁定状态。"""
        self._view_locked = locked
        if limits != self.get_xlim():
            self.ax.set_xlim(*limits)
            self._refresh_marks()
            self._invalidate_bg()
            self.canvas.draw_idle()

    def is_view_locked(self) -> bool:
        return bool(self._view_locked)

    def refit_after_data_change(self) -> None:
        """数据处理后怎么显示：没锁就自动适配；锁着就保持用户框选的范围。

        这条是 P3 之后用户明确要求的：框选范围后，除非点"适配"，
        否则后面无论做什么处理都只显示那块范围。
        """
        if self._view_locked:
            self._invalidate_bg()
            self.canvas.draw_idle()
            return
        self.autoscale()

    def apply_zoom(self, x0, x1, y0=None, y1=None) -> None:
        """框选缩放：把显示范围收紧到框内并锁定（除非点"适配"）。"""
        self.commit_pending_drag()
        lo, hi = (float(x0), float(x1)) if x0 <= x1 else (float(x1), float(x0))
        if not (hi > lo):
            return
        self.ax.set_xlim(lo, hi)
        if y0 is None or y1 is None:
            # 只在横向上拖：Y 按所选区间内的数据自动取范围
            ymin, ymax = self._y_range_in(lo, hi)
            if ymin is not None:
                self.ax.set_ylim(ymin, ymax)
        else:
            ylo, yhi = (float(y0), float(y1)) if y0 <= y1 else (float(y1), float(y0))
            if yhi > ylo:
                self.ax.set_ylim(ylo, yhi)
        self._view_locked = True
        self._refresh_marks()
        self._invalidate_bg()
        self.canvas.draw_idle()
        self._emit_view_changed()

    def _y_range_in(self, lo: float, hi: float):
        """选中 x 区间内可见数据的 y 范围（给"只框横向"的缩放用）。"""
        ys = []
        for s in self._spectra:
            if not s.visible:
                continue
            data = self._full.get(s.id)
            if data is None:
                continue
            x, y = data
            mask = (x >= lo) & (x <= hi)
            if np.any(mask):
                ys.append(np.asarray(y[mask], dtype=float))
        if not ys:
            return None, None
        all_y = np.concatenate(ys)
        if self._y_log:
            all_y = all_y[(all_y > 0) & np.isfinite(all_y)]
        else:
            all_y = all_y[np.isfinite(all_y)]
        if all_y.size == 0:
            return None, None
        ymin, ymax = float(all_y.min()), float(all_y.max())
        pad = (ymax - ymin) * 0.05 or abs(ymax) * 0.05 or 1.0
        return ymin - pad, ymax + pad

    def get_xlim(self) -> tuple[float, float]:
        return tuple(float(v) for v in self.ax.get_xlim())

    def get_ylim(self) -> tuple[float, float]:
        return tuple(float(v) for v in self.ax.get_ylim())

    def current_x_range(self) -> tuple[float, float]:
        return self.get_xlim()

    # ================================================================ 导出
    def save_figure(
        self,
        path: str | os.PathLike[str] | BinaryIO,
        dpi: int = 300,
        *,
        image_format: str | None = None,
    ) -> None:
        """按当前横纵轴范围导出全量曲线，隐藏竖线、十字线等临时图元。

        为什么不用 bbox_inches="tight" 了事：tight 会把图片裁成内容的外接框，
        不同光谱/标签长度会得到不同长宽比。这里等价于"tight 裁边 + 白边补齐到
        固定比例"，保证每次导出的图可以直接叠在一起比较。
        """
        if not self._spectra:
            raise ValueError(tr("当前没有已打开的光谱。", "No spectrum is open yet."))
        had = self._exporting
        self._exporting = True
        old_size = self.fig.get_size_inches()
        xlim, ylim = self.get_xlim(), self.get_ylim()
        auto_x, auto_y = self.ax.get_autoscalex_on(), self.ax.get_autoscaley_on()
        show_x_labels = self._show_x_labels
        dyn_visible = {}
        for name in (
            "_vline",
            "_vline_text",
            "_xhair_v",
            "_xhair_h",
            "_xhair_text",
            "_pick_dot",
        ):
            artist = getattr(self, name)
            dyn_visible[name] = artist.get_visible()
            artist.set_visible(False)
        rect = self._selection_rect
        rect_visible = rect.get_visible() if rect is not None else False
        if rect is not None:
            rect.set_visible(False)
        try:
            # 单独导出双图布局里的原谱时，补上共用横轴的刻度和单位。
            self.set_x_labels(True)
            self.ax.set_xlim(xlim, emit=False)
            self.ax.set_ylim(ylim, emit=False)
            for sid, line in self._lines.items():
                data = self._full.get(sid)
                if data is not None:
                    line.set_data(*data)
            # 选中高亮叠加线平时是 animated（靠 blit 显示），导出时要临时纳入正常绘制，
            # 否则导出的图会丢掉"选中的那条更粗更实"的强调
            for sid, line in self._sel_lines.items():
                data = self._full.get(sid)
                if data is not None:
                    line.set_data(*data)
                line.set_animated(False)
            # FWHM 标注平时也是 animated（为了压住曲线），导出时要临时纳入正常绘制
            for artist in self._fwhm_artists:
                try:
                    artist.set_animated(False)
                except AttributeError:
                    pass
            self.fig.set_size_inches(*EXPORT_FIGSIZE, forward=False)
            # 导出尺寸和界面尺寸不同：重新按导出画幅算一次留白，图会更紧凑、边距更小
            self._fit_margins()
            pad = EXPORT_PAD_INCHES
            try:
                self.fig.draw_without_rendering()
                bbox = self.fig.get_tightbbox(self.fig.canvas.get_renderer())
                ratio = EXPORT_FIGSIZE[0] / EXPORT_FIGSIZE[1]
                cw = bbox.width + 2 * pad
                ch = bbox.height + 2 * pad
                if cw / ch < ratio:
                    cw = ch * ratio
                else:
                    ch = cw / ratio
                x0 = bbox.x0 - pad - (cw - bbox.width - 2 * pad) / 2.0
                y0 = bbox.y0 - pad - (ch - bbox.height - 2 * pad) / 2.0
                export_bbox = Bbox.from_bounds(x0, y0, cw, ch)
            except (AttributeError, RuntimeError, ValueError):
                export_bbox = "tight"
            self.fig.savefig(
                path,
                dpi=dpi,
                format=image_format,
                facecolor=self.palette.canvas_bg,
                bbox_inches=export_bbox,
                pad_inches=pad,
            )
        finally:
            self.fig.set_size_inches(*old_size, forward=False)
            self.set_x_labels(show_x_labels)
            self._fit_margins()  # 恢复界面尺寸下的留白
            self.ax.set_xlim(xlim, emit=False, auto=auto_x)
            self.ax.set_ylim(ylim, emit=False, auto=auto_y)
            for sid, line in self._lines.items():
                dec = self._dec.get(sid)
                if dec is not None:
                    line.set_data(*dec)
            for sid, line in self._sel_lines.items():
                dec = self._dec.get(sid)
                if dec is not None:
                    line.set_data(*dec)
                line.set_animated(True)
            for artist in self._fwhm_artists:
                try:
                    artist.set_animated(True)
                except (AttributeError, ValueError):
                    pass
            self._exporting = had
            for name, visible in dyn_visible.items():
                getattr(self, name).set_visible(visible)
            if rect is not None:
                rect.set_visible(rect_visible)
            self._invalidate_bg()
            self.canvas.draw_idle()
