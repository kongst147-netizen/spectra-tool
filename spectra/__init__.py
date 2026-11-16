"""SpectraTool 光谱处理工具。

分层约定：ui → app → core；core 不 import tkinter / matplotlib，可被脚本与测试独立使用。
"""

from __future__ import annotations

__version__ = "3.3.0"
APP_NAME = "光谱处理工具"

__all__ = ["__version__", "APP_NAME"]
