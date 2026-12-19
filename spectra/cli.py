"""CLI 子命令入口：`spectra ctl`（遥控活窗口）与 `spectra batch`（无头批处理）。"""

from __future__ import annotations

import argparse
import json
import sys
from typing import Any

from .bridge.client import BridgeClient, BridgeConnectionError
from .bridge.dispatcher import BridgeDispatcher
from .bridge.protocol import json_safe
from .config import AppConfig
from .ui.controller import AppController


def _emit(payload: dict[str, Any]) -> int:
    text = json.dumps(json_safe(payload), ensure_ascii=False, indent=2, allow_nan=False)
    print(text)
    return 0 if payload.get("ok", True) else 1


def _build_ctl_parser(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--bridge-file",
        default=None,
        help="覆盖默认 bridge.json 会话文件路径",
    )
    parser.add_argument(
        "--no-launch",
        action="store_true",
        help="如果 GUI 未启动，不自动拉起",
    )
    sub = parser.add_subparsers(dest="ctl_cmd", required=True)

    sub.add_parser("health", help="检查 Bridge 存活状态")
    sub.add_parser("focus", help="唤醒并置顶 GUI 窗口")

    p_open = sub.add_parser("open", help="打开一个或多个光谱文件")
    p_open.add_argument("files", nargs="+")
    p_open.add_argument("--clear", action="store_true")
    p_open.add_argument("--no-select-all", action="store_true")
    p_open.add_argument("--no-focus", action="store_true")

    p_state = sub.add_parser("state", help="获取当前会话状态")
    p_state.add_argument("--log-tail", type=int, default=15)

    p_insp = sub.add_parser("inspect", help="只读诊断曲线")
    p_insp.add_argument("--wave", type=float, default=None)
    p_insp.add_argument("--no-peaks", action="store_true")

    p_base = sub.add_parser("baseline", help="扣基线（默认长波常数，可选参比光谱）")
    p_base.add_argument("--mode", choices=("wavelength", "reference"), default="wavelength")
    p_base.add_argument("--wave", type=float, default=None)
    p_base.add_argument("--reference", default=None)
    p_base.add_argument("--scale", type=float, default=1.0)

    sub.add_parser("first-peak", help="按第一激子峰归一化")

    p_norm = sub.add_parser("normalize", help="按指定波长归一化")
    p_norm.add_argument("--wave", type=float, required=True)

    sub.add_parser("jump-fix", help="800nm 突跃矫正")

    p_sm = sub.add_parser("smooth", help="光谱平滑")
    p_sm.add_argument("--method", default="local_polynomial")
    p_sm.add_argument("--window", type=int, default=9)
    p_sm.add_argument("--degree", type=int, default=3)

    p_sc = sub.add_parser("scale", help="Y 轴缩放")
    p_sc.add_argument("factor", type=float)

    p_off = sub.add_parser("offset", help="Y 轴平移")
    p_off.add_argument("delta", type=float)

    p_undo = sub.add_parser("undo", help="撤销")
    p_undo.add_argument("--steps", type=int, default=1)

    p_redo = sub.add_parser("redo", help="重做")
    p_redo.add_argument("--steps", type=int, default=1)

    p_prev = sub.add_parser("preview", help="导出当前画布预览 PNG")
    p_prev.add_argument("--out", required=True)
    p_prev.add_argument("--dpi", type=int, default=150)

    p_exp = sub.add_parser("export", help="导出处理流程产物包")
    p_exp.add_argument("--out", default=None)
    p_exp.add_argument("--stem", default=None)
    p_exp.add_argument("--include-figure", action="store_true")
    p_exp.add_argument("--save-template", action="store_true")
    p_exp.add_argument("--no-data", action="store_true")
    p_exp.add_argument("--no-repro", action="store_true")
    p_exp.add_argument("--no-pipeline", action="store_true")
    p_exp.add_argument("--dpi", type=int, default=300)


