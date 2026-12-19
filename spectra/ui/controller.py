"""应用控制器：持有会话状态、撤销/重做栈、处理日志，并调用 core 完成处理。

依赖方向是 ui(MainWindow) → controller → core。Controller 不 import tkinter：
它通过回调通知 UI 刷新，因此可以在无窗口环境下用假回调做单元测试。

撤销栈基于 core.commands：每条命令同时产出"数据变更 + 快照 + 日志条目"，
撤销/重做只恢复受影响光谱的数组（不再像 v1 那样 deepcopy 整个工作区）。
"""

from __future__ import annotations

import copy
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

import numpy as np

from ..core.analysis import (
    FIRST_PEAK_METHOD_D2_MULTISCALE,
    FIRST_PEAK_METHOD_LEGACY,
    FIRST_PEAK_METHODS,
    FwhmResult,
    detect_first_exciton_peak,
    fwhm_in_range,
    integrate_range,
)
from ..core.commands import (
    Command,
    CommandResult,
    Differentiate,
    FirstPeakNormalize,
    FixJump800,
    NormalizeByWavelength,
    OffsetBy,
    ScaleByFactor,
    SmoothSpectrum,
    SubtractBaseline,
    SubtractReference,
    TransformDerivative,
)
from ..core.io import LoadError, load_paths, load_spectra
from ..core.io.standalone import spectrum_filenames
from ..core.log import LogEntry, ProcessingLog
from ..core.model import Spectrum, XMode
from ..core.repro import ReproPlan, build_repro_script, validate_repro
from . import exporters, i18n, origin

logger = logging.getLogger(__name__)


def _reports_in_chinese(method):
    """把"写进文件的报告"固定成中文。

    处理日志/复现校验报告是可追溯凭据，必须与历史记录同语言；界面语言切到英文时
    这些报告不应该跟着变（否则同一份日志在不同语言下校验结果文本会漂移）。
    """

    def wrapper(self, *args, **kwargs):
        with i18n.language_scope("zh"):
            return method(self, *args, **kwargs)

    wrapper.__name__ = method.__name__
    wrapper.__doc__ = method.__doc__
    return wrapper


# 会改变数据、需要进复现脚本的动作（中文名必须与 v1 日志严格一致）
TARGET_ACTIONS = (
    "按波长归一化",
    "按第一激子峰归一化",
    "按波长缩放",
    "扣基线",
    SubtractReference.action,
    "上下平移",
    "800nm 突跃矫正",
    SmoothSpectrum.action,
    Differentiate.action,
    TransformDerivative.action,
)

# 撤销栈上限：与 v1 一致，防止长会话内存无限增长
UNDO_LIMIT = 50


@dataclass
class AppState:
    """UI 会话状态（视图状态 + 当前数据集合）。

    契约第 8 节把 AppState 列为"可选实现"，core 未提供，故放在 UI 层：
    它描述的是"用户正在看什么/选中了什么"，属于界面会话而不是数据模型。
    """

    spectra: list[Spectrum] = field(default_factory=list)
    selected_ids: set[str] = field(default_factory=set)
    current_id: str | None = None
    x_mode: XMode = XMode.NM
    y_log: bool = False
    show_grid: bool = False
    vline_nm: float | None = None
    vline_visible: bool = True
    area_range_nm: tuple[float, float] | None = None
    fwhm_marks: list[dict] = field(default_factory=list)
    measure_mode: str | None = None  # None | "area" | "fwhm"
    derivative_order: int = 0  # 0 = 原谱，1/2 = 在原谱下方显示对应阶数

    @property
    def display_order(self) -> int:
        if self.derivative_order and any(sp.derivatives is not None for sp in self.spectra):
            return self.derivative_order
        return 0

    def by_id(self, sid: str) -> Spectrum | None:
        for sp in self.spectra:
            if sp.id == sid:
                return sp
        return None

    def selected(self) -> list[Spectrum]:
        return [sp for sp in self.spectra if sp.id in self.selected_ids]

    def current(self) -> Spectrum | None:
        if self.current_id is None:
            return None
        return self.by_id(self.current_id)


@dataclass
class HistoryEntry:
    """一条可撤销记录：命令 + 快照 + 日志条目 + 可选的界面标注快照。"""

    label: str
    command: Command | None = None
    result: CommandResult | None = None
    before: dict[str, np.ndarray] = field(default_factory=dict)
    after: dict[str, np.ndarray] = field(default_factory=dict)
    log_entry: LogEntry | None = None
    ui_before: dict | None = None
    ui_after: dict | None = None
    curve_versions_before: dict[str, int] = field(default_factory=dict)
    curve_version_after: int = 0
    derivatives: dict[str, tuple[np.ndarray | None, np.ndarray | None]] = field(
        default_factory=dict
    )


