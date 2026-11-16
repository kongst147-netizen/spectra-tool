"""python -m spectra 入口。

单独成文件而不是直接执行 app.py：这样打包成 exe 与源码运行时入口行为一致，
也避免同一模块被当作脚本再导入一次。
"""

from __future__ import annotations

import sys

from .app import main

if __name__ == "__main__":
    sys.exit(main())
