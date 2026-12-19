"""Bridge 指令分发器：把 RPC 方法映射到 AppController（与可选 MainWindow）。

关键约束：
  · 每次调用期间临时拦截 controller.on_error，绝不弹出阻塞式 Tk 模态框；
  · 支持无头模式（window=None），用于单测与 `spectra batch` 批处理；
  · 所有返回经过 json_safe() 清洗，避免 NaN/Infinity 破坏 JSON。
"""

from __future__ import annotations

import base64
import io
import json
import os
from typing import Any

import numpy as np

from .. import __version__
from ..core.commands import (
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
from ..core.model import XMode
from ..ui.controller import AppController
from .protocol import json_safe


def _as_str_list(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return [value] if value.strip() else []
    if isinstance(value, (list, tuple, set)):
        return [str(v) for v in value if str(v).strip()]
    return [str(value)]


def _render_headless_png(
    spectra: list,
    x_mode: XMode,
    *,
    y_log: bool = False,
    show_grid: bool = False,
    dpi: int = 150,
    target_path: str | None = None,
) -> bytes:
    """无头环境下用 matplotlib Agg 渲染当前光谱图（不依赖 tkinter）。"""
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.figure import Figure

    fig = Figure(figsize=(7.2, 4.4), dpi=dpi)
    FigureCanvasAgg(fig)
    ax = fig.add_subplot(111)
    visible = [sp for sp in spectra if sp.visible] or list(spectra)
    for sp in visible:
        x, y = sp.display_xy(x_mode)
        ax.plot(x, y, linewidth=1.4, label=sp.name)
    ax.set_xlabel("Energy (eV)" if x_mode == XMode.EV else "Wavelength (nm)")
    ax.set_ylabel("Signal (a.u.)")
    if y_log:
        ax.set_yscale("log")
    if show_grid:
        ax.grid(True, alpha=0.35)
    if len(visible) <= 10 and visible:
        ax.legend(fontsize=8, frameon=False)
    fig.tight_layout()
    if target_path is not None:
        fig.savefig(target_path, dpi=dpi, format="png", facecolor="white")
        return b""
    buf = io.BytesIO()
    fig.savefig(buf, dpi=dpi, format="png", facecolor="white")
    return buf.getvalue()


class BridgeDispatcher:
    """统一 RPC 分发器，供 HTTP Bridge、MCP Server 单测和 CLI batch 共用。"""

    def __init__(self, controller: AppController, *, window: Any = None):
        self.controller = controller
        self.window = window

    # ------------------------------------------------------------ 主入口
    def dispatch(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        params = dict(params or {})
        handler = getattr(self, f"_cmd_{method}", None)
        if handler is None:
            return json_safe({"ok": False, "error": f"Unknown method: {method}"})

        captured_errors: list[dict[str, str]] = []
        old_on_error = self.controller.on_error

        def _capture_error(title: str, message: str, detail: str = "") -> None:
            captured_errors.append(
                {"title": str(title), "message": str(message), "detail": str(detail)}
            )
            if self.window is not None and hasattr(self.controller, "on_toast"):
                try:
                    self.controller._toast(f"{title}: {message}", "error")
                except Exception:
                    pass

        self.controller.on_error = _capture_error
        try:
            result = handler(params)
        except Exception as exc:
            return json_safe(
                {
                    "ok": False,
                    "error": str(exc),
                    "error_type": type(exc).__name__,
                    "errors": captured_errors,
                }
            )
        finally:
            self.controller.on_error = old_on_error

        if isinstance(result, dict):
            if captured_errors and "errors" not in result:
                result["errors"] = captured_errors
            if "ok" not in result:
                result["ok"] = not captured_errors
            return json_safe(result)
        return json_safe({"ok": True, "result": result, "errors": captured_errors})

    # ------------------------------------------------------------ 辅助
    def _focus_window(self) -> bool:
        if self.window is None or not hasattr(self.window, "focus_window"):
            return False
        try:
            self.window.focus_window()
            return True
        except Exception:
            return False

    def _resolve_ids(self, ids: Any = None, names: Any = None) -> list[str]:
        id_set = set(_as_str_list(ids))
        name_set = set(_as_str_list(names))
        matched: list[str] = []
        for sp in self.controller.state.spectra:
            if sp.id in id_set or sp.name in name_set:
                matched.append(sp.id)
        return matched

    def _maybe_select_targets(self, params: dict[str, Any]) -> None:
        target_ids = params.get("target_ids")
        target_names = params.get("target_names")
        if target_ids is None and target_names is None:
            return
        matched = self._resolve_ids(target_ids, target_names)
        if matched:
            self.controller.set_selection(matched)
        else:
            # 支持 target_ids 里传名称的宽松匹配
            loose = self._resolve_ids(None, target_ids)
            if loose:
                self.controller.set_selection(loose)

    def _render_png_bytes(self, dpi: int = 150) -> bytes:
        dpi = max(60, min(int(dpi), 400))
        if self.window is not None and hasattr(self.window, "canvas"):
            buf = io.BytesIO()
            self.window.canvas.save_figure(buf, dpi=dpi, image_format="png")
            return buf.getvalue()
        state = self.controller.state
        if not state.spectra:
            raise ValueError("当前没有已打开的光谱。")
        return _render_headless_png(
            state.spectra,
            state.x_mode,
            y_log=state.y_log,
            show_grid=state.show_grid,
            dpi=dpi,
        )

    def _figure_renderer(self):
        if self.window is not None and hasattr(self.window, "canvas"):
            return self.window.canvas.save_figure
        state = self.controller.state

        def _render(path: str, dpi: int = 300) -> None:
            _render_headless_png(
                state.spectra,
                state.x_mode,
                y_log=state.y_log,
                show_grid=state.show_grid,
                dpi=int(dpi),
                target_path=path,
            )

        return _render

    def _spectrum_summary(self, include_stats: bool = True) -> list[dict[str, Any]]:
        state = self.controller.state
        items: list[dict[str, Any]] = []
        for sp in state.spectra:
            row: dict[str, Any] = {
                "id": sp.id,
                "name": sp.name,
                "path": sp.path or "",
                "visible": bool(sp.visible),
                "selected": sp.id in state.selected_ids,
                "n_points": int(sp.wl.size),
                "has_derivatives": sp.derivatives is not None,
            }
            if include_stats and sp.wl.size:
                wl = np.asarray(sp.wl, dtype=float)
                val = np.asarray(sp.values, dtype=float)
                mask = np.isfinite(wl) & np.isfinite(val)
                if np.any(mask):
                    row["wl_min"] = float(wl[mask].min())
                    row["wl_max"] = float(wl[mask].max())
                    row["y_min"] = float(val[mask].min())
                    row["y_max"] = float(val[mask].max())
            items.append(row)
        return items

    def _last_command_result(self) -> dict[str, Any]:
        if not self.controller.undo_stack:
            return {}
        entry = self.controller.undo_stack[-1]
        if entry.result is None:
            return {}
        return {
            "action": entry.label,
            "changed_count": len(entry.result.changed),
            "params": dict(entry.result.params or {}),
            "per_spectrum": dict(entry.result.per_spectrum or {}),
        }

    # ------------------------------------------------------------ 命令实现
    def _cmd_health(self, _params: dict[str, Any]) -> dict[str, Any]:
        return {
            "ok": True,
            "version": __version__,
            "pid": os.getpid(),
            "has_gui": self.window is not None,
            "spectra_count": len(self.controller.state.spectra),
            "selected_count": len(self.controller.state.selected_ids),
        }

    def _cmd_focus(self, _params: dict[str, Any]) -> dict[str, Any]:
        return {"ok": True, "focused": self._focus_window()}

    def _cmd_open(self, params: dict[str, Any]) -> dict[str, Any]:
        paths = _as_str_list(params.get("paths"))
        if not paths:
            return {"ok": False, "error": "paths is required"}
        if params.get("clear_existing"):
            self.controller.clear_all()
        loaded, errors = self.controller.open_paths(paths)
        select_all = params.get("select_all", True)
        if loaded and select_all:
            self.controller.select_all()
        focused = self._focus_window() if params.get("focus_window", True) else False
        return {
            "ok": loaded > 0 and not errors,
            "loaded": loaded,
            "read_errors": [{"path": e.path, "message": e.message} for e in errors],
            "focused": focused,
            "spectra": self._spectrum_summary(include_stats=True),
        }

    def _cmd_get_state(self, params: dict[str, Any]) -> dict[str, Any]:
        include_stats = bool(params.get("include_stats", True))
        log_tail = int(params.get("log_tail", 15))
        state = self.controller.state
        entries = self.controller.log.entries
        recent = entries[-log_tail:] if log_tail > 0 else []
        return {
            "ok": True,
            "has_gui": self.window is not None,
            "spectra": self._spectrum_summary(include_stats=include_stats),
            "selected_ids": sorted(state.selected_ids),
            "current_id": state.current_id,
            "x_mode": state.x_mode.value,
            "y_log": bool(state.y_log),
            "show_grid": bool(state.show_grid),
            "first_peak_method": self.controller.first_peak_method(),
            "undo_count": len(self.controller.undo_stack),
            "redo_count": len(self.controller.redo_stack),
            "log_count": len(entries),
            "recent_log": [
                {
                    "time": e.time,
                    "action": e.action,
                    "detail": e.detail,
                    "params": dict(e.params),
                    "undone": bool(e.undone),
                }
                for e in recent
            ],
            "last_areas": self.controller.last_areas,
            "last_fwhm": self.controller.last_fwhm,
        }

    def _cmd_select(self, params: dict[str, Any]) -> dict[str, Any]:
        if params.get("clear"):
            self.controller.clear_selection()
        elif params.get("select_all"):
            self.controller.select_all()
        else:
            ids = self._resolve_ids(params.get("ids"), params.get("names"))
            self.controller.set_selection(ids)
        return {
            "ok": True,
            "selected_ids": sorted(self.controller.state.selected_ids),
            "selected_names": [sp.name for sp in self.controller.state.selected()],
        }

    def _cmd_set_visibility(self, params: dict[str, Any]) -> dict[str, Any]:
        visible = bool(params.get("visible", True))
        ids = self._resolve_ids(params.get("ids"), params.get("names"))
        for sid in ids:
            self.controller.set_visible(sid, visible)
        return {"ok": True, "updated_count": len(ids), "visible": visible}

    def _cmd_set_view(self, params: dict[str, Any]) -> dict[str, Any]:
        if params.get("x_mode") is not None:
            self.controller.set_x_mode(params["x_mode"])
        if params.get("y_log") is not None:
            self.controller.set_y_log(bool(params["y_log"]))
        if params.get("show_grid") is not None:
            self.controller.set_grid(bool(params["show_grid"]))
        if self.window is not None and hasattr(self.window, "canvas"):
            canvas = self.window.canvas
            if params.get("show_data_dir") is not None and hasattr(canvas, "set_show_data_dir"):
                show_dir = bool(params["show_data_dir"])
                self.window._show_data_dir = show_dir
                canvas.set_show_data_dir(show_dir)
            if params.get("fit"):
                if hasattr(self.window, "_fit_plots"):
                    self.window._fit_plots()
                else:
                    canvas.autoscale()
            xlim = params.get("xlim")
            if isinstance(xlim, (list, tuple)) and len(xlim) == 2:
                canvas.apply_zoom(float(xlim[0]), float(xlim[1]))
            ylim = params.get("ylim")
            if isinstance(ylim, (list, tuple)) and len(ylim) == 2:
                canvas.ax.set_ylim(float(ylim[0]), float(ylim[1]))
                canvas.canvas.draw_idle()
        if params.get("focus_window"):
            self._focus_window()
        return {
            "ok": True,
            "x_mode": self.controller.state.x_mode.value,
            "y_log": bool(self.controller.state.y_log),
            "show_grid": bool(self.controller.state.show_grid),
        }

    def _cmd_inspect(self, params: dict[str, Any]) -> dict[str, Any]:
        wave_nm = float(params["wave_nm"]) if params.get("wave_nm") is not None else None
        raw_tail = params.get("tail_range_nm")
        tail_range = None
        if isinstance(raw_tail, (list, tuple)) and len(raw_tail) == 2:
            tail_range = (float(raw_tail[0]), float(raw_tail[1]))
        detect_peaks = bool(params.get("detect_peaks", True))
        peak_method = params.get("peak_method")
        items = self.controller.inspect_spectra(
            wave_nm=wave_nm,
            tail_range_nm=tail_range,
            detect_peaks=detect_peaks,
            peak_method=str(peak_method) if peak_method else None,
        )
        return {"ok": True, "count": len(items), "spectra": items}

    def _cmd_subtract_baseline(self, params: dict[str, Any]) -> dict[str, Any]:
        self._maybe_select_targets(params)
        mode = str(params.get("mode") or "wavelength").strip().lower()
        if mode == "reference":
            reference = params.get("reference")
            if not reference:
                return {"ok": False, "error": "reference is required when mode='reference'"}
            scale = float(params.get("scale", 1.0))
            exclude_ref = bool(params.get("exclude_reference", True))
            ok = self.controller.apply_reference_subtract(
                str(reference), scale=scale, exclude_reference=exclude_ref
            )
            return {
                "ok": ok,
                "mode": "reference",
                "reference": str(reference),
                "scale": scale,
                "result": self._last_command_result() if ok else {},
            }
        if mode != "wavelength":
            return {"ok": False, "error": f"Unsupported baseline mode: {mode}"}
        auto_selected = False
        if params.get("wave_nm") is not None:
            wave_nm = float(params["wave_nm"])
        else:
            info = self.controller.inspect_spectra(detect_peaks=False)
            selected_ids = self.controller.state.selected_ids
            candidates = [
                row["suggested_baseline_nm"]
                for row in info
                if row["suggested_baseline_nm"] is not None
                and (not selected_ids or row["id"] in selected_ids)
            ]
            if not candidates:
                return {"ok": False, "error": "Cannot auto-select baseline wavelength"}
            wave_nm = float(np.median(np.asarray(candidates, dtype=float)))
            auto_selected = True
        ok = self.controller.apply_baseline(wave_nm)
        return {
            "ok": ok,
            "mode": "wavelength",
            "wave_nm": wave_nm,
            "auto_selected": auto_selected,
            "result": self._last_command_result() if ok else {},
        }

    def _cmd_normalize(self, params: dict[str, Any]) -> dict[str, Any]:
        self._maybe_select_targets(params)
        mode = str(params.get("mode") or "first_peak").strip().lower()
        if mode == "first_peak":
            peak_method = params.get("peak_method")
            chosen = str(peak_method) if peak_method else None
            ok = self.controller.apply_first_peak(method=chosen)
            return {
                "ok": ok,
                "mode": "first_peak",
                "peak_method": chosen or self.controller.first_peak_method(),
                "result": self._last_command_result() if ok else {},
            }
        if mode == "wavelength":
            if params.get("wave_nm") is None:
                return {"ok": False, "error": "wave_nm is required when mode='wavelength'"}
            wave_nm = float(params["wave_nm"])
            ok = self.controller.apply_normalize(wave_nm)
            return {
                "ok": ok,
                "mode": "wavelength",
                "wave_nm": wave_nm,
                "result": self._last_command_result() if ok else {},
            }
        return {"ok": False, "error": f"Unsupported normalize mode: {mode}"}

    def _cmd_transform(self, params: dict[str, Any]) -> dict[str, Any]:
        self._maybe_select_targets(params)
        action = str(params.get("action") or "").strip().lower()
        p = dict(params.get("params") or {})
        if action in ("fix_jump_800", "jump_fix"):
            ok = self.controller.apply_jump_fix()
        elif action == "smooth":
            ok = self.controller.apply_smooth(
                method=str(p.get("method", "local_polynomial")),
                window=int(p.get("window", 9)),
                degree=int(p.get("degree", 3)),
            )
        elif action == "scale":
            if "factor" not in p:
                return {"ok": False, "error": "params.factor is required for scale"}
            ok = self.controller.apply_scale(float(p["factor"]))
        elif action == "offset":
            if "delta" not in p:
                return {"ok": False, "error": "params.delta is required for offset"}
            ok = self.controller.apply_offset(float(p["delta"]))
        elif action == "differentiate":
            ok = self.controller.apply_derivative(
                method=str(p.get("method", "local_polynomial")),
                window=int(p.get("window", 9)),
            )
        else:
            return {"ok": False, "error": f"Unsupported transform action: {action}"}
        return {
            "ok": ok,
            "action": action,
            "result": self._last_command_result() if ok else {},
        }

    def _cmd_undo_redo(self, params: dict[str, Any]) -> dict[str, Any]:
        direction = str(params.get("direction") or "undo").strip().lower()
        steps = max(1, int(params.get("steps", 1)))
        done = 0
        for _ in range(steps):
            ok = self.controller.undo() if direction == "undo" else self.controller.redo()
            if not ok:
                break
            done += 1
        return {
            "ok": done > 0,
            "direction": direction,
            "performed": done,
            "undo_count": len(self.controller.undo_stack),
            "redo_count": len(self.controller.redo_stack),
        }

    def _cmd_measure(self, params: dict[str, Any]) -> dict[str, Any]:
        self._maybe_select_targets(params)
        kind = str(params.get("kind") or "fwhm").strip().lower()
        x1 = float(params["x1"])
        x2 = float(params["x2"])
        if kind == "area":
            res = self.controller.measure_area(x1, x2, source="Agent")
        elif kind == "fwhm":
            res = self.controller.measure_fwhm(x1, x2, source="Agent")
        else:
            return {"ok": False, "error": f"Unsupported measure kind: {kind}"}
        return {"ok": res is not None, "kind": kind, "measurement": res}

    def _cmd_preview(self, params: dict[str, Any]) -> dict[str, Any]:
        dpi = int(params.get("dpi", 150))
        save_path = params.get("save_path")
        png_bytes = self._render_png_bytes(dpi=dpi)
        if save_path:
            with open(str(save_path), "wb") as f:
                f.write(png_bytes)
        return {
            "ok": True,
            "mime_type": "image/png",
            "dpi": dpi,
            "byte_length": len(png_bytes),
            "saved_path": str(save_path) if save_path else None,
            "image_png_b64": base64.b64encode(png_bytes).decode("ascii"),
            "state": self._cmd_get_state({"include_stats": True, "log_tail": 5}),
        }

    def _cmd_export_pipeline(self, params: dict[str, Any]) -> dict[str, Any]:
        return self.controller.export_workflow_bundle(
            output_dir=params.get("output_dir"),
            stem=params.get("stem"),
            include_pipeline=bool(params.get("include_pipeline", True)),
            include_repro_script=bool(params.get("include_repro_script", True)),
            include_processed_data=bool(params.get("include_processed_data", True)),
            include_figure=bool(params.get("include_figure", False)),
            save_template=bool(params.get("save_template", False)),
            render=self._figure_renderer(),
            dpi=int(params.get("dpi", 300)),
        )

    def _cmd_replay_pipeline(self, params: dict[str, Any]) -> dict[str, Any]:
        pipeline_path = str(params.get("pipeline_path") or "").strip()
        if not pipeline_path or not os.path.isfile(pipeline_path):
            return {"ok": False, "error": f"Pipeline file not found: {pipeline_path}"}
        files = _as_str_list(params.get("files"))
        clear_existing = bool(params.get("clear_existing", True))

        with open(pipeline_path, encoding="utf-8-sig") as f:
            raw = json.load(f)

        steps: list[dict[str, Any]] = []
        source_files: list[str] = []
        if isinstance(raw, dict) and raw.get("format") == "spectra-pipeline-template":
            steps = list(raw.get("steps") or [])
        else:
            plan = self.controller.plan_from_log_file(pipeline_path)
            steps = list(plan.steps)
            seen: set[str] = set()
            for p in plan.files.values():
                if p and p not in seen:
                    seen.add(p)
                    source_files.append(p)

        use_files = files if files else source_files
        if use_files:
            if clear_existing:
                self.controller.clear_all()
            loaded, read_errors = self.controller.open_paths(use_files)
            if loaded:
                self.controller.select_all()
            if read_errors and not loaded:
                return {
                    "ok": False,
                    "error": "Failed to load input files",
                    "read_errors": [{"path": e.path, "message": e.message} for e in read_errors],
                }
        elif not self.controller.state.spectra:
            return {"ok": False, "error": "No spectra loaded and no files provided"}

        replayed: list[dict[str, Any]] = []
        use_recorded_refs = not bool(files)
        for step in steps:
            action = step.get("action", "")
            sp = dict(step.get("params") or {})
            ok = self._apply_replay_step(action, sp, use_recorded_refs=use_recorded_refs)
            replayed.append({"action": action, "ok": ok, "params": sp})
        if self.window is not None:
            self._focus_window()
        return {
            "ok": all(item["ok"] for item in replayed),
            "steps_total": len(replayed),
            "steps_ok": sum(1 for item in replayed if item["ok"]),
            "steps": replayed,
            "spectra": self._spectrum_summary(include_stats=True),
        }

    def _apply_replay_step(
        self, action: str, params: dict[str, Any], *, use_recorded_refs: bool
    ) -> bool:
        if action == SubtractBaseline.action:
            return self.controller.apply_baseline(float(params["wave_nm"]))
        if action == NormalizeByWavelength.action:
            return self.controller.apply_normalize(float(params["wave_nm"]))
        if action == FirstPeakNormalize.action:
            if use_recorded_refs and params.get("refs"):
                targets = self.controller.state.selected() or list(self.controller.state.spectra)
                return self.controller._run_command(
                    FirstPeakNormalize(refs=params["refs"]),
                    targets,
                    "已按记录的首峰参考值归一化。",
                )
            return self.controller.apply_first_peak()
        if action == FixJump800.action:
            return self.controller.apply_jump_fix()
        if action == ScaleByFactor.action:
            return self.controller.apply_scale(float(params["factor"]))
        if action == OffsetBy.action:
            return self.controller.apply_offset(float(params["delta"]))
        if action == SmoothSpectrum.action:
            return self.controller.apply_smooth(
                method=str(params.get("method", "local_polynomial")),
                window=int(params.get("window", 9)),
                degree=int(params.get("degree", 3)),
            )
        if action == Differentiate.action:
            return self.controller.apply_derivative(
                method=str(params.get("method", "local_polynomial")),
                window=int(params.get("window", 9)),
            )
        if action == SubtractReference.action:
            ref_path = str(params.get("reference_path") or "").strip()
            ref_name = str(params.get("reference_name") or "").strip()
            scale = float(params.get("scale", 1.0))
            return self.controller.apply_reference_subtract(ref_path or ref_name, scale=scale)
        if action == TransformDerivative.action:
            return self.controller.apply_drag_transform(
                str(params["tool"]), float(params["value"]), order=int(params["order"])
            )
        return False
