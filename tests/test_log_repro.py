"""日志 → JSON → 复现计划 → 生成脚本 → 用 python 执行 → 数值对拍。

这是重构方案里最重要的回归测试：证明"可复现"不再依赖手写的读取器副本，
而是从 core 真实源码生成，并且重放结果与内存中的处理结果一致。
"""

import json
import os
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest
from spectra._compat import zip_strict
from spectra.core.commands import (
    FirstPeakNormalize,
    FixJump800,
    NormalizeByWavelength,
    OffsetBy,
    ScaleByFactor,
    SubtractBaseline,
)
from spectra.core.io import load_spectra
from spectra.core.io import standalone as standalone_mod
from spectra.core.log import CSV_HEADER, ProcessingLog
from spectra.core.model import Spectrum
from spectra.core.repro import (
    ReproPlan,
    build_repro_script,
    loader_source,
    validate_repro,
)


# ---------------------------------------------------------------- 日志格式
def test_log_text_json_csv_format():
    log = ProcessingLog()
    log.add(
        "打开文件",
        detail="2 个文件",
        targets=[{"name": "a", "path": "C:/data/a.txt"}],
        params={"n": 2},
    )
    e2 = log.add(
        "按波长归一化",
        detail="以 532.0000 nm 处强度为 1",
        targets=[{"name": "a", "path": "C:/data/a.txt"}],
        params={"wave_nm": 532.0},
    )
    log.mark_undone(e2)

    text = log.text()
    assert text.startswith("光谱处理日志\n会话开始：")
    assert "步骤总数：2" in text
    assert "[001]" in text and "[002]" in text
    assert "说明：2 个文件" in text
    assert "对象：a（C:/data/a.txt）" in text
    assert "参数：wave_nm=532.0" in text
    assert "此步已被撤销，复现时自动跳过" in text

    data = json.loads(log.to_json())
    assert data["steps"] == 2
    assert data["entries"][0]["action"] == "打开文件"
    assert data["entries"][0]["targets"] == [{"name": "a", "path": "C:/data/a.txt"}]
    assert "undone" not in data["entries"][0]  # 与 v1 一致：未撤销不写该键
    assert data["entries"][1]["undone"] is True

    rows = log.to_csv_rows()
    assert rows[0] == CSV_HEADER
    assert len(rows) == 3
    assert rows[1][0] == "1" and rows[1][2] == "打开文件"
    assert rows[2][6] == "是"


def test_log_auto_file_append(tmp_path):
    path = tmp_path / "auto.log"
    log = ProcessingLog()
    log.file_path = str(path)
    log.auto_file = True
    log.add("打开文件", detail="x")
    log.add("按波长缩放", params={"factor": 2.0})
    content = path.read_text(encoding="utf-8")
    assert "[001]" in content and "[002]" in content
    assert "打开文件" in content and "factor=2.0" in content


# ---------------------------------------------------------------- 复现往返
def make_spectrum_file(path, center, sigma, amp, slope=0.0):
    """造一条 300..800nm 的谱：高斯峰 + 斜坡 + 800nm 突跃（覆盖全部 5 种动作）。"""
    x = np.arange(300.0, 800.0 + 1.0, 1.0)
    y = slope * (x - 300.0) + amp * np.exp(-0.5 * ((x - center) / sigma) ** 2)
    y[x >= 800.0] += 0.5
    with open(path, "w", encoding="utf-8") as f:
        f.write("Wavelength (nm)\tSignal\n")
        for xi, yi in zip_strict(x, y):
            f.write(f"{xi:.6f}\t{yi:.9g}\n")
    return x, y


def _apply_and_log(log, spectra, cmd):
    """执行命令并把 v1 兼容字段写进日志（targets + params）。"""
    res = cmd.apply(spectra)
    by_id = {sp.id: sp for sp in spectra}
    targets = [{"name": by_id[sid].name, "path": by_id[sid].path or ""} for sid in res.changed]
    log.add(cmd.action, detail=cmd.detail(res), targets=targets, params=res.params)
    return res


