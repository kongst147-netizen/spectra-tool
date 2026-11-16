"""spectra.core —— 纯逻辑层（数值 / IO / 日志 / 命令 / 复现）。

依赖约定：**本包及其子模块禁止 import tkinter / matplotlib**。
这样测试、CLI、复现脚本都能独立使用，不会被 GUI 绑定；打包时也便于裁剪。
具体实现分散在各子模块，这里只做公共 API 的汇总 re-export。
"""

from __future__ import annotations

from .analysis import (
    AreaResult,
    FirstPeak,
    FwhmResult,
    detect_first_exciton_peak,
    fwhm_in_range,
    integrate_range,
)
from .commands import (
    Command,
    CommandResult,
    FirstPeakNormalize,
    FixJump800,
    NormalizeByWavelength,
    OffsetBy,
    ScaleByFactor,
    SubtractBaseline,
)
from .io import LoadedSeries, LoadError, load_paths, load_spectra
from .log import CSV_HEADER, LogEntry, ProcessingLog
from .model import Spectrum, XMode
from .operations import (
    apply_baseline,
    apply_jump_fix,
    apply_normalize,
    apply_offset,
    apply_scale,
    value_at,
)
from .repro import ReproPlan, build_repro_script, loader_source, validate_repro

__all__ = [
    # model
    "Spectrum",
    "XMode",
    # operations
    "value_at",
    "apply_normalize",
    "apply_scale",
    "apply_baseline",
    "apply_offset",
    "apply_jump_fix",
    # analysis
    "FirstPeak",
    "FwhmResult",
    "AreaResult",
    "detect_first_exciton_peak",
    "fwhm_in_range",
    "integrate_range",
    # io
    "LoadedSeries",
    "LoadError",
    "load_spectra",
    "load_paths",
    # log
    "LogEntry",
    "ProcessingLog",
    "CSV_HEADER",
    # commands
    "Command",
    "CommandResult",
    "NormalizeByWavelength",
    "ScaleByFactor",
    "SubtractBaseline",
    "OffsetBy",
    "FixJump800",
    "FirstPeakNormalize",
    # repro
    "ReproPlan",
    "build_repro_script",
    "loader_source",
    "validate_repro",
]
