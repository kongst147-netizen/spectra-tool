"""Bridge 分发器、HTTP 服务鉴权与客户端回环测试（全无头）。"""

from __future__ import annotations

import base64
import json
import urllib.error
import urllib.request

import numpy as np
from spectra.bridge import (
    BridgeClient,
    BridgeDispatcher,
    BridgeServer,
    read_session_file,
)
from spectra.config import AppConfig
from spectra.ui.controller import AppController


def _make_synthetic_abs_file(path, *, baseline: float = 0.12, peak_nm: float = 550.0):
    wl = np.linspace(400.0, 850.0, 451)
    y = (
        baseline
        + 0.75 * np.exp(-(((wl - peak_nm) / 18.0) ** 2))
        + 0.35 * np.exp(-(((wl - 460.0) / 30.0) ** 2))
    )
    lines = ["Wavelength (nm)\tSignal"]
    for x, val in zip(wl, y):
        lines.append(f"{x:.2f}\t{val:.8f}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return wl, y


def test_dispatcher_full_workflow_and_default_export_bundle(tmp_path):
    f1 = tmp_path / "exp_a.txt"
    f2 = tmp_path / "exp_b.txt"
    _make_synthetic_abs_file(f1, baseline=0.12, peak_nm=550.0)
    _make_synthetic_abs_file(f2, baseline=0.20, peak_nm=575.0)

    ctrl = AppController(AppConfig())
    disp = BridgeDispatcher(ctrl, window=None)

    # 1. 打开并默认全选
    r_open = disp.dispatch("open", {"paths": [str(f1), str(f2)]})
    assert r_open["ok"] is True
    assert r_open["loaded"] == 2
    assert len(ctrl.state.selected_ids) == 2

    # 2. 只读诊断（不污染日志里的处理步骤）
    r_insp = disp.dispatch("inspect", {"detect_peaks": True})
    assert r_insp["ok"] is True
    assert r_insp["count"] == 2
    assert r_insp["spectra"][0]["first_peak"] is not None
    assert abs(r_insp["spectra"][0]["first_peak"]["peak_nm"] - 550.0) < 5.0
    assert r_insp["spectra"][0]["suggested_baseline_nm"] >= 750.0

    # 3. 默认长波扣基线（不传 wave_nm 自动选取）
    r_base = disp.dispatch("subtract_baseline", {})
    assert r_base["ok"] is True
    assert r_base["mode"] == "wavelength"
    assert r_base["auto_selected"] is True
    used_wave = r_base["wave_nm"]
    for sp in ctrl.state.spectra:
        assert abs(sp.value_at(used_wave)) < 1e-6

    # 4. 首峰归一化
    r_norm = disp.dispatch("normalize", {"mode": "first_peak"})
    assert r_norm["ok"] is True
    assert len(r_norm["result"]["params"]["peaks"]) == 2

    # 5. 预览图返回有效 PNG
    r_prev = disp.dispatch("preview", {"dpi": 100})
    assert r_prev["ok"] is True
    png = base64.b64decode(r_prev["image_png_b64"])
    assert png.startswith(b"\x89PNG\r\n\x1a\n")

    # 6. 默认导出包：_pipeline.json + _repro.py + _processed.csv（默认不导出 _plot.png）
    r_exp = disp.dispatch("export_pipeline", {})
    assert r_exp["ok"] is True
    files = r_exp["files"]
    assert "pipeline" in files
    assert "repro_script" in files
    assert "processed_data" in files
    assert "figure" not in files
    assert "template" not in files
    for p in files.values():
        assert (tmp_path / p).is_file()

    # 导出的 _pipeline.json 可以被现有 replay_log 重放校验
    report = ctrl.replay_log(files["pipeline"], cross_check=False)
    assert "2 / 2 步通过校验" in report or "2 / 2 steps passed validation" in report

    # 7. 可选导出图片与可复用模板
    r_exp2 = disp.dispatch(
        "export_pipeline",
        {"stem": "with_fig", "include_figure": True, "save_template": True},
    )
    assert r_exp2["ok"] is True
    assert (tmp_path / "with_fig_plot.png").is_file()
    tmpl_path = tmp_path / "with_fig_template.json"
    assert tmpl_path.is_file()
    tmpl = json.loads(tmpl_path.read_text(encoding="utf-8"))
    assert tmpl["format"] == "spectra-pipeline-template"
    assert [s["action"] for s in tmpl["steps"]] == ["扣基线", "按第一激子峰归一化"]
    # 模板中已剥离逐曲线 refs / bases
    for step in tmpl["steps"]:
        assert "refs" not in step["params"]
        assert "bases" not in step["params"]


def test_dispatcher_captures_error_without_modal_dialog():
    ctrl = AppController(AppConfig())
    called = []
    ctrl.on_error = lambda t, m, d="": called.append((t, m, d))
    disp = BridgeDispatcher(ctrl, window=None)

    res = disp.dispatch("open", {"paths": ["D:/nonexistent/file_xyz_123.txt"]})
    assert res["ok"] is False
    assert called == []  # 错误被拦截为结构化 JSON，不调起模态框

    res_bad = disp.dispatch("nonexistent_method", {})
    assert res_bad["ok"] is False


def test_bridge_server_auth_and_client_roundtrip(tmp_path):
    f1 = tmp_path / "sample.txt"
    _make_synthetic_abs_file(f1, baseline=0.1, peak_nm=540.0)
    session_file = tmp_path / "bridge.json"

    ctrl = AppController(AppConfig())
    disp = BridgeDispatcher(ctrl, window=None)
    server = BridgeServer(disp, port=0, session_path=session_file)
    info = server.start()
    try:
        assert read_session_file(session_file) is not None

        # 无 Token 必须返回 401
        req = urllib.request.Request(f"http://{info.host}:{info.port}/health")
        try:
            urllib.request.urlopen(req, timeout=2.0)
            raise AssertionError("Expected 401 without bearer token")
        except urllib.error.HTTPError as exc:
            assert exc.code == 401

        # 合法客户端连接并完成调用
        client = BridgeClient(session_path=session_file, auto_launch=False)
        h = client.call("health")
        assert h["ok"] is True
        o = client.call("open", {"paths": [str(f1)]})
        assert o["ok"] is True
        assert o["loaded"] == 1
        s = client.call("get_state")
        assert s["ok"] is True
        assert len(s["spectra"]) == 1
    finally:
        server.stop()

    assert not session_file.exists()
