"""应用启动入口：DPI 感知 → Tk → 主题 → MainWindow → mainloop。

顶层异常兜底：写入 %APPDATA%/SpectraTool/crash.log，并尽量弹一个带
"复制错误详情"的主题化错误框；连窗口都创建失败时退回 stderr。
"""

from __future__ import annotations

import argparse
import multiprocessing
import os
import sys
import threading
import traceback
from datetime import datetime
from pathlib import Path

# matplotlib 的字体缓存在打包后可能落在只读的安装目录，提前指到用户目录。
# 必须在 import matplotlib（经 ui.canvas）之前设置，所以放在文件最前面。
from .config import AppConfig, app_data_dir
from .ui import i18n

_MPL_CACHE = app_data_dir() / "matplotlib"
try:
    _MPL_CACHE.mkdir(parents=True, exist_ok=True)
    os.environ.setdefault("MPLCONFIGDIR", str(_MPL_CACHE))
except OSError:
    # 缓存目录不可写（只读安装、受限账户、沙箱）时退回临时目录：
    # 否则 matplotlib 导入阶段会在写字体缓存锁文件时直接抛 PermissionError，
    # 表现为 exe 双击后弹"Unhandled exception in script"。
    try:
        import tempfile

        os.environ.setdefault("MPLCONFIGDIR", tempfile.mkdtemp(prefix="spectra-mpl-"))
    except Exception:
        pass
from . import __version__  # noqa: E402  (导入顺序有依赖)

# 界面相关模块按需在 main() 里导入：让 --version / --help 在无图形、无缓存写入权
# 的环境下也能正常工作（windowed exe 里 sys.stdout 为 None，不能再 print 到 stdout）。

CRASH_LOG = app_data_dir() / "crash.log"
APP_TITLE = "光谱处理工具"


def _set_dpi_awareness() -> None:
    """Windows 高 DPI：优先 Per-Monitor V2，旧系统逐级回退。

    只做一次且在创建 Tk 之前调用：之后 Tk 的 winfo_fpixels 才能拿到真实 DPI，
    主题层再据此缩放像素与字号，否则高分屏上整个界面是模糊的。
    """
    if os.name != "nt":
        return
    try:
        user32 = __import__("ctypes").windll.user32
    except Exception:
        return
    try:
        # Windows 10 1703+：DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 = -4
        if hasattr(user32, "SetProcessDpiAwarenessContext"):
            if user32.SetProcessDpiAwarenessContext(-4):
                return
    except Exception:
        pass
    try:
        shcore = __import__("ctypes").windll.shcore
        if shcore.SetProcessDpiAwareness(2) == 0:  # PER_MONITOR_DPI_AWARE
            return
    except Exception:
        pass
    try:
        user32.SetProcessDPIAware()
    except Exception:
        pass


def _resource_path(relative: str) -> Path:
    """打包后资源在 _MEIPASS，源码运行在仓库根目录。"""
    if getattr(sys, "frozen", False):
        base = Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent))
    else:
        base = Path(__file__).resolve().parent.parent
    return base / relative


