"""v3 集成冒烟：把新外壳/面板/画布/菜单/dialog 的关键路径都走一遍，收集异常。

不验证"好不好看"（那看截图），只验证"点了不炸、状态对得上"。
"""

import os
import sys
import time
import traceback
from pathlib import Path
from tempfile import TemporaryDirectory

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)

import tkinter as tk  # noqa: E402

from examples.make_demo import write_demo  # noqa: E402
from spectra.config import AppConfig  # noqa: E402
from spectra.ui import i18n  # noqa: E402
from spectra.ui.main_window import MainWindow  # noqa: E402
from spectra.ui.theme import apply_theme, get_palette  # noqa: E402

workspace = TemporaryDirectory(prefix="spectra-smoke-")
directory = Path(workspace.name)
os.environ["APPDATA"] = str(directory / "appdata")
os.environ["XDG_CONFIG_HOME"] = str(directory / "appdata")
FILES = write_demo(directory / "samples")

report = {"steps": [], "errors": []}


def step(name, fn):
    try:
        value = fn()
        report["steps"].append({"name": name, "ok": True, "value": repr(value)[:120]})
        return value
    except Exception as exc:
        report["errors"].append(
            {
                "name": name,
                "error": "%s: %s" % (type(exc).__name__, exc),
                "tb": traceback.format_exc()[-1500:],
            }
        )
        return None


root = tk.Tk()
root.withdraw()
cfg = AppConfig()
cfg.palette = "light"
cfg.right_panel = False
cfg.window_geometry = "1400x880+20+10"
pal = get_palette("light")
th = apply_theme(root, pal)
win = MainWindow(root, cfg, pal, theme=th)


def pump(seconds=0.15):
    end = time.time() + seconds
    while time.time() < end:
        root.update()


pump(0.3)


def open_demo():
    count, failures = win.controller.open_paths(FILES)
    assert count == len(FILES) and not failures
    return count


# ---- 数据 ----
step("open_paths", open_demo)
pump(0.3)
step("select_all", lambda: win.controller.select_all())
pump(0.1)
step("count", lambda: len(win.controller.state.spectra))

# ---- 处理 ----
step("normalize", win.controller.apply_normalize)
pump(0.05)
step("baseline", win.controller.apply_baseline)
pump(0.05)
step("scale", lambda: win.controller.apply_scale(1.2))
pump(0.05)
step("offset", lambda: win.controller.apply_offset(0.1))
pump(0.05)
step("first_peak", win.controller.apply_first_peak)
pump(0.05)
step("jump_fix", win.controller.apply_jump_fix)
pump(0.05)
step("undo", win.controller.undo)
pump(0.05)
step("redo", win.controller.redo)
pump(0.05)

# ---- 测量 ----
step("measure_fwhm", lambda: win.controller.measure_fwhm(455.0, 490.0))
pump(0.15)
step("measure_area", lambda: win.controller.measure_area(440.0, 500.0))
pump(0.15)
step("set_vline", lambda: win.controller.set_vline(520.0))
pump(0.05)

# ---- 视图开关（新图标按钮） ----
for name, fn in (
    ("toggle_grid", win._toggle_grid),
    ("toggle_ylog", win._toggle_y_log),
    ("toggle_legend", win._toggle_legend),
    ("toggle_vline", win._toggle_vline),
    ("autoscale", win._autoscale),
    ("zoom_tool", win._toggle_zoom_tool),
    ("xmode", win._toggle_x_mode),
):
    step(name, fn)
    pump(0.12)
step("xmode_back", win._toggle_x_mode)
pump(0.1)
step("zoom_tool_off", win._toggle_zoom_tool)
pump(0.1)

