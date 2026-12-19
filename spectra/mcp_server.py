"""零依赖 stdio MCP Server（纯标准库实现，兼容 Python 3.9 / 3.10）。

实现标准 JSON-RPC 2.0 MCP 子集：
  · initialize / notifications/initialized / ping
  · tools/list（14 个原子工具）
  · tools/call（转发给存活 GUI Bridge；未启动时自动拉起并置顶）

硬约束：
  · stdout 只允许输出单行 JSON-RPC 响应，任何日志一律写 stderr；
  · 零第三方依赖，可直接在打包后的 exe 或 Python 3.9 环境中运行。
"""

from __future__ import annotations

import json
import sys
from typing import Any, Callable, TextIO

from . import __version__
from .bridge.client import BridgeClient, BridgeConnectionError
from .bridge.protocol import json_safe

SUPPORTED_PROTOCOL_VERSIONS = ("2025-03-26", "2024-11-05")
DEFAULT_PROTOCOL_VERSION = "2024-11-05"

TOOLS: list[dict[str, Any]] = [
    {
        "name": "spectra_open",
        "description": (
            "在光谱处理工具桌面界面中打开一个或多个光谱文件（txt/csv/xlsx）。"
            "若软件尚未启动会自动拉起并置顶窗口；默认全选打开的曲线。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "paths": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "要打开的光谱文件绝对路径列表。",
                },
                "clear_existing": {
                    "type": "boolean",
                    "default": False,
                    "description": "打开前是否清空当前已加载曲线。",
                },
                "select_all": {
                    "type": "boolean",
                    "default": True,
                    "description": "打开后是否自动全选（建议保持 True 以便批处理）。",
                },
                "focus_window": {
                    "type": "boolean",
                    "default": True,
                    "description": "是否把软件窗口弹出到前台置顶。",
                },
            },
            "required": ["paths"],
        },
    },
    {
        "name": "spectra_get_state",
        "description": (
            "获取当前软件窗口的完整状态（已加载曲线、选中集合、隐藏/显示状态、"
            "撤销/重做步数、近期处理日志与测量结果）。在用户手动编辑软件后、继续下一步前必须先调用。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "include_stats": {"type": "boolean", "default": True},
                "log_tail": {"type": "integer", "default": 15},
            },
        },
    },
    {
        "name": "spectra_select",
        "description": "按 id、名称、全选或清空来更新当前选中曲线。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "ids": {"type": "array", "items": {"type": "string"}},
                "names": {"type": "array", "items": {"type": "string"}},
                "select_all": {"type": "boolean", "default": False},
                "clear": {"type": "boolean", "default": False},
            },
        },
    },
    {
        "name": "spectra_set_visibility",
        "description": "批量显示或隐藏指定曲线（按 id 或名称匹配）。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "ids": {"type": "array", "items": {"type": "string"}},
                "names": {"type": "array", "items": {"type": "string"}},
                "visible": {"type": "boolean"},
            },
            "required": ["visible"],
        },
    },
    {
        "name": "spectra_set_view",
        "description": "调整画布视图设置（nm/eV 横轴、对数 Y 轴、网格、坐标范围、自动缩放、目录标注）。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "x_mode": {"type": "string", "enum": ["nm", "ev"]},
                "y_log": {"type": "boolean"},
                "show_grid": {"type": "boolean"},
                "xlim": {
                    "type": "array",
                    "items": {"type": "number"},
                    "minItems": 2,
                    "maxItems": 2,
                },
                "ylim": {
                    "type": "array",
                    "items": {"type": "number"},
                    "minItems": 2,
                    "maxItems": 2,
                },
                "show_data_dir": {"type": "boolean"},
                "fit": {"type": "boolean"},
                "focus_window": {"type": "boolean"},
            },
        },
    },
    {
        "name": "spectra_inspect",
        "description": (
            "只读诊断当前所有光谱：波长范围、指定波长强度、长波平坦区基线建议、"
            "800nm 突跃差值以及候选第一激子峰位置与峰高。不修改数据也不写处理日志。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "wave_nm": {"type": "number", "description": "可选：查询某特定波长处的插值强度。"},
                "tail_range_nm": {
                    "type": "array",
                    "items": {"type": "number"},
                    "minItems": 2,
                    "maxItems": 2,
                    "description": "可选：用于统计长波平坦区的区间 [lo_nm, hi_nm]。",
                },
                "detect_peaks": {"type": "boolean", "default": True},
                "peak_method": {
                    "type": "string",
                    "enum": ["d2_multiscale", "d2_red_edge_fit", "legacy"],
                    "description": "可选：覆盖默认的第一激子峰寻峰算法。",
                },
            },
        },
    },
    {
        "name": "spectra_subtract_baseline",
        "description": (
            "扣除背景/基线。默认 mode='wavelength'（减去长波平坦区指定波长处的常数，"
            "未提供 wave_nm 时自动选择长波最平坦点）；也支持 mode='reference' 减去空白/溶剂参比光谱。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "mode": {
                    "type": "string",
                    "enum": ["wavelength", "reference"],
                    "default": "wavelength",
                },
                "wave_nm": {
                    "type": "number",
                    "description": "mode='wavelength' 时要扣除的基准波长（nm）；省略则自动选长波平坦点。",
                },
                "reference": {
                    "type": "string",
                    "description": "mode='reference' 时的参比光谱 id、名称或文件路径。",
                },
                "scale": {
                    "type": "number",
                    "default": 1.0,
                    "description": "mode='reference' 时乘在参比光谱上的系数。",
                },
                "exclude_reference": {"type": "boolean", "default": True},
                "target_ids": {"type": "array", "items": {"type": "string"}},
            },
        },
    },
    {
        "name": "spectra_normalize",
        "description": "归一化选中光谱。默认 mode='first_peak'（按第一激子峰归一化），也支持 mode='wavelength'。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "mode": {
                    "type": "string",
                    "enum": ["first_peak", "wavelength"],
                    "default": "first_peak",
                },
                "wave_nm": {
                    "type": "number",
                    "description": "mode='wavelength' 时归一化参考波长（nm）。",
                },
                "peak_method": {
                    "type": "string",
                    "enum": ["d2_multiscale", "d2_red_edge_fit", "legacy"],
                    "description": "mode='first_peak' 时可选覆盖寻峰算法。",
                },
                "target_ids": {"type": "array", "items": {"type": "string"}},
            },
        },
    },
    {
        "name": "spectra_transform",
        "description": "执行其他数据处理命令：fix_jump_800 / smooth / scale / offset / differentiate。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": ["fix_jump_800", "smooth", "scale", "offset", "differentiate"],
                },
                "params": {
                    "type": "object",
                    "description": "动作参数，例如 smooth: {method, window, degree}; scale: {factor}; offset: {delta}。",
                },
                "target_ids": {"type": "array", "items": {"type": "string"}},
            },
            "required": ["action"],
        },
    },
    {
        "name": "spectra_undo_redo",
        "description": "撤销或重做指定步数的操作（与软件里的 Ctrl+Z / Ctrl+Y 共享同一撤销栈）。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "direction": {"type": "string", "enum": ["undo", "redo"], "default": "undo"},
                "steps": {"type": "integer", "default": 1, "minimum": 1},
            },
        },
    },
    {
        "name": "spectra_measure",
        "description": "在指定区间 [x1, x2] 测量半高全宽（fwhm）或积分面积（area）。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "kind": {"type": "string", "enum": ["fwhm", "area"], "default": "fwhm"},
                "x1": {"type": "number"},
                "x2": {"type": "number"},
                "target_ids": {"type": "array", "items": {"type": "string"}},
            },
            "required": ["kind", "x1", "x2"],
        },
    },
    {
        "name": "spectra_preview",
        "description": "渲染当前光谱画布 PNG 预览图并连同状态摘要一起返回（不污染处理日志），用于节点停顿自检。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "dpi": {"type": "integer", "default": 150, "minimum": 60, "maximum": 400},
                "save_path": {
                    "type": "string",
                    "description": "可选：同时把预览 PNG 存盘到该路径。",
                },
            },
        },
    },
    {
        "name": "spectra_export_pipeline",
        "description": (
            "在原数据文件所在目录（或指定 output_dir）导出处理流程产物包。"
            "默认导出 <stem>_pipeline.json + <stem>_repro.py + <stem>_processed.csv；"
            "图片（_plot.png）与可复用模板（_template.json）默认关闭，按用户需要开启。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "output_dir": {
                    "type": "string",
                    "description": "可选：输出目录；省略时默认原数据所在目录。",
                },
                "stem": {"type": "string", "description": "可选：输出文件名前缀。"},
                "include_pipeline": {"type": "boolean", "default": True},
                "include_repro_script": {"type": "boolean", "default": True},
                "include_processed_data": {"type": "boolean", "default": True},
                "include_figure": {"type": "boolean", "default": False},
                "save_template": {"type": "boolean", "default": False},
                "dpi": {"type": "integer", "default": 300},
            },
        },
    },
    {
        "name": "spectra_replay_pipeline",
        "description": "在当前或指定新数据文件上重放已导出的 _pipeline.json 或 _template.json 流程。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "pipeline_path": {"type": "string"},
                "files": {"type": "array", "items": {"type": "string"}},
                "clear_existing": {"type": "boolean", "default": True},
            },
            "required": ["pipeline_path"],
        },
    },
]

