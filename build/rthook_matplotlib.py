# -*- coding: utf-8 -*-
"""PyInstaller 运行时钩子：把 matplotlib 的可写缓存挪出安装目录。

为什么需要：
- onedir 包常被装到 Program Files 或只读目录，matplotlib 默认把字体缓存写到
  ~/.matplotlib；某些实验室机器的用户配置目录被重定向/无写权限，首次绘图会报错。
- 统一改写到 %LOCALAPPDATA%/SpectraTool/cache/matplotlib，既保证可写，也方便
  排查问题时不清掉用户其它 matplotlib 缓存。
只在冻结环境生效，源码运行不受影响。
"""

from __future__ import annotations

import os
import sys

if getattr(sys, "frozen", False):
    base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    cache_root = os.path.join(base, "SpectraTool", "cache")
    try:
        os.makedirs(cache_root, exist_ok=True)
    except OSError:
        # 建不出来就交回 matplotlib 默认逻辑，至少别让应用启动失败
        pass
    else:
        os.environ.setdefault("MPLCONFIGDIR", os.path.join(cache_root, "matplotlib"))
    os.environ.setdefault("MPLBACKEND", "TkAgg")
