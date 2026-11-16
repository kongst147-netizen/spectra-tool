"""分层规则测试：core 不能依赖 GUI，controller 不能 import tkinter。"""

import subprocess
import sys


def _run(code: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)


def test_core_does_not_import_gui_libraries():
    code = (
        "import sys; import spectra.core; "
        "bad = [m for m in ('tkinter', 'matplotlib') if m in sys.modules]; "
        "print('loaded:', bad); "
        "raise SystemExit(1 if bad else 0)"
    )
    result = _run(code)
    assert result.returncode == 0, result.stdout + result.stderr


def test_controller_does_not_import_tkinter():
    code = (
        "import sys; from spectra.ui.controller import AppController; "
        "raise SystemExit(1 if 'tkinter' in sys.modules else 0)"
    )
    result = _run(code)
    assert result.returncode == 0, result.stdout + result.stderr


def test_generated_repro_script_is_self_contained():
    """生成的复现脚本不应依赖 tkinter/matplotlib，也不应引用 GUI 模块。"""
    from spectra.core.repro import ReproPlan, build_repro_script

    plan = ReproPlan(files={}, steps=[])
    source = build_repro_script(plan)
    assert "import tkinter" not in source
    assert "matplotlib" not in source
    assert "import numpy" in source