_TOOL_TO_METHOD: dict[str, str] = {
    "spectra_open": "open",
    "spectra_get_state": "get_state",
    "spectra_select": "select",
    "spectra_set_visibility": "set_visibility",
    "spectra_set_view": "set_view",
    "spectra_inspect": "inspect",
    "spectra_subtract_baseline": "subtract_baseline",
    "spectra_normalize": "normalize",
    "spectra_transform": "transform",
    "spectra_undo_redo": "undo_redo",
    "spectra_measure": "measure",
    "spectra_preview": "preview",
    "spectra_export_pipeline": "export_pipeline",
    "spectra_replay_pipeline": "replay_pipeline",
}


class SpectraMCPServer:
    """标准 stdio JSON-RPC 2.0 MCP 服务器。"""

    def __init__(
        self,
        call_fn: Callable[[str, dict[str, Any]], dict[str, Any]] | None = None,
        *,
        session_path: str | None = None,
    ):
        if call_fn is None:
            client = BridgeClient(session_path=session_path, auto_launch=True)
            self._call = client.call
        else:
            self._call = call_fn

    def handle_message(self, msg: dict[str, Any]) -> dict[str, Any] | None:
        """处理单条 JSON-RPC 消息；通知消息返回 None。"""
        msg_id = msg.get("id")
        method = msg.get("method")
        params = msg.get("params") if isinstance(msg.get("params"), dict) else {}

        # 通知（无 id）无需响应
        if msg_id is None:
            return None

        if method == "initialize":
            client_proto = str(params.get("protocolVersion") or "")
            proto = (
                client_proto
                if client_proto in SUPPORTED_PROTOCOL_VERSIONS
                else DEFAULT_PROTOCOL_VERSION
            )
            return {
                "jsonrpc": "2.0",
                "id": msg_id,
                "result": {
                    "protocolVersion": proto,
                    "capabilities": {"tools": {"listChanged": False}},
                    "serverInfo": {"name": "spectra-tool", "version": __version__},
                },
            }
        if method == "ping":
            return {"jsonrpc": "2.0", "id": msg_id, "result": {}}
        if method == "tools/list":
            return {"jsonrpc": "2.0", "id": msg_id, "result": {"tools": TOOLS}}
        if method == "tools/call":
            return self._handle_tool_call(msg_id, params)
        return {
            "jsonrpc": "2.0",
            "id": msg_id,
            "error": {"code": -32601, "message": f"Method not found: {method}"},
        }

    def _handle_tool_call(self, msg_id: Any, params: dict[str, Any]) -> dict[str, Any]:
        tool_name = str(params.get("name") or "")
        arguments = params.get("arguments") if isinstance(params.get("arguments"), dict) else {}
        rpc_method = _TOOL_TO_METHOD.get(tool_name)
        if rpc_method is None:
            return {
                "jsonrpc": "2.0",
                "id": msg_id,
                "result": {
                    "content": [{"type": "text", "text": f"Unknown tool: {tool_name}"}],
                    "isError": True,
                },
            }
        try:
            res = self._call(rpc_method, arguments)
        except BridgeConnectionError as exc:
            return {
                "jsonrpc": "2.0",
                "id": msg_id,
                "result": {
                    "content": [{"type": "text", "text": f"Bridge connection error: {exc}"}],
                    "isError": True,
                },
            }
        except Exception as exc:
            return {
                "jsonrpc": "2.0",
                "id": msg_id,
                "result": {
                    "content": [{"type": "text", "text": f"Tool execution error: {exc}"}],
                    "isError": True,
                },
            }

        res = json_safe(res)
        is_error = not bool(res.get("ok", True)) if isinstance(res, dict) else False
        content: list[dict[str, Any]] = []
        if tool_name == "spectra_preview" and isinstance(res, dict) and res.get("image_png_b64"):
            image_b64 = res["image_png_b64"]
            summary = {k: v for k, v in res.items() if k != "image_png_b64"}
            content.append(
                {
                    "type": "text",
                    "text": json.dumps(summary, ensure_ascii=False, indent=2, allow_nan=False),
                }
            )
            content.append(
                {
                    "type": "image",
                    "data": image_b64,
                    "mimeType": str(res.get("mime_type") or "image/png"),
                }
            )
        else:
            content.append(
                {
                    "type": "text",
                    "text": json.dumps(res, ensure_ascii=False, indent=2, allow_nan=False),
                }
            )
        return {
            "jsonrpc": "2.0",
            "id": msg_id,
            "result": {"content": content, "isError": is_error},
        }

    def serve_stdio(
        self,
        in_stream: TextIO | None = None,
        out_stream: TextIO | None = None,
    ) -> int:
        reader = in_stream if in_stream is not None else sys.stdin
        writer = out_stream if out_stream is not None else sys.stdout
        for raw_line in reader:
            line = raw_line.strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except ValueError as exc:
                err_resp = {
                    "jsonrpc": "2.0",
                    "id": None,
                    "error": {"code": -32700, "message": f"Parse error: {exc}"},
                }
                writer.write(json.dumps(err_resp, ensure_ascii=False) + "\n")
                writer.flush()
                continue
            if not isinstance(msg, dict):
                continue
            resp = self.handle_message(msg)
            if resp is not None:
                writer.write(
                    json.dumps(json_safe(resp), ensure_ascii=False, allow_nan=False) + "\n"
                )
                writer.flush()
        return 0


def main(argv: list[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(
        prog="spectra-mcp",
        description="Run the zero-dependency stdio MCP server for Spectra Workbench.",
    )
    parser.add_argument(
        "--bridge-file",
        default=None,
        help="Optional override path for bridge.json session file.",
    )
    args = parser.parse_args(argv)
    server = SpectraMCPServer(session_path=args.bridge_file)
    try:
        return server.serve_stdio()
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    sys.exit(main())