def test_log_json_repro_script_roundtrip(tmp_path):
    a_path = tmp_path / "specA.txt"
    b_path = tmp_path / "specB.txt"
    make_spectrum_file(a_path, 550.0, 15.0, 1.0, slope=0.002)
    make_spectrum_file(b_path, 500.0, 10.0, 0.8)
    A = load_spectra(str(a_path))[0]
    B = load_spectra(str(b_path))[0]
    sa = Spectrum(A.name, A.wl.copy(), A.values.copy(), path=str(a_path))
    sb = Spectrum(B.name, B.wl.copy(), B.values.copy(), path=str(b_path))
    spectra = [sa, sb]
    files = {sa.name: str(a_path.resolve()), sb.name: str(b_path.resolve())}

    log = ProcessingLog()
    for cmd in [
        FirstPeakNormalize(),
        FixJump800(),
        NormalizeByWavelength(600.0),
        ScaleByFactor(1.7),
        SubtractBaseline(450.0),
        OffsetBy(0.2),
    ]:
        _apply_and_log(log, spectra, cmd)
    assert len(log.entries) == 6

    # 日志 → JSON → 复现计划：证明 JSON 里带够了重放所需的参数
    exported = json.loads(log.to_json())
    steps = [
        {"action": e["action"], "targets": e["targets"], "params": e["params"]}
        for e in exported["entries"]
    ]
    script = build_repro_script(ReproPlan(files=files, steps=steps), source_note="pytest 往返测试")
    script_path = tmp_path / "repro.py"
    script_path.write_text(script, encoding="utf-8")

    env = dict(os.environ, PYTHONIOENCODING="utf-8")
    proc = subprocess.run(
        [sys.executable, str(script_path)], cwd=str(tmp_path), capture_output=True, env=env
    )
    stdout = proc.stdout.decode("utf-8", "replace")
    stderr = proc.stderr.decode("utf-8", "replace")
    assert proc.returncode == 0, stderr
    assert "复现完成" in stdout

    replayed = {}
    for name in files:
        out = tmp_path / "reproduced" / (name + ".txt")
        assert out.is_file(), stdout + stderr
        d = np.loadtxt(str(out), skiprows=1, delimiter="\t")
        replayed[name] = (d[:, 0], d[:, 1])

    original = {sa.name: (sa.wl, sa.values), sb.name: (sb.wl, sb.values)}
    rows = validate_repro(original, replayed)
    assert all(r["ok"] for r in rows), rows
    assert all(r["max_abs_error"] < 1e-6 for r in rows), rows


def test_repro_script_reports_missing_file_without_crashing(tmp_path):
    script = build_repro_script(ReproPlan(files={"ghost": str(tmp_path / "ghost.txt")}, steps=[]))
    path = tmp_path / "repro_missing.py"
    path.write_text(script, encoding="utf-8")
    env = dict(os.environ, PYTHONIOENCODING="utf-8")
    proc = subprocess.run(
        [sys.executable, str(path)], cwd=str(tmp_path), capture_output=True, env=env
    )
    assert proc.returncode == 0
    out = proc.stdout.decode("utf-8", "replace")
    assert "无法读取" in out


# ---------------------------------------------------------------- 单一事实来源
def test_script_embeds_single_real_source():
    src = build_repro_script(ReproPlan(files={}, steps=[]))
    assert "PLAN = " in src
    assert "def load_spectra(" in src
    assert src.count("def load_spectra(") == 1  # 只有一份读取器
    assert "def apply_normalize(" in src
    assert src.count("def apply_normalize(") == 1  # 只有一份处理公式
    assert "import tkinter" not in src
    assert "matplotlib" not in src
    assert loader_source() == Path(standalone_mod.__file__).read_text(encoding="utf-8")


# ---------------------------------------------------------------- 校验函数
def test_validate_repro_detects_deviation_and_missing():
    x = np.array([1.0, 2.0])
    y = np.array([1.0, 2.0])
    original = {"a": (x, y), "b": (x, y)}
    replayed = {"a": (x.copy(), y + np.array([0.0, 0.5]))}
    rows = {r["name"]: r for r in validate_repro(original, replayed)}
    assert rows["a"]["ok"] is False
    assert rows["a"]["max_abs_error"] == pytest.approx(0.5)
    assert rows["b"]["ok"] is False
    assert "缺少" in rows["b"]["error"]


def test_validate_repro_detects_point_count_mismatch():
    rows = validate_repro(
        {"a": (np.array([1.0, 2.0]), np.array([1.0, 2.0]))},
        {"a": (np.array([1.0]), np.array([1.0]))},
    )
    assert rows[0]["ok"] is False
    assert "点数" in rows[0]["error"]
