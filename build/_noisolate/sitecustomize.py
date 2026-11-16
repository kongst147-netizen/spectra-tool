# -*- coding: utf-8 -*-
"""受限环境兜底：让 PyInstaller 的"隔离子进程"改为在当前进程内执行。

背景：PyInstaller 6.x 通过 CreatePipe + STARTUPINFO 传递的匿名管道句柄，把 collect_submodules
一类工作放到独立子进程里做。在部分受限环境（沙箱/EDR 拦截句柄继承、企业安全软件）中，
子进程拿到的句柄无效，会报 OSError [Errno 22] Invalid argument 并中断构建。
本文件只在该环境变量开启时生效，由 build.ps1 -NoIsolation 注入 PYTHONPATH 使用。
"""

import os

if os.environ.get("PYI_DISABLE_ISOLATION") == "1":
    try:
        from PyInstaller import isolated as _isolated
        from PyInstaller.isolated import _parent as _parent
    except Exception:  # noqa: BLE001 - 非 PyInstaller 进程不应受影响
        pass
    else:

        def _call(function, *args, **kwargs):
            return function(*args, **kwargs)

        def _decorate(function):
            return function

        class _InProcessPython:
            def __enter__(self):
                return self

            def __exit__(self, exc_type, exc_val, exc_tb):
                return False

            def call(self, function, *args, **kwargs):
                return function(*args, **kwargs)

        for _module in (_isolated, _parent):
            _module.call = _call
            _module.decorate = _decorate
            _module.Python = _InProcessPython
