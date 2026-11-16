"""表格结构识别（列/表拆分）的兼容入口。

实现只在 standalone.py 一份；本模块只 re-export 供阅读与测试使用。
"""

from __future__ import annotations

from .standalone import _axis_like, _safe_name, _table_frames, _to_float

__all__ = ["_table_frames", "_axis_like", "_to_float", "_safe_name"]
