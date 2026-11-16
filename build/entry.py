# -*- coding: utf-8 -*-
"""PyInstaller 打包入口桩。

为什么单独放一个文件、而不直接把 spectra/app.py 交给 PyInstaller：
- spectra/app.py 内部使用包内绝对导入（from spectra.ui...），直接把它当脚本分析时，
  PyInstaller 只会把脚本所在目录（spectra/）加入 sys.path，包根目录不在搜索路径上，
  `import spectra` 会失败。
- 这里显式把仓库根目录加入 sys.path，再调用 spectra.app.main，冻结后的行为与
  `python -m spectra` / pyproject 里的 console_scripts 入口完全一致。

注意：本文件只负责启动，不含任何业务逻辑。
"""

from __future__ import annotations

import multiprocessing
import os
import sys

# 源码运行时 __file__ 在 build/ 下，上一级才是仓库根；冻结后该路径只用于兜底，
# 真正的模块搜索由 PyInstaller 的 bootloader 负责。
_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

from spectra.app import main  # noqa: E402  （必须在 sys.path 调整之后导入）


if __name__ == "__main__":
    # Windows 打包后若代码里用到 multiprocessing，必须先启用冻结支持，
    # 否则子进程会重新启动一份 GUI。
    multiprocessing.freeze_support()
    raise SystemExit(main())
