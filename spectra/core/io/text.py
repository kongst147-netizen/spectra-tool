"""txt / csv 读取的兼容入口。

实现只在 standalone.py 一份（复现脚本会整段嵌入它）；本模块仅为
"按职责拆文件"的阅读习惯保留，不复制任何逻辑。
"""

from __future__ import annotations

from .standalone import load_spectrum, load_text_spectrum

__all__ = ["load_text_spectrum", "load_spectrum"]
