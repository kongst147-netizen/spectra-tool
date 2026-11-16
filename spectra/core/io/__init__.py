"""数据读取入口（core 对外唯一需要 import 的地方）。

**单一事实来源**：读取器只在 standalone.py 实现一份；这里只做 re-export，
复现脚本也直接读 standalone.py 的源码嵌入，避免出现第二份读取器副本。
"""

from __future__ import annotations

import os

from .standalone import (  # noqa: F401  (re-export)
    XLSX_EXTS,
    LoadedSeries,
    LoadError,
    load_spectra,
    load_spectrum,
    load_text_spectrum,
    read_xlsx_sheets,
)


def load_paths(paths, on_progress=None):
    """批量读取多个文件；单个文件失败不影响其它文件。

    返回 (series, errors)：成功的按输入顺序合并，失败的连同异常文本放进
    LoadError。UI 批量打开几十个文件时，一个损坏文件不该让整批导入失败。
    on_progress(done, total) 在每处理完一个文件后调用（供进度条使用）。
    """
    paths = list(paths)
    total = len(paths)
    series, errors = [], []
    for done, path in enumerate(paths, 1):
        try:
            series.extend(load_spectra(os.fspath(path)))
        except Exception as e:  # 读取器的任何失败都只记录，不向上抛
            errors.append(LoadError(path=str(path), message=str(e) or e.__class__.__name__))
        if on_progress is not None:
            on_progress(done, total)
    return series, errors


__all__ = [
    "LoadedSeries",
    "LoadError",
    "XLSX_EXTS",
    "load_spectra",
    "load_spectrum",
    "load_text_spectrum",
    "read_xlsx_sheets",
    "load_paths",
]