def _run_ctl(args: argparse.Namespace) -> int:
    client = BridgeClient(session_path=args.bridge_file, auto_launch=not args.no_launch)
    cmd = args.ctl_cmd
    try:
        if cmd == "health":
            res = client.call("health")
        elif cmd == "focus":
            res = client.call("focus")
        elif cmd == "open":
            res = client.call(
                "open",
                {
                    "paths": args.files,
                    "clear_existing": bool(args.clear),
                    "select_all": not args.no_select_all,
                    "focus_window": not args.no_focus,
                },
            )
        elif cmd == "state":
            res = client.call("get_state", {"include_stats": True, "log_tail": args.log_tail})
        elif cmd == "inspect":
            res = client.call("inspect", {"wave_nm": args.wave, "detect_peaks": not args.no_peaks})
        elif cmd == "baseline":
            params: dict[str, Any] = {"mode": args.mode}
            if args.wave is not None:
                params["wave_nm"] = args.wave
            if args.reference is not None:
                params["reference"] = args.reference
            params["scale"] = args.scale
            res = client.call("subtract_baseline", params)
        elif cmd == "first-peak":
            res = client.call("normalize", {"mode": "first_peak"})
        elif cmd == "normalize":
            res = client.call("normalize", {"mode": "wavelength", "wave_nm": args.wave})
        elif cmd == "jump-fix":
            res = client.call("transform", {"action": "fix_jump_800"})
        elif cmd == "smooth":
            res = client.call(
                "transform",
                {
                    "action": "smooth",
                    "params": {
                        "method": args.method,
                        "window": args.window,
                        "degree": args.degree,
                    },
                },
            )
        elif cmd == "scale":
            res = client.call("transform", {"action": "scale", "params": {"factor": args.factor}})
        elif cmd == "offset":
            res = client.call("transform", {"action": "offset", "params": {"delta": args.delta}})
        elif cmd == "undo":
            res = client.call("undo_redo", {"direction": "undo", "steps": args.steps})
        elif cmd == "redo":
            res = client.call("undo_redo", {"direction": "redo", "steps": args.steps})
        elif cmd == "preview":
            res = client.call("preview", {"dpi": args.dpi, "save_path": args.out})
            if isinstance(res, dict):
                res.pop("image_png_b64", None)
        elif cmd == "export":
            res = client.call(
                "export_pipeline",
                {
                    "output_dir": args.out,
                    "stem": args.stem,
                    "include_pipeline": not args.no_pipeline,
                    "include_repro_script": not args.no_repro,
                    "include_processed_data": not args.no_data,
                    "include_figure": bool(args.include_figure),
                    "save_template": bool(args.save_template),
                    "dpi": args.dpi,
                },
            )
        else:
            res = {"ok": False, "error": f"Unknown ctl command: {cmd}"}
    except BridgeConnectionError as exc:
        res = {"ok": False, "error": str(exc)}
    return _emit(res)


def _run_batch(args: argparse.Namespace) -> int:
    controller = AppController(AppConfig())
    dispatcher = BridgeDispatcher(controller, window=None)
    replay_res = dispatcher.dispatch(
        "replay_pipeline",
        {
            "pipeline_path": args.pipeline,
            "files": list(args.files),
            "clear_existing": True,
        },
    )
    if not replay_res.get("ok"):
        return _emit(replay_res)
    export_res = dispatcher.dispatch(
        "export_pipeline",
        {
            "output_dir": args.out,
            "stem": args.stem,
            "include_pipeline": not args.no_pipeline,
            "include_repro_script": not args.no_repro,
            "include_processed_data": not args.no_data,
            "include_figure": bool(args.include_figure),
            "save_template": bool(args.save_template),
            "dpi": args.dpi,
        },
    )
    return _emit({"ok": bool(export_res.get("ok")), "replay": replay_res, "export": export_res})


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="spectra",
        description="Spectra Workbench CLI: live GUI control (ctl) and headless batch replay (batch).",
    )
    top = parser.add_subparsers(dest="mode", required=True)

    p_ctl = top.add_parser("ctl", help="通过本地控制桥遥控已打开的 GUI 窗口")
    _build_ctl_parser(p_ctl)

    p_batch = top.add_parser("batch", help="无头批量套用 _pipeline.json 或 _template.json")
    p_batch.add_argument("--pipeline", required=True, help="流程日志或模板 JSON 路径")
    p_batch.add_argument("files", nargs="+", help="输入光谱文件路径")
    p_batch.add_argument("--out", default=None, help="输出目录（默认原文件所在目录）")
    p_batch.add_argument("--stem", default=None, help="输出文件名前缀")
    p_batch.add_argument("--include-figure", action="store_true", help="同时导出 PNG 图片")
    p_batch.add_argument("--save-template", action="store_true", help="同时导出可复用模板")
    p_batch.add_argument("--no-data", action="store_true")
    p_batch.add_argument("--no-repro", action="store_true")
    p_batch.add_argument("--no-pipeline", action="store_true")
    p_batch.add_argument("--dpi", type=int, default=300)

    args = parser.parse_args(argv)
    if args.mode == "ctl":
        return _run_ctl(args)
    if args.mode == "batch":
        return _run_batch(args)
    return 1


if __name__ == "__main__":
    sys.exit(main())