def _write_crash_log(text: str) -> Path | None:
    """把异常追加进 crash.log；写失败也不向上抛（否则会掩盖原始异常）。"""
    try:
        CRASH_LOG.parent.mkdir(parents=True, exist_ok=True)
        with open(CRASH_LOG, "a", encoding="utf-8") as f:
            f.write("\n" + "=" * 80 + "\n")
            f.write("%s\n" % datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
            f.write(text.rstrip() + "\n")
        return CRASH_LOG
    except OSError:
        return None


class CrashHandler:
    """统一异常出口：Tk 回调异常、后台线程异常、未捕获异常。"""

    def __init__(self, root, theme):
        self.root = root
        self.theme = theme

    def install(self) -> None:
        sys.excepthook = self._excepthook
        try:
            threading.excepthook = self._thread_excepthook
        except AttributeError:
            pass
        try:
            self.root.report_callback_exception = self._tk_callback_error
        except Exception:
            pass

    # ------------------------------------------------------------ 钩子
    def _excepthook(self, exc_type, exc_value, exc_tb) -> None:
        if issubclass(exc_type, KeyboardInterrupt):
            sys.__excepthook__(exc_type, exc_value, exc_tb)
            return
        self._handle(exc_type, exc_value, exc_tb, i18n.tr("未处理的异常", "Unhandled exception"))

    def _thread_excepthook(self, args) -> None:
        self._handle(
            args.exc_type,
            args.exc_value,
            args.exc_traceback,
            i18n.tr("后台线程异常", "Background thread error"),
        )

    def _tk_callback_error(self, exc_type, exc_value, exc_tb) -> None:
        self._handle(exc_type, exc_value, exc_tb, i18n.tr("界面回调异常", "UI callback error"))

    # ------------------------------------------------------------ 展示
    def _handle(self, exc_type, exc_value, exc_tb, title: str) -> None:
        detail = "".join(traceback.format_exception(exc_type, exc_value, exc_tb))
        log_path = _write_crash_log(detail)
        message = i18n.tr("程序遇到一个未预期的错误。", "An unexpected error occurred.")
        if log_path is not None:
            message += (
                i18n.tr("\n错误详情已写入：\n%s", "\nError details were written to:\n%s") % log_path
            )
        try:
            if self.root is not None and self.root.winfo_exists():
                # 延迟导入：崩溃处理本身绝不能再因为导入失败而抛第二次异常
                from .ui import dialogs

                dialogs.show_error(self.root, self.theme, title, message, detail)
                return
        except Exception:
            pass
        try:
            from tkinter import messagebox

            messagebox.showerror(
                i18n.tr(APP_TITLE, "Spectra Workbench"), message + "\n\n" + detail[-2000:]
            )
        except Exception:
            print(detail, file=sys.stderr)


def _fatal_dialog(title: str, detail: str) -> None:
    """启动阶段就失败时的兜底：写 crash.log + 尽量弹框，没有窗口时退回 stderr。

    windowed exe 没有控制台，所以"写日志"是必须的，弹框只是尽力而为。
    """
    _write_crash_log(detail)
    try:
        from tkinter import messagebox

        messagebox.showerror(
            i18n.tr(APP_TITLE, "Spectra Workbench"), title + "\n\n" + detail[-1500:]
        )
        return
    except Exception:
        pass
    try:
        print(detail, file=sys.stderr)
    except Exception:
        pass


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="spectra",
        description=i18n.tr(
            "光谱处理工具：多光谱处理、测量与导出。",
            "Spectra Workbench: multi-spectrum processing, measurements and export.",
        ),
    )
    parser.add_argument(
        "files",
        nargs="*",
        help=i18n.tr("启动后自动打开的光谱文件", "Spectrum files to open on startup"),
    )
    parser.add_argument(
        "--theme",
        choices=("light", "dark"),
        default=None,
        help=i18n.tr(
            "启动时使用的主题（默认读取配置文件）",
            "Theme to use at startup (defaults to the saved config)",
        ),
    )
    parser.add_argument(
        "--version",
        action="store_true",
        help=i18n.tr("显示版本号后退出", "Print the version and exit"),
    )
    parser.add_argument(
        "--bridge",
        action="store_true",
        help=i18n.tr(
            "启用本地 HTTP 控制桥（供 MCP / CLI 协同控制）",
            "Enable the local HTTP control bridge (for MCP / CLI integration)",
        ),
    )
    parser.add_argument(
        "--bridge-port",
        type=int,
        default=0,
        help=i18n.tr("控制桥端口（默认 0 自动分配）", "Control bridge port (0 = auto)"),
    )
    parser.add_argument(
        "--bridge-file",
        default=None,
        help=i18n.tr("控制桥会话文件路径（覆盖默认 bridge.json）", "Path to bridge session file"),
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    """进程入口；返回进程退出码。"""
    try:
        multiprocessing.freeze_support()  # PyInstaller onefile 必须，源码运行无副作用
    except Exception:
        pass
    raw_args = list(sys.argv[1:] if argv is None else argv)
    if raw_args:
        head = raw_args[0]
        if head == "mcp":
            from .mcp_server import main as mcp_main

            return int(mcp_main(raw_args[1:]))
        if head in ("ctl", "batch"):
            from .cli import main as cli_main

            return int(cli_main(raw_args))
    args = _parse_args(raw_args)
    if args.version:
        # windowed exe 里 sys.stdout 是 None，直接 print 会抛 AttributeError；
        # 静默处理，保证 --version 在打包后仍返回 0（可用于安装/冒烟检查）。
        try:
            print(__version__)
        except Exception:
            pass
        return 0
    # 界面模块延迟到这里导入：--version 快速路径不需要 tkinter/matplotlib，
    # 也就不会因为字体缓存目录不可写而在导入阶段崩溃。
    try:
        from .ui.main_window import MainWindow
        from .ui.theme import apply_theme, get_palette
    except Exception:
        detail = traceback.format_exc()
        _fatal_dialog(
            i18n.tr("启动失败：无法加载界面模块", "Startup failed: cannot load UI modules"), detail
        )
        return 1
    _set_dpi_awareness()

    import tkinter as tk

    try:
        root = tk.Tk()
    except tk.TclError as exc:
        print(
            i18n.tr(
                "无法创建窗口（没有可用的图形环境？）：%s",
                "Cannot create a window (no graphical environment?): %s",
            )
            % exc,
            file=sys.stderr,
        )
        return 2
    config = AppConfig.load()
    if args.theme:
        config.palette = args.theme
    palette = get_palette(config.palette)

    try:
        theme = apply_theme(root, palette)
        window = MainWindow(root, config, palette, theme=theme)
    except Exception:
        detail = traceback.format_exc()
        _fatal_dialog(i18n.tr("启动失败", "Startup failed"), detail)
        try:
            root.destroy()
        except tk.TclError:
            pass
        return 1
    CrashHandler(root, theme).install()

    # 图标是可选的：打包时由 build 脚本提供，缺失不影响启动
    try:
        icon = _resource_path(os.path.join("assets", "app.ico"))
        if icon.is_file():
            root.iconbitmap(str(icon))
    except Exception:
        pass
    files = [path for path in args.files if os.path.isfile(path)]
    if files:
        root.after(120, lambda: window.controller.open_paths(files))
    bridge_server = None
    if args.bridge or os.environ.get("SPECTRA_ENABLE_BRIDGE") == "1":
        try:
            from .bridge import BridgeDispatcher, BridgeServer

            dispatcher = BridgeDispatcher(window.controller, window=window)
            bridge_server = BridgeServer(
                dispatcher,
                port=args.bridge_port,
                session_path=args.bridge_file,
                invoke_on_main=window.invoke_on_main,
            )
            window.attach_bridge(bridge_server)
            bridge_server.start()
        except Exception as exc:
            _write_crash_log(f"Bridge startup failed: {exc}")
    try:
        root.mainloop()
    except KeyboardInterrupt:
        pass
    finally:
        if bridge_server is not None:
            try:
                bridge_server.stop()
            except Exception:
                pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
