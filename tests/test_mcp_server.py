"""零依赖 MCP Server stdio 协议单元测试。"""

from __future__ import annotations

import base64
import io
import json

import numpy as np
from spectra.bridge import BridgeDispatcher
from spectra.config import AppConfig
from spectra.mcp_server import TOOLS, SpectraMCPServer
from spectra.ui.controller import AppController


def _make_sample(path):
    wl = np.linspace(400.0, 820.0, 211)
    y = 0.08 + 0.9 * np.exp(-(((wl - 560.0) / 16.0) ** 2))
    lines = ["Wavelength (nm)\tSignal"]
    for x, v in zip(wl, y):
        lines.append(f"{x:.2f}\t{v:.8f}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def test_mcp_stdio_protocol_and_image_preview(tmp_path):
    sample = tmp_path / "qd.txt"
    _make_sample(sample)

    ctrl = AppController(AppConfig())
    disp = BridgeDispatcher(ctrl, window=None)
    server = SpectraMCPServer(call_fn=disp.dispatch)

    requests = [
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {"protocolVersion": "2024-11-05"},
        },
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "ping"},
        {"jsonrpc": "2.0", "id": 3, "method": "tools/list"},
        {
            "jsonrpc": "2.0",
            "id": 4,
            "method": "tools/call",
            "params": {"name": "spectra_open", "arguments": {"paths": [str(sample)]}},
        },
        {
            "jsonrpc": "2.0",
            "id": 5,
            "method": "tools/call",
            "params": {"name": "spectra_subtract_baseline", "arguments": {"wave_nm": 800.0}},
        },
        {
            "jsonrpc": "2.0",
            "id": 6,
            "method": "tools/call",
            "params": {"name": "spectra_preview", "arguments": {"dpi": 90}},
        },
        {
            "jsonrpc": "2.0",
            "id": 7,
            "method": "tools/call",
            "params": {"name": "no_such_tool", "arguments": {}},
        },
    ]

    in_buf = io.StringIO("\n".join(json.dumps(r) for r in requests) + "\n")
    out_buf = io.StringIO()
    rc = server.serve_stdio(in_buf, out_buf)
    assert rc == 0

    responses = [json.loads(line) for line in out_buf.getvalue().strip().splitlines()]
    # notification 无响应，其余 7 条请求均有响应
    assert len(responses) == 7
    by_id = {r["id"]: r for r in responses}

    assert by_id[1]["result"]["protocolVersion"] == "2024-11-05"
    assert by_id[1]["result"]["serverInfo"]["name"] == "spectra-tool"
    assert by_id[2]["result"] == {}
    assert len(by_id[3]["result"]["tools"]) == len(TOOLS)
    assert by_id[4]["result"]["isError"] is False
    assert by_id[5]["result"]["isError"] is False

    prev_content = by_id[6]["result"]["content"]
    assert prev_content[0]["type"] == "text"
    assert prev_content[1]["type"] == "image"
    assert prev_content[1]["mimeType"] == "image/png"
    assert base64.b64decode(prev_content[1]["data"]).startswith(b"\x89PNG\r\n\x1a\n")

    assert by_id[7]["result"]["isError"] is True
