"""CLI 入口（batch 无头批处理与参数兼容性）单元测试。"""

from __future__ import annotations

import json

import numpy as np
from spectra.app import _parse_args
from spectra.app import main as app_main
from spectra.cli import main as cli_main
from spectra.core.io import load_spectra


def _write_abs(path, baseline: float, peak_nm: float):
    wl = np.linspace(400.0, 840.0, 441)
    y = baseline + 0.6 * np.exp(-(((wl - peak_nm) / 20.0) ** 2))
    lines = ["Wavelength (nm)\tSignal"]
    for x, v in zip(wl, y):
        lines.append(f"{x:.2f}\t{v:.8f}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def test_app_parse_args_backward_compat_and_bridge_flags():
    args = _parse_args(["--theme", "dark", "--bridge", "--bridge-port", "8765", "a.xlsx"])
    assert args.theme == "dark"
    assert args.bridge is True
    assert args.bridge_port == 8765
    assert args.files == ["a.xlsx"]
    assert app_main(["--version"]) == 0


def test_cli_batch_applies_template_and_exports_bundle(tmp_path):
    sample = tmp_path / "new_sample.txt"
    _write_abs(sample, baseline=0.15, peak_nm=580.0)

    tmpl_path = tmp_path / "std_template.json"
    tmpl = {
        "format": "spectra-pipeline-template",
        "version": 1,
        "steps": [
            {"action": "扣基线", "params": {"wave_nm": 800.0}},
            {"action": "按第一激子峰归一化", "params": {}},
        ],
    }
    tmpl_path.write_text(json.dumps(tmpl, ensure_ascii=False, indent=2), encoding="utf-8")

    out_dir = tmp_path / "batch_out"
    rc = cli_main(
        [
            "batch",
            "--pipeline",
            str(tmpl_path),
            str(sample),
            "--out",
            str(out_dir),
            "--stem",
            "batch_result",
        ]
    )
    assert rc == 0
    assert (out_dir / "batch_result_pipeline.json").is_file()
    assert (out_dir / "batch_result_repro.py").is_file()
    csv_path = out_dir / "batch_result_processed.csv"
    assert csv_path.is_file()
    assert not (out_dir / "batch_result_plot.png").exists()

    # 校验输出数值：800 nm ≈ 0，580 nm ≈ 1
    series = load_spectra(str(csv_path))
    assert series
    wl, val = np.asarray(series[0].wl), np.asarray(series[0].values)
    assert abs(float(np.interp(800.0, wl, val))) < 1e-3
    assert abs(float(np.interp(580.0, wl, val)) - 1.0) < 1e-2
