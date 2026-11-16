"""xlsx / xlsm 标准库解析的兼容入口。

实现只在 standalone.py 一份（复现脚本会整段嵌入它）；本模块只 re-export，
避免出现两份读取器导致复现脚本与主程序行为漂移。
"""

from __future__ import annotations

from .standalone import (
    XLSX_EXTS,
    _col_letter,
    _xlsx_cell_value,
    _xlsx_col_index,
    _xlsx_has_formulas,
    read_xlsx_sheets,
)

__all__ = [
    "XLSX_EXTS",
    "read_xlsx_sheets",
    "_xlsx_has_formulas",
    "_col_letter",
    "_xlsx_col_index",
    "_xlsx_cell_value",
]