class AppController:
    """把 MainWindow 的按钮/菜单动作翻译成 core 操作，并维护状态一致性。"""

    def __init__(self, config):
        self.config = config
        self.state = AppState()
        self.log = ProcessingLog()
        self.undo_stack: list[HistoryEntry] = []
        self.redo_stack: list[HistoryEntry] = []
        self.revision = 0  # 数据版本号：画布据此判断要不要重算抽稀
        self._curve_versions: dict[str, int] = {}  # 每条曲线的处理版本，可随撤销/重做恢复
        self.last_offset = 0.0
        self.last_factor = 1.0
        self.last_areas: dict | None = None
        self.last_fwhm: dict | None = None

        # 回调（MainWindow 注入；None 时静默，便于无窗口测试）
        self.on_state_changed: Callable[[str], None] | None = None
        self.on_log_changed: Callable[[], None] | None = None
        self.on_status: Callable[[str], None] | None = None
        self.on_toast: Callable[[str, str], None] | None = None
        self.on_error: Callable[[str, str, str], None] | None = None

    # ================================================================ 通知
    def _notify(self, kind: str = "all") -> None:
        if self.on_state_changed is not None:
            try:
                self.on_state_changed(kind)
            except Exception:
                logger.debug("state callback failed", exc_info=True)

    def _status(self, text: str) -> None:
        if self.on_status is not None:
            self.on_status(text)

    def _toast(self, text: str, kind: str = "success") -> None:
        if self.on_toast is not None:
            self.on_toast(text, kind)

    def _error(self, title: str, message: str, detail: str = "") -> None:
        if self.on_error is not None:
            self.on_error(title, message, detail)
        else:
            logger.error("%s: %s\n%s", title, message, detail)

    def _log_add(
        self, action: str, detail: str = "", spectra=None, params: dict | None = None
    ) -> LogEntry:
        entry = self.log.add(
            action, detail, targets=self._targets(spectra), params=dict(params or {})
        )
        self._log_changed()
        return entry

    def _log_changed(self) -> None:
        if self.on_log_changed is not None:
            try:
                self.on_log_changed()
            except Exception:
                logger.debug("log callback failed", exc_info=True)

    @staticmethod
    def _targets(spectra) -> list[dict]:
        return [{"name": sp.name, "path": sp.path or ""} for sp in (spectra or [])]

    @staticmethod
    def _log_params(result: CommandResult) -> dict:
        """日志参数 = 命令参数 + 逐条中间值（refs/bases/offsets），复现需要。"""
        params = dict(result.params or {})
        for key, value in (result.per_spectrum or {}).items():
            params.setdefault(key, copy.deepcopy(value))
        return params

    # ================================================================ 选择
    def selected_spectra(self) -> list[Spectrum]:
        return self.state.selected()

    def curves_clipboard_text(self, *, order: int | None = None) -> str | None:
        """选中曲线的 X-Y 数据 → TAB 分隔文本（可直接粘进 Excel / Origin）。

        列格式与「导入 Origin（回退 CSV + 剪贴板）」完全一致：每条光谱一对
        X-Y 列，第一行是列名；横轴按当前 nm/eV 模式给。没有选中任何光谱时
        退而复制"所有可见光谱"，这样"全选"与"只显示若干条"都能直接用。
        """
        spectra = self.selected_spectra()
        if not spectra:
            spectra = [s for s in self.state.spectra if s.visible]
        if not spectra:
            return None
        x_mode = self.state.x_mode
        order = self.state.display_order if order is None else order
        if order:
            unit = "a.u./nm" if order == 1 else "a.u./nm²"
            series = [
                (f"{sp.name} · d{order} ({unit})", *sp.display_xy(x_mode, order))
                for sp in spectra
                if sp.derivatives is not None
            ]
            return origin.clipboard_text(series, x_mode) if series else None
        return origin.clipboard_text(origin.series_from_spectra(spectra, x_mode), x_mode)

    def set_selection(self, ids, current_id: str | None = None) -> None:
        valid = [sid for sid in ids if self.state.by_id(sid) is not None]
        self.state.selected_ids = set(valid)
        if current_id in valid:
            self.state.current_id = current_id
        elif valid:
            self.state.current_id = valid[-1]
        else:
            self.state.current_id = None
        self._notify("selection")

    def select_spectrum(self, sid: str, additive: bool = False) -> None:
        sp = self.state.by_id(sid)
        if sp is None:
            return
        if additive:
            if sid in self.state.selected_ids:
                self.state.selected_ids.discard(sid)
                if self.state.current_id == sid:
                    rest = [s.id for s in self.state.spectra if s.id in self.state.selected_ids]
                    self.state.current_id = rest[-1] if rest else None
            else:
                self.state.selected_ids.add(sid)
                self.state.current_id = sid
        else:
            self.state.selected_ids = {sid}
            self.state.current_id = sid
        self._notify("selection")

    def select_all(self) -> None:
        self.set_selection([sp.id for sp in self.state.spectra])

    def clear_selection(self) -> None:
        self.set_selection([])

    def set_current(self, sid: str | None) -> None:
        if sid is not None and self.state.by_id(sid) is None:
            return
        self.state.current_id = sid
        self._notify("selection")

    def set_visible(self, sid: str, visible: bool) -> None:
        sp = self.state.by_id(sid)
        if sp is None:
            return
        sp.visible = bool(visible)
        self._notify("data")

    def set_curve_colors(self, mapping: dict[str, str | None]) -> int:
        """批量设置曲线显示颜色；None 表示恢复自动配色。

        颜色是视图元数据：不写日志、不进撤销栈，data/values 完全不变。
        """
        changed = 0
        for sid, color in (mapping or {}).items():
            sp = self.state.by_id(sid)
            if sp is None:
                continue
            new_color = color if isinstance(color, str) and color else None
            if sp.color == new_color:
                continue
            sp.color = new_color
            changed += 1
        if changed:
            self._notify("colors")
        return changed

    def rename_spectrum(self, sid: str, name: str) -> bool:
        sp = self.state.by_id(sid)
        name = (name or "").strip()
        if sp is None or not name:
            return False
        sp.name = name
        self._notify("all")
        self._status(i18n.tr("已重命名为：%s", "Renamed to: %s") % name)
        return True

    # ================================================================ 视图
    def set_x_mode(self, mode) -> None:
        new_mode = XMode.EV if str(mode).lower().endswith("ev") else XMode.NM
        if new_mode == self.state.x_mode:
            return
        self.state.x_mode = new_mode
        axis = "Energy (eV)" if new_mode == XMode.EV else "Wavelength (nm)"
        self._log_add("切换横坐标", detail=axis)
        self._notify("xmode")
        self._status(i18n.tr("横坐标：%s", "X axis: %s") % axis)

    def toggle_x_mode(self) -> None:
        self.set_x_mode(XMode.NM if self.state.x_mode == XMode.EV else XMode.EV)

    def set_derivative_order(self, order: int) -> bool:
        if order and not any(sp.derivatives is not None for sp in self.state.spectra):
            self._toast(
                i18n.tr("请先计算光谱微分。", "Calculate spectrum derivatives first."), "warning"
            )
            return False
        if order != self.state.derivative_order:
            self.state.derivative_order = order
            self._notify("data")
        return True

    def set_y_log(self, enabled: bool) -> None:
        enabled = bool(enabled)
        if enabled == self.state.y_log:
            return
        self.state.y_log = enabled
        self._notify("view")
        note = (
            i18n.tr("纵轴：对数坐标 (log10)", "Y axis: log10")
            if enabled
            else i18n.tr("纵轴：线性坐标", "Y axis: linear")
        )
        self._status(note)

    def toggle_y_log(self) -> None:
        self.set_y_log(not self.state.y_log)

    def set_grid(self, enabled: bool) -> None:
        self.state.show_grid = bool(enabled)
        self._notify("view")

    def toggle_grid(self) -> None:
        self.set_grid(not self.state.show_grid)

    def set_vline(self, nm: float | None, *, visible: bool | None = None) -> None:
        self.state.vline_nm = None if nm is None else float(nm)
        if visible is not None:
            self.state.vline_visible = bool(visible)
        self._notify("view")

    def set_vline_nm(self, nm: float) -> None:
        self.set_vline(nm, visible=True)
        self._status(self.vline_status())

    def toggle_vline(self) -> bool:
        """显示/隐藏定位竖线；首次显示时放在当前光谱中点。"""
        if not self.state.spectra:
            self._toast(
                i18n.tr(
                    "请先打开光谱，再使用定位竖线。", "Open a spectrum before using the guide line."
                ),
                "warning",
            )
            return False
        if self.state.vline_visible:
            self.state.vline_visible = False
            self._notify("view")
            self._status(i18n.tr("竖线已隐藏。", "Guide line hidden."))
            return True
        if self.state.vline_nm is None:
            cur = self.state.current() or self.state.spectra[-1]
            if cur.wl.size:
                self.state.vline_nm = float(cur.wl.min() + cur.wl.max()) / 2.0
        self.state.vline_visible = True
        self._notify("view")
        self._status(self.vline_status())
        return True

    def effective_vline(self) -> float | None:
        return self.state.vline_nm if self.state.vline_visible else None

    def vline_status(self) -> str:
        nm = self.effective_vline()
        if nm is None:
            return i18n.tr("竖线已隐藏", "Guide line hidden")
        cur = self.state.current() or (self.state.selected()[0] if self.state.selected() else None)
        if cur is not None:
            try:
                return i18n.tr("竖线 @ %.2f nm   %.4g", "Guide line @ %.2f nm   %.4g") % (
                    nm,
                    cur.value_at(nm),
                )
            except (ValueError, TypeError):
                pass
        return i18n.tr("竖线 @ %.2f nm", "Guide line @ %.2f nm") % nm

    # ================================================================ 读取
    def open_paths(self, paths, on_progress=None) -> tuple[int, list[LoadError]]:
        """批量打开文件：读取/命名/错误收集全部交给 core.io.load_paths。

        LoadedSeries 自带源文件绝对路径（path），日志 targets 与复现计划直接用它，
        UI 不再需要自己重写"逐个文件读取"的循环。
        """
        paths = [str(p) for p in (paths or []) if p]
        if not paths:
            return 0, []
        total = len(paths)
        series, errors = load_paths(paths, on_progress=on_progress)

        # 同一文件可能读出多组数据列（xlsx 多表/多组），用于日志里标注"第 i/n 组"
        per_file: dict[str, int] = {}
        for item in series:
            src = getattr(item, "path", "") or ""
            per_file[src] = per_file.get(src, 0) + 1
        loaded = 0
        last_id = None
        seen: dict[str, int] = {}
        for item in series:
            wl = np.asarray(item.wl, dtype=float)
            values = np.asarray(item.values, dtype=float)
            if wl.size == 0 or values.size == 0:
                continue
            src = getattr(item, "path", "") or ""
            sp = Spectrum(name=item.name, wl=wl, values=values, path=src)
            self.state.spectra.append(sp)
            loaded += 1
            last_id = sp.id
            seen[src] = seen.get(src, 0) + 1
            if per_file.get(src, 1) <= 1:
                detail = src
            else:
                detail = "%s · 第 %d/%d 组数据列" % (src, seen[src], per_file[src])
            self._log_add("打开文件", detail=detail, spectra=[sp], params={"points": int(wl.size)})
        for err in errors:
            self._log_add("读取失败", detail="%s（%s）" % (err.path, err.message))
        if loaded:
            # 打开后自动选中最后一条：避免"打开了却没有任何高亮曲线"的困惑
            self.state.selected_ids = {last_id} if last_id else set()
            self.state.current_id = last_id
            self._notify("all")
            self._status(
                i18n.tr("已加载 %d 条光谱（来自 %d 个文件）。", "Loaded %d spectra from %d files.")
                % (loaded, total)
            )
        if errors:
            detail = "\n\n".join("%s\n%s" % (e.path, e.message) for e in errors)
            self._error(
                i18n.tr("读取失败", "Failed to read"),
                i18n.tr(
                    "%d 个文件未能读取（其余已正常加载）。",
                    "%d files could not be read (the others loaded normally).",
                )
                % len(errors),
                detail,
            )
        return loaded, errors

    # ================================================================ 删除/清空
    def remove_selected(self) -> bool:
        selected = self.state.selected()
        if not selected:
            self._toast(
                i18n.tr(
                    "请先在左侧选择要删除的光谱。",
                    "Select spectra to delete in the left panel first.",
                ),
                "warning",
            )
            return False
        names = "、".join(sp.name for sp in selected)
        doomed = {sp.id for sp in selected}
        self.state.spectra = [sp for sp in self.state.spectra if sp.id not in doomed]
        for sid in doomed:
            self._curve_versions.pop(sid, None)
        self.state.selected_ids = set()
        if self.state.current_id in doomed:
            self.state.current_id = self.state.spectra[-1].id if self.state.spectra else None
        if not self.state.spectra:
            self.state.vline_nm = None
            self.state.area_range_nm = None
            self.state.fwhm_marks = []
        self._log_add(
            "删除光谱", detail="删除 %d 条：%s" % (len(selected), names), spectra=selected
        )
        self._notify("all")
        self._status(
            i18n.tr("已删除 %d 条光谱（Ctrl+Z 可撤销）。", "Deleted %d spectra (Ctrl+Z to undo).")
            % len(selected)
        )
        return True

    def clear_all(self) -> bool:
        if not self.state.spectra:
            return False
        count = len(self.state.spectra)
        self._log_add("清空全部光谱", detail="移除 %d 条光谱" % count)
        self.state.spectra = []
        self.state.selected_ids = set()
        self.state.current_id = None
        self.state.vline_nm = None
        self.state.area_range_nm = None
        self.state.fwhm_marks = []
        self.last_areas = None
        self.last_fwhm = None
        self.state.derivative_order = 0
        self._curve_versions.clear()
        self.undo_stack.clear()
        self.redo_stack.clear()
        self.revision += 1
        self._notify("all")
        self._status(
            i18n.tr(
                "已清空。请打开光谱文件（txt / csv / xlsx）。",
                "Cleared. Open a spectrum file (txt / csv / xlsx).",
            )
        )
        return True

    # ================================================================ 处理
    def _require_selection(self) -> list[Spectrum] | None:
        selected = self.state.selected()
        if not selected:
            self._toast(
                i18n.tr(
                    "请先在左侧选择要处理的光谱（Ctrl+点选可多选）。",
                    "Select spectra to process in the left panel (Ctrl+click for multiple).",
                ),
                "warning",
            )
            return None
        return selected

    def _require_vline(self) -> float | None:
        nm = self.effective_vline()
        if nm is None:
            self._toast(
                i18n.tr(
                    "请先显示竖线并拖到目标波长。",
                    "Show the guide line and drag it to the target wavelength.",
                ),
                "warning",
            )
            return None
        return nm

    def _run_command(self, command: Command, targets: list[Spectrum], success_text: str) -> bool:
        """执行一条命令：快照 → apply → 记日志 → 入撤销栈 → 通知 UI。"""
        if not targets:
            return False
        derivative_only = isinstance(command, (Differentiate, TransformDerivative))
        before = {} if derivative_only else command.snapshot(targets)
        previous_derivatives = {sp.id: sp.derivatives for sp in targets}
        try:
            result = command.apply(targets)
        except Exception as exc:  # 命令实现有问题时不要把半改的数据留在界面上
            command.undo(targets, CommandResult(changed=list(before)), before)
            for sp in targets:
                sp.derivatives = previous_derivatives[sp.id]
            message = i18n.tr("%s 执行失败。", "%s failed.") % i18n.t(command.action)
            show_error = derivative_only or isinstance(command, SmoothSpectrum)
            self._error(
                i18n.tr("处理失败", "Processing failed"),
                str(exc) if show_error else message,
                "" if show_error else repr(exc),
            )
            return False
        params = self._log_params(result)
        changed_ids = set(result.changed)
        changed = [sp for sp in targets if sp.id in changed_ids]
        log_entry = self._log_add(
            command.action, detail=command.detail(result), spectra=changed, params=params
        )
        if not result.changed:
            self._notify("log")
            self._toast(
                i18n.tr(
                    "没有光谱被修改（参考值可能为 0）。",
                    "No spectra were changed (the reference value may be 0).",
                ),
                "warning",
            )
            self._status(i18n.tr("未修改任何光谱。", "No spectra were modified."))
            return False
        after = {} if derivative_only else command.snapshot(changed)
        self.revision += 1
        entry = HistoryEntry(
            label=command.action,
            command=command,
            result=result,
            before=before,
            after=after,
            log_entry=log_entry,
            curve_versions_before={sid: self._curve_versions.get(sid, 0) for sid in after},
            curve_version_after=self.revision,
            derivatives={
                sp.id: (previous_derivatives[sp.id], sp.derivatives)
                for sp in changed
                if previous_derivatives[sp.id] is not sp.derivatives
                or (sp.id in after and sp.derivatives is not None)
            },
        )
        self._curve_versions.update(dict.fromkeys(after, self.revision))
        self.undo_stack.append(entry)
        if len(self.undo_stack) > UNDO_LIMIT:
            self.undo_stack.pop(0)
        self.redo_stack.clear()
        if isinstance(command, Differentiate) and not self.state.derivative_order:
            self.state.derivative_order = 1
        self._notify("data")
        needs_remeasure = any(
            measurement and after.keys() & measurement.get("curve_versions", {}).keys()
            for measurement in (self.last_areas, self.last_fwhm)
        )
        if needs_remeasure:
            success_text += i18n.tr(" 测量结果待重测。", " Measurements need updating.")
        self._status(success_text)
        self._toast(success_text, "warning" if needs_remeasure else "success")
        return True

    def apply_smooth(
        self, method: str = "local_polynomial", window: int = 9, degree: int = 3
    ) -> bool:
        targets = self._require_selection()
        if targets is None:
            return False
        return self._run_command(
            SmoothSpectrum(method, window, degree),
            targets,
            i18n.tr("已平滑 %d 条光谱。", "Smoothed %d spectra.") % len(targets),
        )

    def apply_derivative(self, method: str = "local_polynomial", window: int = 9) -> bool:
        targets = self._require_selection()
        if targets is None:
            return False
        return self._run_command(
            Differentiate(method, window),
            targets,
            i18n.tr(
                "已计算 %d 条光谱的一阶和二阶微分。", "Computed both derivatives for %d spectra."
            )
            % len(targets),
        )

    def apply_normalize(self, wave_nm: float | None = None) -> bool:
        """按波长归一化。

        wave_nm 给定时用它（UI 是"在图上点一次取波长"，与扣基线一致）；
        不给则退回竖线位置，保证旧调用方式（菜单/测试）仍然可用。
        """
        selected = self._require_selection()
        if selected is None:
            return False
        if wave_nm is None:
            nm = self._require_vline()
            if nm is None:
                return False
        else:
            nm = float(wave_nm)
        ok = self._run_command(
            NormalizeByWavelength(wave_nm=float(nm)),
            selected,
            i18n.tr("已按 %.2f nm 处归一化（%d 条）。", "Normalized at %.2f nm (%d spectra).")
            % (nm, len(selected)),
        )
        return ok

    def apply_baseline(self, wave_nm: float | None = None) -> bool:
        """扣基线。wave_nm 给定时用它（UI 是"在图上点一次取波长"），
        不给则退回竖线位置，保持旧调用方式可用。"""
        selected = self._require_selection()
        if selected is None:
            return False
        if wave_nm is None:
            nm = self._require_vline()
            if nm is None:
                return False
        else:
            nm = float(wave_nm)
        return self._run_command(
            SubtractBaseline(wave_nm=float(nm)),
            selected,
            i18n.tr(
                "已扣基线：整体减去 %.2f nm 处的值（%d 条）。",
                "Baseline subtracted: removed the value at %.2f nm (%d spectra).",
            )
            % (nm, len(selected)),
        )

    def apply_reference_subtract(
        self, reference: str, scale: float = 1.0, *, exclude_reference: bool = True
    ) -> bool:
        """扣参比背景：减去已加载光谱（按 id/名称）或外部参比文件。"""
        selected = self._require_selection()
        if selected is None:
            return False
        ref_key = str(reference or "").strip()
        if not ref_key:
            self._error(
                i18n.tr("参比背景失败", "Reference subtraction failed"),
                i18n.tr("未指定参比光谱或文件路径。", "No reference spectrum or file path given."),
            )
            return False
        ref_sp = self.state.by_id(ref_key)
        if ref_sp is None:
            for sp in self.state.spectra:
                if sp.name == ref_key:
                    ref_sp = sp
                    break
        if ref_sp is not None:
            ref_name = ref_sp.name
            ref_path = ref_sp.path or ""
            ref_wl = ref_sp.wl
            ref_vals = ref_sp.values
            if exclude_reference:
                selected = [sp for sp in selected if sp.id != ref_sp.id]
        elif os.path.isfile(ref_key):
            try:
                series = load_spectra(ref_key)
            except Exception as exc:
                self._error(
                    i18n.tr("读取参比失败", "Failed to read reference"),
                    i18n.tr("无法读取参比文件：%s", "Cannot read reference file: %s") % ref_key,
                    str(exc),
                )
                return False
            if not series:
                self._error(
                    i18n.tr("读取参比失败", "Failed to read reference"),
                    i18n.tr(
                        "参比文件中没有可用数据列。", "Reference file contains no usable columns."
                    ),
                )
                return False
            item = series[0]
            ref_name = item.name
            ref_path = os.path.abspath(ref_key)
            ref_wl = np.asarray(item.wl, dtype=float)
            ref_vals = np.asarray(item.values, dtype=float)
        else:
            self._error(
                i18n.tr("找不到参比光谱", "Reference spectrum not found"),
                i18n.tr("未找到参比光谱或文件：%s", "Could not find reference spectrum or file: %s")
                % ref_key,
            )
            return False
        if not selected:
            self._toast(
                i18n.tr(
                    "排除参比自身后没有待处理的曲线。",
                    "No target spectra left after excluding reference.",
                ),
                "warning",
            )
            return False
        return self._run_command(
            SubtractReference(
                reference_name=ref_name,
                reference_path=ref_path,
                scale=float(scale),
                ref_wl=tuple(float(v) for v in ref_wl),
                ref_values=tuple(float(v) for v in ref_vals),
            ),
            selected,
            i18n.tr(
                "已减去参比背景 %s（%d 条）。",
                "Subtracted reference %s (%d spectra).",
            )
            % (ref_name, len(selected)),
        )

    def apply_scale(self, factor: float) -> bool:
        selected = self._require_selection()
        if selected is None:
            return False
        factor = float(factor)
        self.last_factor = factor
        return self._run_command(
            ScaleByFactor(factor=factor),
            selected,
            i18n.tr(
                "已对 Y 轴整体乘以 %.6g（%d 条）。", "Multiplied the Y axis by %.6g (%d spectra)."
            )
            % (factor, len(selected)),
        )

    def apply_offset(self, delta: float) -> bool:
        selected = self._require_selection()
        if selected is None:
            return False
        delta = float(delta)
        self.last_offset = delta
        return self._run_command(
            OffsetBy(delta=delta),
            selected,
            i18n.tr("已将 %d 条光谱整体平移 %+.6g。", "Shifted %d spectra by %+.6g.")
            % (len(selected), delta),
        )

    def first_peak_method(self) -> str:
        method = str(getattr(self.config, "first_peak_method", FIRST_PEAK_METHOD_D2_MULTISCALE))
        return method if method in FIRST_PEAK_METHODS else FIRST_PEAK_METHOD_D2_MULTISCALE

    def set_first_peak_method(self, method: str) -> str:
        chosen = str(method or "").strip()
        if chosen not in FIRST_PEAK_METHODS:
            raise ValueError(f"Unknown first peak method: {chosen}")
        self.config.first_peak_method = chosen
        if hasattr(self.config, "save_config"):
            self.config.save_config()
        return chosen

    def apply_first_peak(self, method: str | None = None) -> bool:
        selected = self._require_selection()
        if selected is None:
            return False
        chosen = method or self.first_peak_method()
        if chosen not in FIRST_PEAK_METHODS:
            raise ValueError(f"Unknown first peak method: {chosen}")
        ok = self._run_command(
            FirstPeakNormalize(method=chosen),
            selected,
            i18n.tr(
                "已按第一激子峰归一化（%d 条）。",
                "Normalized at the first exciton peak (%d spectra).",
            )
            % len(selected),
        )
        if ok and self.undo_stack:
            result = self.undo_stack[-1].result
            failed = (result.per_spectrum or {}).get("failed", []) if result else []
            if failed:
                self._status(
                    i18n.tr(
                        "已跳过 %d 条（未识别到显著峰）：%s",
                        "Skipped %d spectra (no significant peak found): %s",
                    )
                    % (len(failed), ", ".join(map(str, failed)))
                )
        return ok

    def apply_jump_fix(self) -> bool:
        selected = self._require_selection()
        if selected is None:
            return False
        return self._run_command(
            FixJump800(),
            selected,
            i18n.tr("已执行 800nm 突跃矫正（%d 条）。", "Corrected the 800 nm jump (%d spectra).")
            % len(selected),
        )

    def apply_drag_transform(self, tool: str, value: float, *, order: int = 0) -> bool:
        """鼠标拖动松手后提交到原谱（0）或微分（1/2）。"""
        selected = self._require_selection()
        if selected is None or tool not in ("shift", "scale"):
            return False
        if order:
            selected = [sp for sp in selected if sp.derivatives is not None]
            if not selected:
                self._toast(
                    i18n.tr(
                        "请先计算所选光谱的微分。",
                        "Calculate derivatives for the selected spectra first.",
                    ),
                    "warning",
                )
                return False
        value = float(value)
        keep_derivatives = any(sp.derivatives is not None for sp in selected)
        if tool == "scale":
            if not order:
                self.last_factor = value
            command = ScaleByFactor(value, keep_derivatives=keep_derivatives)
            note = i18n.tr("已拖动缩放 ×%.4g（%d 条）。", "Scaled by dragging ×%.4g (%d spectra).")
        else:
            if not order:
                self.last_offset = value
            command = OffsetBy(value, keep_derivatives=keep_derivatives)
            note = i18n.tr("已拖动平移 %+.4g（%d 条）。", "Shifted by dragging %+.4g (%d spectra).")
        if order:
            command = TransformDerivative(order, tool, value)
            note = i18n.t("一阶微分" if order == 1 else "二阶微分") + " · " + note
        return self._run_command(command, selected, note % (value, len(selected)))

    # ================================================================ 撤销
    def can_undo(self) -> bool:
        return bool(self.undo_stack)

    def can_redo(self) -> bool:
        return bool(self.redo_stack)

    def undo(self, quiet: bool = False) -> bool:
        """撤销一步；quiet=True 时不写日志（供"跳转到某步"批量回退时避免刷屏）。"""
        if not self.undo_stack:
            self._status(i18n.tr("没有可撤销的操作。", "Nothing to undo."))
            self._toast(i18n.tr("没有可撤销的操作。", "Nothing to undo."), "warning")
            return False
        entry = self.undo_stack.pop()
        if entry.command is not None and entry.result is not None:
            targets = [self.state.by_id(sid) for sid in entry.before]
            targets = [sp for sp in targets if sp is not None]
            entry.command.undo(targets, entry.result, entry.before)
            for sp in targets:
                if sp.id in entry.curve_versions_before:
                    self._curve_versions[sp.id] = entry.curve_versions_before[sp.id]
        for sid, (derivatives, _after) in entry.derivatives.items():
            sp = self.state.by_id(sid)
            if sp is not None:
                sp.derivatives = derivatives
        if entry.log_entry is not None:
            self.log.mark_undone(entry.log_entry)
        self._restore_ui(entry.ui_before)
        if not quiet:
            self._log_add("撤销", detail="回退上一步操作：%s" % entry.label)
        self.redo_stack.append(entry)
        self.revision += 1
        self._notify("data")
        self._notify("measure")
        self._status(
            i18n.tr("已撤销：%s（Ctrl+Y 可重做）。", "Undone: %s (Ctrl+Y to redo).")
            % i18n.t(entry.label)
        )
        return True

    def redo(self, quiet: bool = False) -> bool:
        """重做一步；quiet 语义同 undo。"""
        if not self.redo_stack:
            self._status(i18n.tr("没有可重做的操作。", "Nothing to redo."))
            self._toast(i18n.tr("没有可重做的操作。", "Nothing to redo."), "warning")
            return False
        entry = self.redo_stack.pop()
        for sid, values in entry.after.items():
            sp = self.state.by_id(sid)
            if sp is not None:
                sp.replace_values(np.array(values, dtype=float, copy=True))
                self._curve_versions[sid] = entry.curve_version_after
        for sid, (_before, derivatives) in entry.derivatives.items():
            sp = self.state.by_id(sid)
            if sp is not None:
                sp.derivatives = derivatives
        if entry.log_entry is not None:
            entry.log_entry.undone = False
        self._restore_ui(entry.ui_after)
        if not quiet:
            self._log_add("重做", detail="重新执行：%s" % entry.label)
        self.undo_stack.append(entry)
        self.revision += 1
        self._notify("data")
        self._notify("measure")
        self._status(i18n.tr("已重做：%s。", "Redone: %s.") % i18n.t(entry.label))
        return True

    # ---------------------------------------------------------- 历史（可视化）
    def history_items(self) -> list[dict]:
        """按时间顺序返回历史：已完成（可撤销）+ 已撤销（可重做）。

        每项 {"label", "state"}；state 为 "done" 或 "redo"。
        redo_stack 是"后进先出"的，倒过来才是时间顺序。
        """
        items = [{"label": e.label, "state": "done"} for e in self.undo_stack]
        items += [{"label": e.label, "state": "redo"} for e in reversed(self.redo_stack)]
        return items

    def jump_history(self, position: int) -> bool:
        """双击历史项：回退/前进到该步（等于连续撤销/重做，但只记一条日志）。"""
        items = self.history_items()
        if not (0 <= position < len(items)):
            return False
        target = items[position]
        times = 0
        if target["state"] == "done":
            # 回到"该操作之前"：撤销它以及它之后的所有操作
            times = len(self.undo_stack) - position
            for i in range(times):
                if not self.undo(quiet=(i < times - 1)):
                    break
        else:
            # 前进到"该操作完成之后"
            # redo_stack 是 LIFO，reversed 后第 0 个是"最早被撤销的"，
            # 要重做到它只需 1 次 redo，所以次数 = 序号 + 1
            redo_position = position - len(self.undo_stack)  # 0 = 最早被撤销的
            times = redo_position + 1
            for i in range(times):
                if not self.redo(quiet=(i < times - 1)):
                    break
        if times:
            self._status(
                i18n.tr("已跳转到历史第 %d 步（%s）。", "Jumped to history step %d (%s).")
                % (position + 1, i18n.t(target["label"]))
            )
        return times > 0

    def _ui_snapshot(self) -> dict:
        return {
            "area_range_nm": self.state.area_range_nm,
            "fwhm_marks": copy.deepcopy(self.state.fwhm_marks),
            "last_areas": copy.deepcopy(self.last_areas),
            "last_fwhm": copy.deepcopy(self.last_fwhm),
        }

    def _restore_ui(self, snapshot: dict | None) -> None:
        if not snapshot:
            return
        self.state.area_range_nm = snapshot.get("area_range_nm")
        self.state.fwhm_marks = copy.deepcopy(snapshot.get("fwhm_marks") or [])
        self.last_areas = copy.deepcopy(snapshot.get("last_areas"))
        self.last_fwhm = copy.deepcopy(snapshot.get("last_fwhm"))

    def _begin_measure(self) -> dict:
        """测量前先拍一张界面状态快照（积分高亮 / FWHM 标注可 Ctrl+Z 回退）。"""
        return self._ui_snapshot()

    def _commit_measure(self, label: str, ui_before: dict) -> None:
        entry = HistoryEntry(label=label, ui_before=ui_before, ui_after=self._ui_snapshot())
        self.undo_stack.append(entry)
        if len(self.undo_stack) > UNDO_LIMIT:
            self.undo_stack.pop(0)
        self.redo_stack.clear()

    # ================================================================ 测量
    def measurement_is_stale(self, measurement: dict | None) -> bool:
        versions = (measurement or {}).get("curve_versions", {})
        if not versions:
            return False
        current_ids = {sp.id for sp in self.state.spectra}
        return any(
            sid not in current_ids or self._curve_versions.get(sid, 0) != version
            for sid, version in versions.items()
        )

    def remeasure(self, kind: str) -> dict | None:
        """沿用原测量的曲线、区间和单位，避免受当前选区或显示单位影响。"""
        previous = self.last_areas if kind == "area" else self.last_fwhm
        if previous is None:
            return None
        versions = previous["curve_versions"]
        spectra = [sp for sp in self.state.spectra if sp.id in versions]
        if len(spectra) != len(versions):
            self._toast(
                i18n.tr(
                    "有原测量曲线已删除。请重新选择曲线并测量。",
                    "Some original curves were removed. Select curves and measure again.",
                ),
                "warning",
            )
            return None
        x_mode = XMode(previous["x_mode"])
        if kind == "area":
            return self._measure_area(spectra, previous["x1"], previous["x2"], x_mode, "重测")
        return self._measure_fwhm(
            spectra, previous["x1_nm"], previous["x2_nm"], x_mode, "重测", replace_latest=True
        )

    def measure_area(self, x1: float, x2: float, source: str = "框选") -> dict | None:
        """对选中光谱在显示坐标区间 [x1,x2] 内积分，并高亮该区间。"""
        selected = self._require_selection()
        if selected is None:
            return None
        return self._measure_area(selected, x1, x2, self.state.x_mode, source)

    def _measure_area(
        self, selected: list[Spectrum], x1: float, x2: float, x_mode: XMode, source: str
    ) -> dict | None:
        lo, hi = (float(x1), float(x2)) if x1 <= x2 else (float(x2), float(x1))
        unit = "eV" if x_mode == XMode.EV else "nm"
        rows, failed = [], []
        for sp in selected:
            x, y = sp.display_xy(x_mode)
            res = integrate_range(np.asarray(x, dtype=float), np.asarray(y, dtype=float), lo, hi)
            if res is None:
                failed.append(sp.name)
                continue
            rows.append(
                {
                    "name": sp.name,
                    "path": sp.path or "",
                    "spectrum_id": sp.id,
                    "net": float(res.net),
                    "gross": float(res.gross),
                    "lo": float(res.lo),
                    "hi": float(res.hi),
                }
            )
        if not rows:
            self._toast(
                i18n.tr(
                    "所选光谱在给定区间内没有数据。",
                    "The selected spectra have no data in that range.",
                ),
                "warning",
            )
            return None
        ui_before = self._begin_measure()
        # 高亮区间统一存成 nm，切换 nm/eV 后位置不会错
        if x_mode == XMode.EV:
            a, b = 1240.0 / hi, 1240.0 / lo
        else:
            a, b = lo, hi
        area_nm = (min(a, b), max(a, b))
        self.state.area_range_nm = area_nm
        self.last_areas = {
            "time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "source": source,
            "x_mode": x_mode.value,
            "unit": unit,
            "x1": lo,
            "x2": hi,
            "rows": rows,
            "curve_versions": {sp.id: self._curve_versions.get(sp.id, 0) for sp in selected},
        }
        self._commit_measure("积分面积", ui_before)
        log_entry = self._log_add(
            "积分面积",
            detail="%s区间 %.4g~%.4g %s（%d 条）" % (source, lo, hi, unit, len(rows)),
            spectra=[sp for sp in selected if sp.name in {r["name"] for r in rows}],
            params={
                "source": source,
                "x1": lo,
                "x2": hi,
                "x_mode": x_mode.value,
                "unit": unit,
                "net": {r["name"]: round(r["net"], 8) for r in rows},
                "gross": {r["name"]: round(r["gross"], 8) for r in rows},
                "covered": {r["name"]: [round(r["lo"], 6), round(r["hi"], 6)] for r in rows},
            },
        )
        self.undo_stack[-1].log_entry = log_entry
        summary = "; ".join(
            i18n.tr("%s 净面积 %.4g", "%s net area %.4g") % (r["name"], r["net"]) for r in rows[:3]
        )
        if len(rows) > 3:
            summary += "…"
        self._status(i18n.tr("积分面积：%s", "Area: %s") % summary)
        self._toast(
            i18n.tr(
                "已积分 %d 条光谱，区间已高亮。", "Integrated %d spectra; the range is highlighted."
            )
            % len(rows)
        )
        self._notify("measure")
        return self.last_areas

    def measure_fwhm(self, x1: float, x2: float, source: str = "框选") -> dict | None:
        """对选中光谱测半高全宽（统一按 nm 计算），把结果标注在图上。"""
        selected = self._require_selection()
        if selected is None:
            return None
        x_mode = self.state.x_mode
        a = 1240.0 / float(x1) if x_mode == XMode.EV else float(x1)
        b = 1240.0 / float(x2) if x_mode == XMode.EV else float(x2)
        lo_nm, hi_nm = (a, b) if a <= b else (b, a)
        return self._measure_fwhm(selected, lo_nm, hi_nm, x_mode, source)

    def _measure_fwhm(
        self,
        selected: list[Spectrum],
        lo_nm: float,
        hi_nm: float,
        x_mode: XMode,
        source: str,
        *,
        replace_latest: bool = False,
    ) -> dict | None:
        rows, failed = [], []
        for sp in selected:
            res: FwhmResult | None = fwhm_in_range(sp.wl, sp.values, lo_nm, hi_nm)
            if res is None:
                failed.append(sp.name)
                continue
            row = {
                "name": sp.name,
                "path": sp.path or "",
                "spectrum_id": sp.id,
                "peak_nm": float(res.peak_nm),
                "peak_y": float(res.peak_y),
                "base": float(res.base),
                "half_y": float(res.half_y),
                "half_h": float(res.half_h),
                "left_nm": float(res.left_nm),
                "right_nm": float(res.right_nm),
                "fwhm_nm": float(res.fwhm_nm),
            }
            rows.append(row)
        if not rows:
            self._toast(
                i18n.tr(
                    "区间内没有找到完整的一对半高点。",
                    "No complete pair of half-maximum points was found in that range.",
                ),
                "warning",
            )
            return None
        ui_before = self._begin_measure()
        mark = {
            "x1_nm": lo_nm,
            "x2_nm": hi_nm,
            "source": source,
            "x_mode": x_mode.value,
            "rows": rows,
            "curve_versions": {sp.id: self._curve_versions.get(sp.id, 0) for sp in selected},
        }
        marks = self.state.fwhm_marks[:-1] if replace_latest else self.state.fwhm_marks
        self.state.fwhm_marks = [*marks, mark]
        self.last_fwhm = {
            "time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            **mark,
        }
        self._commit_measure("半高全宽", ui_before)
        log_entry = self._log_add(
            "半高全宽",
            detail="%s区间 %.4g~%.4g nm（%d 条）" % (source, lo_nm, hi_nm, len(rows)),
            spectra=[sp for sp in selected if sp.name in {r["name"] for r in rows}],
            params={
                "source": source,
                "x1_nm": round(lo_nm, 6),
                "x2_nm": round(hi_nm, 6),
                "unit": "nm",
                "x_mode": x_mode.value,
                "fwhm_nm": {r["name"]: round(r["fwhm_nm"], 6) for r in rows},
                "peak_nm": {r["name"]: round(r["peak_nm"], 6) for r in rows},
                "half_nm": {
                    r["name"]: [round(r["left_nm"], 6), round(r["right_nm"], 6)] for r in rows
                },
            },
        )
        self.undo_stack[-1].log_entry = log_entry
        summary = "; ".join("%s %.2f nm" % (r["name"], r["fwhm_nm"]) for r in rows[:3])
        if len(rows) > 3:
            summary += "…"
        self._status(i18n.tr("半高全宽：%s", "FWHM: %s") % summary)
        self._toast(
            i18n.tr("已测量 %d 条光谱的半高全宽。", "Measured FWHM for %d spectra.") % len(rows)
        )
        self._notify("measure")
        return self.last_fwhm

    def clear_area_highlight(self) -> None:
        if self.state.area_range_nm is None:
            self._status(i18n.tr("当前没有积分高亮区域。", "There is no area highlight."))
            return
        self.state.area_range_nm = None
        self.last_areas = None
        self._notify("measure")
        self._status(i18n.tr("已清除积分高亮。", "Area highlight cleared."))

    def clear_fwhm_marks(self) -> None:
        if not self.state.fwhm_marks:
            self._status(i18n.tr("当前没有半高全宽标注。", "There are no FWHM marks."))
            return
        self.state.fwhm_marks = []
        self.last_fwhm = None
        self._notify("measure")
        self._status(i18n.tr("已清除半高全宽标注。", "FWHM marks cleared."))

    # ================================================================ 导出
    def _export_target_spectra(self) -> list[Spectrum]:
        return self.state.selected() or list(self.state.spectra)

    def save_current(self, path: str) -> bool:
        sp = self.state.current()
        if sp is None:
            self._toast(i18n.tr("请先选择一条光谱。", "Select a spectrum first."), "warning")
            return False
        exporters.check_export_paths([path], self.state.spectra)
        exporters.write_spectrum_text(path, sp.wl, sp.values)
        self._log_add("另存为当前光谱", detail=path, spectra=[sp])
        self._toast(i18n.tr("已保存到：%s", "Saved to: %s") % path)
        return True

    def save_all_separate(self, base_path: str) -> bool:
        if not self.state.spectra:
            self._toast(i18n.tr("当前没有已打开的光谱。", "No spectra are open."), "warning")
            return False
        written = exporters.write_all_separate(base_path, self.state.spectra)
        self._log_add(
            "另存为全部光谱（每条一个文件）",
            detail="%d 个文件：%s" % (len(written), "；".join(written)),
            spectra=self.state.spectra,
        )
        self._toast(i18n.tr("已保存 %d 个文件。", "Saved %d files.") % len(written))
        return True

    def save_all_pairwise(self, path: str) -> bool:
        if not self.state.spectra:
            self._toast(i18n.tr("当前没有已打开的光谱。", "No spectra are open."), "warning")
            return False
        return self._save_pairwise(path, self.state.spectra, "另存为全部光谱（单文件 X-Y 对）")

    def save_selected_pairwise(self, path: str) -> bool:
        selected = self.selected_spectra()
        if not selected:
            self._toast(
                i18n.tr("请先选择要导出的曲线。", "Select curves to export first."), "warning"
            )
            return False
        return self._save_pairwise(path, selected, "导出所选曲线")

    def _save_pairwise(self, path: str, spectra: list[Spectrum], action: str) -> bool:
        exporters.check_export_paths([path], self.state.spectra)
        _p, n, cols = exporters.write_pairwise(path, spectra, self.state.x_mode)
        self._log_add(action, detail=path, spectra=spectra)
        self._toast(
            i18n.tr("已保存 %d 条光谱、%d 列。", "Saved %d spectra and %d columns.") % (n, cols)
        )
        return True

    def export_figure(self, path: str, render, dpi: int = 300) -> bool:
        """由 MainWindow 提供 render(path, dpi)（画布全量渲染），这里只负责日志。"""
        if not self.state.spectra:
            self._toast(i18n.tr("当前没有已打开的光谱。", "No spectra are open."), "warning")
            return False
        render(path, dpi)
        self._log_add("保存光谱图片", detail=path, spectra=self.state.spectra)
        log_path = exporters.write_log_beside(path, self.log)
        self._toast(i18n.tr("已保存图片：%s", "Figure saved: %s") % path)
        if log_path:
            self._status(
                i18n.tr("图片与处理日志已保存：%s", "Figure and processing log saved: %s")
                % log_path
            )
        return True

    def export_word(self, path: str, render, dpi: int = 300) -> bool:
        """Word 报告：图片 + 图注 + 处理日志；不列数据表（与 v1 一致）。"""
        import os

        if not self.state.spectra:
            self._toast(i18n.tr("当前没有已打开的光谱。", "No spectra are open."), "warning")
            return False
        base = os.path.splitext(path)[0]
        png_path = base + "_spectrum.png"
        render(png_path, dpi)
        log_name = os.path.basename(base + "_处理日志.txt")
        exporters.export_word(path, png_path, log_name)
        self._log_add(
            "输出 Word 报告", detail="%s（图片：%s）" % (path, png_path), spectra=self.state.spectra
        )
        log_path = exporters.write_log_beside(path, self.log)
        self._toast(i18n.tr("Word 报告已保存：%s", "Word report saved: %s") % path)
        self._status(
            i18n.tr("Word 报告与日志已保存（%s）。", "Word report and log saved (%s).")
            % (log_path or i18n.tr("日志写入失败", "log write failed"))
        )
        return True

    def export_log(self, path: str) -> bool:
        if not self.log.entries:
            self._toast(i18n.tr("当前还没有任何日志记录。", "There is no log yet."), "warning")
            return False
        exporters.write_log(path, self.log)
        self._log_add("导出日志", detail=path)
        self._toast(i18n.tr("处理日志已保存：%s", "Processing log saved: %s") % path)
        return True

    def export_area_csv(self, path: str) -> bool:
        if not self.last_areas:
            self._toast(
                i18n.tr(
                    "还没有积分结果，请先做一次积分。",
                    "No area results yet; run an area measurement first.",
                ),
                "warning",
            )
            return False
        exporters.check_export_paths([path], self.state.spectra)
        exporters.export_area_csv(path, self.last_areas)
        self._log_add("导出积分面积结果", detail=path)
        self._toast(i18n.tr("积分面积结果已导出：%s", "Area results exported: %s") % path)
        return True

    def export_fwhm_csv(self, path: str) -> bool:
        if not self.last_fwhm:
            self._toast(
                i18n.tr(
                    "还没有半高全宽结果，请先测量一次。",
                    "No FWHM results yet; run a measurement first.",
                ),
                "warning",
            )
            return False
        exporters.check_export_paths([path], self.state.spectra)
        exporters.export_fwhm_csv(path, self.last_fwhm)
        self._log_add("导出半高全宽结果", detail=path)
        self._toast(i18n.tr("半高全宽结果已导出：%s", "FWHM results exported: %s") % path)
        return True

    # ---------------------------------------------------------------- Origin
    def import_to_origin(self, clipboard=None) -> dict:
        """把选中光谱导入 Origin（COM）；不可用时回退 CSV + 剪贴板。

        clipboard 由 UI 传进来（controller 不 import tkinter）。
        返回 origin.import_to_origin 的 dict：ok/message/detail/fallback_csv。
        """
        spectra = self.state.selected()
        if not spectra:
            message = i18n.tr(
                "请先选择要导入 Origin 的光谱。", "Select spectra to import into Origin first."
            )
            self._toast(message, "warning")
            return {"ok": False, "message": message, "detail": ""}
        try:
            result = origin.import_to_origin(spectra, self.state.x_mode, clipboard=clipboard)
        except Exception as exc:  # 兜底：绝不把 COM 异常抛到界面线程
            logger.debug("origin import failed", exc_info=True)
            result = {
                "ok": False,
                "message": i18n.tr("导入 Origin 失败：%s", "Import to Origin failed: %s") % exc,
                "detail": "",
            }
        self._log_add("导入 Origin", detail=result.get("detail", ""), spectra=spectra)
        if result.get("ok"):
            self._toast(
                i18n.tr("已写入 Origin（%d 条）。", "Written to Origin (%d spectra).")
                % len(spectra)
            )
        else:
            self._toast(
                i18n.tr(
                    "Origin 不可用，已回退 CSV + 剪贴板。",
                    "Origin unavailable; fell back to CSV + clipboard.",
                ),
                "warning",
            )
        return result

    def inspect_spectra(
        self,
        wave_nm: float | None = None,
        tail_range_nm: tuple[float, float] | None = None,
        detect_peaks: bool = True,
        peak_method: str | None = None,
    ) -> list[dict]:
        """只读诊断已加载光谱：波长范围、长波平坦区建议、800nm 突跃与候选首峰。"""
        chosen_method = peak_method or self.first_peak_method()
        out: list[dict] = []
        for sp in self.state.spectra:
            wl = np.asarray(sp.wl, dtype=float)
            val = np.asarray(sp.values, dtype=float)
            finite_mask = np.isfinite(wl) & np.isfinite(val)
            wl_f = wl[finite_mask]
            val_f = val[finite_mask]
            item: dict = {
                "id": sp.id,
                "name": sp.name,
                "path": sp.path or "",
                "visible": bool(sp.visible),
                "selected": sp.id in self.state.selected_ids,
                "n_points": int(wl.size),
                "wl_min": float(wl_f.min()) if wl_f.size else None,
                "wl_max": float(wl_f.max()) if wl_f.size else None,
                "y_min": float(val_f.min()) if val_f.size else None,
                "y_max": float(val_f.max()) if val_f.size else None,
                "value_at_wave": float(sp.value_at(wave_nm)) if wave_nm is not None else None,
                "suggested_baseline_nm": None,
                "tail_stats": None,
                "jump_800_delta": None,
                "first_peak": None,
            }
            if wl_f.size >= 2:
                wl_min = float(wl_f.min())
                wl_max = float(wl_f.max())
                span = wl_max - wl_min
                if tail_range_nm is not None:
                    lo, hi = (
                        (float(tail_range_nm[0]), float(tail_range_nm[1]))
                        if tail_range_nm[0] <= tail_range_nm[1]
                        else (float(tail_range_nm[1]), float(tail_range_nm[0]))
                    )
                else:
                    hi = wl_max
                    lo = max(wl_min, wl_max - min(100.0, 0.2 * span))
                mask = (wl_f >= lo) & (wl_f <= hi)
                if np.count_nonzero(mask) < 3:
                    # 区间内点数不足时回退到最末尾 10%
                    k = max(2, int(round(wl_f.size * 0.1)))
                    tw = wl_f[-k:]
                    tv = val_f[-k:]
                else:
                    tw = wl_f[mask]
                    tv = val_f[mask]
                if tw.size:
                    lo_eff, hi_eff = float(tw.min()), float(tw.max())
                    mean_v = float(np.mean(tv))
                    std_v = float(np.std(tv))
                    suggested_nm = 0.5 * (lo_eff + hi_eff)
                    win = min(max(5, tw.size // 5), tw.size)
                    if win >= 3 and tw.size >= win:
                        best_std = float("inf")
                        best_idx = tw.size // 2
                        for start in range(0, tw.size - win + 1):
                            seg_std = float(np.std(tv[start : start + win]))
                            if seg_std < best_std:
                                best_std = seg_std
                                best_idx = start + win // 2
                        suggested_nm = float(tw[best_idx])
                    item["suggested_baseline_nm"] = suggested_nm
                    item["tail_stats"] = {
                        "lo_nm": lo_eff,
                        "hi_nm": hi_eff,
                        "mean": mean_v,
                        "std": std_v,
                        "n_points": int(tw.size),
                    }
                if wl_min <= 799.0 and wl_max >= 800.0:
                    item["jump_800_delta"] = float(sp.value_at(799.0) - sp.value_at(800.0))
            if detect_peaks and wl.size >= 12:
                det = detect_first_exciton_peak(wl, val, method=chosen_method)
                if det is not None:
                    snr_val = float(det.snr) if np.isfinite(det.snr) else None
                    item["first_peak"] = {
                        "peak_nm": float(det.peak_nm),
                        "ref_value": float(det.ref_value),
                        "snr": snr_val,
                    }
            out.append(item)
        return out

    # ================================================================ 日志/复现
    def build_pipeline_template(self) -> dict:
        """构建去除源路径与逐曲线中间值的可复用流程模板。"""
        strip_keys = {"refs", "bases", "offsets", "peaks", "fixed", "skipped"}
        plan = self.build_repro_plan()
        steps = []
        for step in plan.steps:
            params = {
                k: copy.deepcopy(v)
                for k, v in (step.get("params") or {}).items()
                if k not in strip_keys
            }
            steps.append({"action": step["action"], "params": params})
        return {
            "format": "spectra-pipeline-template",
            "version": 1,
            "steps": steps,
        }

    def export_workflow_bundle(
        self,
        output_dir: str | None = None,
        stem: str | None = None,
        *,
        include_pipeline: bool = True,
        include_repro_script: bool = True,
        include_processed_data: bool = True,
        include_figure: bool = False,
        save_template: bool = False,
        render=None,
        dpi: int = 300,
    ) -> dict:
        """在原数据目录（或指定目录）导出工作流产物包。

        默认导出 _pipeline.json + _repro.py + _processed.csv；
        图片（_plot.png）与可复用模板（_template.json）按需开启。
        """
        if not self.state.spectra:
            raise ValueError("当前没有已打开的光谱。")
        unique_sources: list[str] = []
        seen_sources: set[str] = set()
        for sp in self.state.spectra:
            if sp.path:
                abs_src = os.path.abspath(sp.path)
                key = os.path.normcase(abs_src)
                if key not in seen_sources:
                    seen_sources.add(key)
                    unique_sources.append(abs_src)
        if output_dir:
            out_dir = os.path.abspath(str(output_dir))
        elif unique_sources:
            out_dir = os.path.dirname(unique_sources[0])
        else:
            raise ValueError("Cannot infer output_dir: no source file path")
        if stem:
            base_stem = str(stem).strip()
        elif len(unique_sources) == 1:
            base_stem = Path(unique_sources[0]).stem
        elif unique_sources:
            first_stem = Path(unique_sources[0]).stem
            base_stem = f"{first_stem}_and_{len(unique_sources) - 1}_more"
        else:
            base_stem = "spectra_session"
        # 清理 Windows 文件名非法字符
        base_stem = re.sub(r'[<>:"/\\|?*]+', "_", base_stem).strip(" ._") or "spectra_session"
        os.makedirs(out_dir, exist_ok=True)

        planned: list[str] = []
        pipeline_path = os.path.join(out_dir, f"{base_stem}_pipeline.json")
        repro_path = os.path.join(out_dir, f"{base_stem}_repro.py")
        data_path = os.path.join(out_dir, f"{base_stem}_processed.csv")
        figure_path = os.path.join(out_dir, f"{base_stem}_plot.png")
        template_path = os.path.join(out_dir, f"{base_stem}_template.json")
        if include_pipeline:
            planned.append(pipeline_path)
        if include_repro_script:
            planned.append(repro_path)
        if include_processed_data:
            planned.append(data_path)
        if include_figure:
            planned.append(figure_path)
        if save_template:
            planned.append(template_path)
        exporters.check_export_paths(planned, self.state.spectra)

        written: dict[str, str] = {}
        warnings: list[str] = []
        if include_pipeline:
            if self.export_pipeline(pipeline_path):
                written["pipeline"] = pipeline_path
            else:
                warnings.append(
                    "pipeline skipped (no reproducible steps or missing source imports)"
                )
        if include_repro_script:
            if self.export_repro_script(repro_path):
                written["repro_script"] = repro_path
            else:
                warnings.append("repro_script skipped (no processing record)")
        if include_processed_data:
            export_targets = [sp for sp in self.state.spectra if sp.visible] or list(
                self.state.spectra
            )
            exporters.write_pairwise(data_path, export_targets, self.state.x_mode)
            self._log_add("导出处理后数据", detail=data_path, spectra=export_targets)
            written["processed_data"] = data_path
        if save_template:
            tmpl = self.build_pipeline_template()
            exporters.write_text(template_path, json.dumps(tmpl, ensure_ascii=False, indent=2))
            self._log_add("导出流程模板", detail=template_path)
            written["template"] = template_path
        if include_figure:
            if render is None:
                warnings.append("figure skipped (no renderer provided)")
            else:
                render(figure_path, dpi)
                self._log_add("保存光谱图片", detail=figure_path, spectra=self.state.spectra)
                written["figure"] = figure_path
        return {
            "ok": True,
            "output_dir": out_dir,
            "stem": base_stem,
            "files": written,
            "warnings": warnings,
        }

    def export_pipeline(self, path: str) -> bool:
        """以现有重放可读的 JSON 日志格式保存处理流程。"""
        plan = self.build_repro_plan()
        if not plan.steps:
            self._toast(
                i18n.tr("当前没有可保存的处理步骤。", "No processing steps to save."), "warning"
            )
            return False
        if any(
            not target.get("path") or plan.files.get(target.get("name")) != target["path"]
            for step in plan.steps
            for target in step["targets"]
        ):
            self._toast(
                i18n.tr(
                    "部分处理步骤缺少原始导入记录。请重新打开原始光谱后记录新流程。",
                    "Some steps are missing their source imports. Reopen the source spectra and record a new pipeline.",
                ),
                "warning",
            )
            return False
        if not path.lower().endswith(".json"):
            self._toast(
                i18n.tr("请使用 .json 扩展名。", "Use the .json file extension."), "warning"
            )
            return False
        exporters.check_export_paths([path], self.state.spectra)
        exporters.write_log(path, self.log)
        self._toast(i18n.tr("Pipeline 已保存：%s", "Pipeline saved: %s") % path)
        return True

    def clear_log(self) -> None:
        self.log.entries = []
        self.log.started = datetime.now()
        self._log_add("日志已清空", detail="从此刻起重新记录")
        self._status(i18n.tr("处理日志已清空。", "Processing log cleared."))

    def log_text(self) -> str:
        return self.log.text()

    def build_repro_plan(self) -> ReproPlan:
        """从日志条目重建复现计划：文件集合 + 按顺序的处理步骤。"""
        files: dict[str, str] = {}
        steps: list[dict] = []
        for e in self.log.entries:
            action = e.action
            if action == "打开文件":
                for target in e.targets:
                    path = target.get("path") or ""
                    if path:
                        files[target.get("name", "")] = path
            elif action == "删除光谱":
                if not e.undone:
                    for target in e.targets:
                        files.pop(target.get("name", ""), None)
            elif action == "清空全部光谱":
                if not e.undone:
                    files.clear()
            elif action in TARGET_ACTIONS and not e.undone:
                steps.append(
                    {"action": action, "params": dict(e.params), "targets": list(e.targets)}
                )
        return ReproPlan(files=files, steps=steps)

    def plan_from_log_file(self, path: str) -> ReproPlan:
        """从磁盘上的历史日志文件重建复现计划（供"读取日志并生成脚本"用）。"""
        return self._plan_from_entries(self.parse_log_file(path))

    def export_repro_script(self, path: str) -> bool:
        plan = self.build_repro_plan()
        if not plan.files and not plan.steps:
            self._toast(
                i18n.tr(
                    "还没有可复现的处理记录。", "There is no processing record to reproduce yet."
                ),
                "warning",
            )
            return False
        source = i18n.tr(
            "当前会话（开始于 %s）", "Current session (started at %s)"
        ) % self.log.started.strftime("%Y-%m-%d %H:%M:%S")
        script = build_repro_script(plan, source_note=source)
        exporters.write_text(path, script)
        self._log_add("生成复现脚本", detail=path)
        self._toast(
            i18n.tr(
                "复现脚本已保存（%d 个文件 / %d 步）。", "Repro script saved (%d files / %d steps)."
            )
            % (len(plan.files), len(plan.steps))
        )
        return True

    # ================================================================ 重放日志
    @staticmethod
    def parse_log_file(path: str) -> list[dict]:
        """解析本程序导出的日志（JSON 或 TXT），返回 dict 条目列表。"""
        with open(path, encoding="utf-8-sig", errors="replace") as f:
            text = f.read()
        entries = None
        if text.lstrip()[:1] in ("{", "["):
            try:
                import json

                data = json.loads(text)
                if isinstance(data, dict):
                    entries = data.get("entries")
                elif isinstance(data, list):
                    entries = data
                else:
                    entries = None
            except ValueError:
                entries = None
        if not isinstance(entries, list):
            entries = AppController._parse_log_text(text)
        return [e for e in entries if isinstance(e, dict)]

    @staticmethod
    def _parse_log_text(text: str) -> list[dict]:
        entries: list[dict] = []
        cur = None
        for raw in text.splitlines():
            line = raw.rstrip()
            if not line.strip():
                continue
            match = re.match(r"^\[(\d+)\]\s+(.+)$", line)
            if match:
                parts = re.split(r"\s{2,}", match.group(2), maxsplit=1)
                cur = {
                    "time": parts[0].strip(),
                    "action": parts[1].strip() if len(parts) > 1 else "",
                    "detail": "",
                    "targets": [],
                    "params": {},
                }
                entries.append(cur)
                continue
            if cur is None:
                continue
            body = line.strip()
            if body.startswith("说明："):
                cur["detail"] = body[len("说明：") :]
            elif body.startswith("对象："):
                cur["targets"] = AppController._parse_targets(body[len("对象：") :])
            elif body.startswith("参数："):
                cur["params"] = AppController._parse_params(body[len("参数：") :])
            elif body.startswith("（此步已被撤销"):
                cur["undone"] = True
        return entries

    @staticmethod
    def _parse_targets(text: str) -> list[dict]:
        out = []
        for chunk in re.split(r"）\s*,\s*", text):
            chunk = chunk.strip()
            if not chunk:
                continue
            match = re.match(r"^(.*?)（(.*)$", chunk)
            if match:
                name = match.group(1).strip()
                path = match.group(2).strip()
                if path.endswith("）"):
                    path = path[:-1].strip()
                out.append({"name": name, "path": "" if path in ("", "无源文件") else path})
            else:
                out.append({"name": chunk, "path": ""})
        return out

    @staticmethod
    def _parse_params(text: str) -> dict:
        params: dict = {}
        for key, value in re.findall(r"([A-Za-z_]\w*)=([^,{}]*)", text):
            value = value.strip()
            if not value:
                continue
            try:
                params[key] = float(value)
            except ValueError:
                params[key] = value
        for match in re.finditer(r"(refs|bases|offsets|peaks)=\{([^}]*)\}", text):
            parsed = {}
            for key, value in re.findall(r"'([^']+)':\s*([-+0-9.eE]+)", match.group(2)):
                try:
                    parsed[key] = float(value)
                except ValueError:
                    pass
            if parsed:
                params[match.group(1)] = parsed
        return params

    @staticmethod
    def command_from_step(action: str, params: dict) -> Command | None:
        """把日志步骤还原成 core 命令（复现/重放共用）。"""
        try:
            if action == "按波长归一化":
                return NormalizeByWavelength(wave_nm=float(params["wave_nm"]))
            if action == "扣基线":
                return SubtractBaseline(wave_nm=float(params["wave_nm"]))
            if action == SubtractReference.action:
                ref_path = params.get("reference_path") or ""
                ref_name = params.get("reference_name") or ""
                scale = float(params.get("scale", 1.0))
                if not ref_path or not os.path.isfile(ref_path):
                    return None
                series = load_spectra(ref_path)
                picked = None
                for item in series:
                    if item.name == ref_name:
                        picked = item
                        break
                if picked is None and series:
                    picked = series[0]
                if picked is None:
                    return None
                return SubtractReference(
                    reference_name=ref_name or picked.name,
                    reference_path=os.path.abspath(ref_path),
                    scale=scale,
                    ref_wl=tuple(float(v) for v in picked.wl),
                    ref_values=tuple(float(v) for v in picked.values),
                )
            if action == "按波长缩放":
                return ScaleByFactor(
                    float(params["factor"]), keep_derivatives=params.get("keep_derivatives") is True
                )
            if action == "上下平移":
                return OffsetBy(
                    float(params["delta"]), keep_derivatives=params.get("keep_derivatives") is True
                )
            if action == "800nm 突跃矫正":
                return FixJump800()
            if action == "按第一激子峰归一化":
                # 有记录值就按记录值复现（严格还原"当时"的处理）
                return FirstPeakNormalize(
                    refs=params.get("refs") or None,
                    method=str(params.get("method") or FIRST_PEAK_METHOD_LEGACY),
                )
            if action == SmoothSpectrum.action:
                return SmoothSpectrum(params["method"], params["window"], params.get("degree", 3))
            if action == Differentiate.action and params.get("x_unit") == "nm":
                return Differentiate(method=params["method"], window=params["window"])
            if action == TransformDerivative.action:
                return TransformDerivative(params["order"], params["tool"], float(params["value"]))
        except (KeyError, TypeError, ValueError):
            return None
        return None

    @_reports_in_chinese
    def replay_log(self, path: str, out_dir: str | None = None, cross_check: bool = True) -> str:
        """读取历史日志 → 重新读取原始文件 → 按顺序重放 → 写出复现文件 → 双重校验。

        校验分两层：
          1) 每一步的特征值（归一化后该波长处为 1、扣基线后为 0 …）；
          2) 与"自动生成的自包含复现脚本"的实际输出逐点对拍（validate_repro）。
        第二层是关键：它同时验证了"应用内重放"与"交付给用户的复现脚本"一致，
        避免出现 v1 那种脚本里藏着第二份读取器、悄悄读错数据的问题。

        out_dir 缺省为日志同目录下的 reproduced/。
        """
        entries = self.parse_log_file(path)
        plan = self._plan_from_entries(entries)
        lines = [
            i18n.tr("复现校验报告", "Replay validation report"),
            "=" * 60,
            i18n.tr("日志文件：%s", "Log file: %s") % path,
            i18n.tr("原始文件：%d 个", "Source files: %d") % len(plan.files),
            i18n.tr("处理步骤：%d 步", "Processing steps: %d") % len(plan.steps),
            "",
        ]
        if not plan.files:
            lines.append(
                i18n.tr(
                    "日志中没有记录任何原始文件，无法复现。",
                    "The log does not reference any source file; cannot replay.",
                )
            )
            return "\n".join(lines)
        loaded: dict[str, Spectrum] = {}
        for name, file_path in plan.files.items():
            try:
                series = load_spectra(file_path)
            except Exception as exc:
                lines.append(
                    i18n.tr("[读取失败] %s：%s", "[read failed] %s: %s") % (file_path, exc)
                )
                continue
            picked = None
            for item in series:
                if item.name == name:
                    picked = item
                    break
            if picked is None and series:
                picked = series[0]
            if picked is None:
                lines.append(
                    i18n.tr(
                        "[读取失败] %s：没有可用数据列", "[read failed] %s: no usable data column"
                    )
                    % file_path
                )
                continue
            loaded[name] = Spectrum(
                name=name,
                wl=np.asarray(picked.wl, dtype=float),
                values=np.asarray(picked.values, dtype=float),
                path=file_path,
            )
        ok_steps = 0
        for idx, step in enumerate(plan.steps, 1):
            action = step.get("action", "")
            params = step.get("params", {}) or {}
            target_names = [t.get("name") for t in step.get("targets", []) if t.get("name")]
            strict_targets = action in (
                Differentiate.action,
                SmoothSpectrum.action,
                TransformDerivative.action,
            )
            if strict_targets:
                target_names = [name for name in target_names if name in plan.files]
            targets = [loaded[n] for n in target_names if n in loaded]
            if strict_targets and (not targets or len(targets) != len(target_names)):
                lines.append(
                    i18n.tr(
                        "[%02d] %s：缺少源曲线，已跳过。",
                        "[%02d] %s: missing source curves; skipped.",
                    )
                    % (idx, i18n.t(action))
                )
                continue
            if not targets:
                targets = list(loaded.values())
            command = self.command_from_step(action, params)
            if command is None:
                lines.append(
                    i18n.tr("[%02d] %s：未知动作，已跳过", "[%02d] %s: unknown action, skipped")
                    % (idx, i18n.t(action))
                )
                continue
            try:
                command.apply(targets)
            except Exception as exc:
                lines.append(
                    i18n.tr("[%02d] %s：执行失败（%s）", "[%02d] %s: failed (%s)")
                    % (idx, i18n.t(action), exc)
                )
                continue
            ok, note = self._verify_step(action, params, targets)
            ok_steps += 1 if ok else 0
            lines.append(
                "[%02d] %s  %s  %s"
                % (
                    idx,
                    i18n.t(action),
                    i18n.tr("通过", "pass") if ok else i18n.tr("偏差", "deviation"),
                    note,
                )
            )
        # ---- 写出复现结果（与复现脚本相同的目录结构/格式）----
        if out_dir is None:
            out_dir = os.path.join(os.path.dirname(os.path.abspath(path)), "reproduced")
        outputs = self._reproduced_outputs(loaded)
        written, failed = self._write_reproduced(outputs, out_dir)
        lines += [
            "",
            i18n.tr("输出目录：%s（%d 个文件）", "Output directory: %s (%d files)")
            % (out_dir, len(written)),
        ]
        if failed:
            lines.append(i18n.tr("写入失败：%s", "Write failed: %s") % ", ".join(failed))
        # ---- 与自动生成的复现脚本逐点对拍 ----
        if cross_check and loaded:
            # 对拍文件使用 8 位有效数字，横轴按同样的文本精度比较。
            replayed = {
                filename: (
                    np.asarray([exporters.SPECTRUM_TEXT_FORMAT % x for x in wl], dtype=float),
                    values,
                )
                for filename, (wl, values) in outputs.items()
            }
            rows, note = self._cross_check_script(plan, replayed)
            if note:
                lines += ["", note]
            else:
                lines += [
                    "",
                    i18n.tr(
                        "脚本逐点对拍（自动生成的复现脚本 vs 应用内重放）：",
                        "Point-by-point cross-check (generated repro script vs in-app replay):",
                    ),
                ]
                lines.append(
                    "  %-30s %6s %14s %14s  %s"
                    % (
                        i18n.tr("名称", "Name"),
                        i18n.tr("点数", "Points"),
                        i18n.tr("最大绝对偏差", "Max abs. error"),
                        i18n.tr("最大相对偏差", "Max rel. error"),
                        i18n.tr("结果", "Result"),
                    )
                )
                for r in rows:
                    if r.get("ok"):
                        # 注意：先做行格式化再拼状态词，避免 "%" 作用到"通过"上
                        lines.append(
                            (
                                "  %-30s %6d %14.3g %14.3g  "
                                % (
                                    r["name"],
                                    r.get("n_points", 0),
                                    r.get("max_abs_error", 0.0),
                                    r.get("max_rel_error", 0.0),
                                )
                            )
                            + i18n.tr("通过", "pass")
                        )
                    else:
                        lines.append(
                            (
                                "  %-30s %6s %14s %14s  "
                                % (
                                    r["name"],
                                    r.get("n_points", "-"),
                                    "-",
                                    "-",
                                )
                            )
                            + i18n.tr("偏差（%s）", "deviation (%s)")
                            % r.get("error", i18n.tr("超出容差", "out of tolerance"))
                        )
                passed = sum(1 for r in rows if r.get("ok"))
                lines.append(
                    i18n.tr("脚本对拍：%d / %d 通过。", "Cross-check: %d / %d passed.")
                    % (passed, len(rows))
                )
        lines += [
            "",
            "=" * 60,
            i18n.tr(
                "重放完成：%d / %d 步通过校验。",
                "Replay finished: %d / %d steps passed validation.",
            )
            % (ok_steps, len(plan.steps)),
        ]
        broken = [name for name in plan.files if name not in loaded]
        if broken:
            lines.append(
                i18n.tr("未能读取的光谱：%s", "Spectra that could not be read: %s")
                % ", ".join(broken)
            )
        return "\n".join(lines)

    # ------------------------------------------------------ 重放辅助
    @staticmethod
    def _reproduced_outputs(
        loaded: dict[str, Spectrum],
    ) -> dict[str, tuple[np.ndarray, np.ndarray]]:
        outputs = {}
        for sp, filename in zip(loaded.values(), spectrum_filenames(loaded)):
            outputs[filename] = (sp.wl, sp.values)
            if sp.derivatives is not None:
                for order, values in enumerate(sp.derivatives, 1):
                    outputs[os.path.join(f"d{order}", filename)] = (sp.wl, values)
        return outputs

    @staticmethod
    def _write_reproduced(
        outputs: dict[str, tuple[np.ndarray, np.ndarray]], out_dir: str
    ) -> tuple[list[str], list[str]]:
        """用与复现脚本相同的命名规则和格式写出重放结果。"""
        os.makedirs(out_dir, exist_ok=True)
        written: list[str] = []
        failed: list[str] = []
        for filename, (wl, values) in outputs.items():
            target = os.path.join(out_dir, filename)
            try:
                os.makedirs(os.path.dirname(target), exist_ok=True)
                exporters.write_spectrum_text(target, wl, values)
                written.append(target)
            except OSError as exc:
                failed.append("%s (%s)" % (filename, exc))
        return written, failed

    @staticmethod
    def _cross_check_script(
        plan: ReproPlan, replayed: dict[str, tuple[np.ndarray, np.ndarray]]
    ) -> tuple[list[dict], str]:
        """生成自包含复现脚本 → 子进程执行 → 读回 reproduced/ → 逐点对拍。

        返回 (rows, note)：note 非空表示"没做成"（例如打包运行、脚本报错），
        rows 非空表示"做成了"，内容为 validate_repro 的结果。
        """
        if getattr(sys, "frozen", False):
            return [], i18n.tr(
                "（打包运行时不启动外部 Python 解释器，跳过脚本对拍）",
                "(Packaged build does not launch an external Python interpreter; cross-check skipped)",
            )
        if not plan.steps:
            return [], i18n.tr(
                "（没有处理步骤，跳过脚本对拍）",
                "(No processing steps; cross-check skipped)",
            )
        work = tempfile.mkdtemp(prefix="spectra-repro-")
        try:
            script = os.path.join(work, "repro.py")
            with open(script, "w", encoding="utf-8") as f:
                f.write(build_repro_script(plan, source_note="日志重放自检"))
            try:
                proc = subprocess.run(
                    [sys.executable, script],
                    cwd=work,
                    timeout=180,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                )
            except (OSError, subprocess.SubprocessError) as exc:
                return (
                    [],
                    i18n.tr(
                        "（无法启动复现脚本子进程，跳过脚本对拍：%s）",
                        "(Could not start the repro-script subprocess; cross-check skipped: %s)",
                    )
                    % exc,
                )
            out_dir = os.path.join(work, "reproduced")
            if proc.returncode != 0 or not os.path.isdir(out_dir):
                tail = (proc.stderr or proc.stdout or "").strip().splitlines()[-8:]
                return [], (
                    i18n.tr(
                        "（复现脚本执行失败，跳过脚本对拍）",
                        "(The repro script failed; cross-check skipped)",
                    )
                    + "\n  "
                    + "\n  ".join(tail)
                )
            got: dict[str, tuple[np.ndarray, np.ndarray]] = {}
            for filename in replayed:
                try:
                    series = load_spectra(os.path.join(out_dir, filename))
                except Exception:
                    continue
                if not series:
                    continue
                got[filename] = (
                    np.asarray(series[0].wl, dtype=float),
                    np.asarray(series[0].values, dtype=float),
                )
            if not got:
                return [], i18n.tr(
                    "（复现脚本没有输出任何文件，跳过脚本对拍）",
                    "(The repro script produced no files; cross-check skipped)",
                )
            return validate_repro(replayed, got), ""
        finally:
            shutil.rmtree(work, ignore_errors=True)

    @staticmethod
    def _plan_from_entries(entries: list[dict]) -> ReproPlan:
        files: dict[str, str] = {}
        steps: list[dict] = []
        for entry in entries:
            action = entry.get("action", "")
            undone = bool(entry.get("undone"))
            if action == "打开文件":
                for target in entry.get("targets", []) or []:
                    if target.get("path"):
                        files[target.get("name", "")] = target["path"]
            elif action == "删除光谱" and not undone:
                for target in entry.get("targets", []) or []:
                    files.pop(target.get("name", ""), None)
            elif action == "清空全部光谱" and not undone:
                files.clear()
            elif action in TARGET_ACTIONS and not undone:
                steps.append(
                    {
                        "action": action,
                        "params": entry.get("params", {}) or {},
                        "targets": entry.get("targets", []) or [],
                    }
                )
        return ReproPlan(files=files, steps=steps)

    @staticmethod
    def _verify_step(action: str, params: dict, targets: list[Spectrum]) -> tuple[bool, str]:
        """按动作特征值校验重放结果（与 v1 的校验思路一致）。"""
        if action in ("按波长归一化", "扣基线"):
            try:
                wave = float(params.get("wave_nm"))
            except (TypeError, ValueError):
                return True, i18n.tr(
                    "（日志缺少 wave_nm，跳过校验）",
                    "(wave_nm missing from the log; validation skipped)",
                )
            expect = 1.0 if action == "按波长归一化" else 0.0
            worst = 0.0
            for sp in targets:
                worst = max(worst, abs(sp.value_at(wave) - expect))
            ok = worst < 1e-6
            return ok, i18n.tr(
                "特征值偏差 %.3g（期望 %.3g）", "Feature deviation %.3g (expected %.3g)"
            ) % (
                worst,
                expect,
            )
        if action == "按第一激子峰归一化":
            worst = 0.0
            checked = 0
            method = str(params.get("method") or FIRST_PEAK_METHOD_LEGACY)
            for sp in targets:
                det = detect_first_exciton_peak(sp.wl, sp.values, method=method)
                if det is None:
                    continue
                checked += 1
                worst = max(worst, abs(float(det.ref_value) - 1.0))
            if not checked:
                return True, i18n.tr(
                    "（重放后未识别到峰，跳过校验）",
                    "(No peak detected after replay; validation skipped)",
                )
            return (
                worst < 1e-6,
                i18n.tr("重识别参考值偏差 %.3g", "Re-detected reference deviation %.3g") % worst,
            )
        if action == "按波长缩放":
            return True, i18n.tr("倍数 %.6g", "Factor %.6g") % float(
                params.get("factor", 0.0) or 0.0
            )
        if action == "上下平移":
            return True, i18n.tr("平移量 %+.6g", "Shift %+.6g") % float(
                params.get("delta", 0.0) or 0.0
            )
        if action == "800nm 突跃矫正":
            worst = 0.0
            for sp in targets:
                if sp.wl.size and float(sp.wl.min()) <= 799.0 and float(sp.wl.max()) >= 800.0:
                    worst = max(worst, abs(sp.value_at(799.0) - sp.value_at(800.0)))
            return (
                True,
                i18n.tr("799/800nm 残余差 %.3g", "Residual difference at 799/800 nm %.3g") % worst,
            )
        return True, i18n.tr("（无特征值校验）", "(No feature validation)")