# ---- 右栏 ----
step("right_panel_on", win._toggle_right_panel)
pump(0.25)
step("right_tab_log", lambda: win._show_right_tab("log"))
pump(0.2)
step("right_tab_history", lambda: win._show_right_tab("history"))
pump(0.2)
step("right_tab_measure", lambda: win._show_right_tab("measure"))
pump(0.2)
step("right_panel_off", win._toggle_right_panel)
pump(0.2)
step("right_panel_on2", win._toggle_right_panel)
pump(0.2)

# ---- 主题切换（原地重刷） ----
step("theme_dark", lambda: win._toggle_theme("dark"))
pump(0.5)
step("dark_check", lambda: win.palette.name)
step("theme_light", lambda: win._toggle_theme("light"))
pump(0.5)
step("light_check", lambda: win.palette.name)

# ---- 语言切换 ----
step("lang_en", win._toggle_language)
pump(0.4)
step("lang_check", i18n.get_language)
step("lang_zh", win._toggle_language)
pump(0.4)

# ---- 导出（走真实写盘路径） ----
out_dir = str(directory / "exports")
os.makedirs(out_dir, exist_ok=True)
step(
    "export_figure",
    lambda: win.controller.export_figure(os.path.join(out_dir, "fig.png"), win.canvas.save_figure),
)
step(
    "export_word",
    lambda: win.controller.export_word(
        os.path.join(out_dir, "report.docx"), win.canvas.save_figure
    ),
)
step("export_log", lambda: win.controller.export_log(os.path.join(out_dir, "log.txt")))
step("export_repro", lambda: win.controller.export_repro_script(os.path.join(out_dir, "repro.py")))
step("export_area_csv", lambda: win.controller.export_area_csv(os.path.join(out_dir, "area.csv")))
step("export_fwhm_csv", lambda: win.controller.export_fwhm_csv(os.path.join(out_dir, "fwhm.csv")))

# ---- 选择 / 可见性 / 重命名 ----
first = win.controller.state.spectra[0]
second = win.controller.state.spectra[1]
step("select_one", lambda: win.controller.set_selection([first.id]))
pump(0.1)
step("toggle_visibility", lambda: win.controller.set_visible(second.id, False))
pump(0.1)
step("rename", lambda: win.controller.rename_spectrum(first.id, "改名测试"))
pump(0.1)


# ---- 对话框：弹出来再自动关掉（不阻塞） ----
def _close_toplevels():
    for child in list(root.winfo_children()):
        if isinstance(child, tk.Toplevel):
            try:
                child.grab_release()
            except tk.TclError:
                pass
            try:
                child.destroy()
            except tk.TclError:
                pass


def dialog_probe(name, opener):
    """先挂一个 after 关窗回调，再调用 opener（它可能阻塞在 wait_window 里）。"""
    try:
        root.after(350, _close_toplevels)
        opener()
        _close_toplevels()
        report["steps"].append({"name": "dialog:" + name, "ok": True, "value": "opened"})
    except Exception as exc:
        report["errors"].append(
            {
                "name": "dialog:" + name,
                "error": "%s: %s" % (type(exc).__name__, exc),
                "tb": traceback.format_exc()[-1500:],
            }
        )
    pump(0.1)


for name, opener in (
    ("shortcuts", win._show_shortcuts),
    ("about", win._show_about),
    ("axis_range_x", lambda: win._ask_axis_range("x")),
    ("axis_range_y", lambda: win._ask_axis_range("y")),
    ("axis_range_both", lambda: win._ask_axis_range("both")),
    ("offset_input", win._offset),
    ("scale_input", win._scale),
    ("log_view", win._show_log),
    ("export_log_dialog", None),
):
    if opener is None:
        continue
    dialog_probe(name, opener)

# ---- 重新选中并收尾 ----
step("select_all2", lambda: win.controller.select_all())
pump(0.15)
pump(0.2)

errors = report["errors"]
print("STEPS:", len(report["steps"]), "ERRORS:", len(errors))
for item in errors:
    print("----", item["name"], "->", item["error"])
    print(item["tb"][-700:])

root.destroy()
workspace.cleanup()
sys.exit(1 if errors else 0)
