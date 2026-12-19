"""菜单：v3 自绘菜单条的条目 spec（文件 / 编辑 / 视图 / 工具 / 日志 / 帮助）。

为什么不再用 tk.Menu：Windows 上原生菜单栏不吃 bg/fg，暗色主题下顶部永远是白条
（v2 最刺眼的缺陷），下拉菜单也无法跟随主题。v3 用 spectra/ui/menu.py 的自绘方案：
应用栏里的 MenuBar + 每次展开时新建的 PopupMenu。

这里只负责"展开时返回一份条目列表"：
- 勾选状态用 checked=lambda: ... 动态取，因此每次展开都是最新状态；
- 文案统一走 i18n.t()（菜单行是展开时新建的 Label，i18n 的全局遍历管不到，
  必须在这里现查词表，语言切换后菜单才会跟着变）。
所有条目与拆分前一一对应，命令（self._xxx / controller.xxx）保持不变。
"""

from __future__ import annotations

import tkinter as tk

from . import i18n
from .menu import check, item, radio, sep, submenu


class MenuMixin:
    """构建应用栏菜单条；条目对 self._xxx 的引用与 v2 的原生菜单完全一致。"""

    # ================================================================ 构建
    def _build_menu(self) -> None:
        bar = getattr(self, "_menubar", None)
        if bar is None:
            return
        # actions._toggle_log_file 会读写这个变量（"自动追加写入日志文件"的勾选状态）
        self._log_file_var = tk.BooleanVar(value=False)
        bar.add_menu(i18n.t("文件"), self._menu_file_entries, mnemonic="f")
        bar.add_menu(i18n.t("编辑"), self._menu_edit_entries, mnemonic="e")
        bar.add_menu(i18n.t("视图"), self._menu_view_entries, mnemonic="v")
        bar.add_menu(i18n.t("工具"), self._menu_tool_entries, mnemonic="t")
        bar.add_menu(i18n.t("日志"), self._menu_log_entries, mnemonic="l")
        bar.add_menu(i18n.t("帮助"), self._menu_help_entries, mnemonic="h")
        bar.bind_mnemonics(self.root)

    def _restyle_menu(self) -> None:
        """换主题：菜单条原地重刷（下拉层每次展开都是新建的，天然是新配色）。"""
        bar = getattr(self, "_menubar", None)
        if bar is not None:
            try:
                bar.on_theme(self.theme)
            except tk.TclError:
                pass
        self._refresh_theme_button()

    # ================================================================ 文件
    def _menu_file_entries(self) -> list:
        return [
            item(
                i18n.t("打开光谱文件…"),
                self._open_files,
                accelerator="Ctrl+O",
                icon="open",
            ),
            sep(),
            item(
                i18n.tr("保存 Pipeline…", "Save Pipeline…"),
                self._save_pipeline,
                icon="save",
                enabled=bool(self.controller.build_repro_plan().steps),
            ),
            item(
                i18n.tr("清除 Pipeline…", "Clear Pipeline…"),
                self._clear_pipeline,
                icon="trash",
                danger=True,
                enabled=bool(self.controller.log.entries),
            ),
            sep(),
            item(i18n.t("另存为当前光谱…"), self._save_current, icon="save"),
            item(i18n.t("导出所选曲线…"), self._save_selected, icon="export"),
            item(i18n.t("另存为全部（每条一个文件）…"), self._save_all_separate),
            item(i18n.t("另存为全部（单文件 X-Y 对）…"), self._save_all_pairwise),
            sep(),
            item(
                i18n.t("保存光谱图片（PNG/SVG/PDF）…"),
                self._save_figure,
                accelerator="Ctrl+S",
                icon="download",
            ),
            item(i18n.t("输出 Word 报告…"), self._export_word, icon="file"),
            item(i18n.t("导出积分面积结果 (CSV)…"), self._export_area_csv, icon="export"),
            item(i18n.t("导出半高全宽结果 (CSV)…"), self._export_fwhm_csv, icon="export"),
            sep(),
            item(i18n.t("导入 Origin（每条一对 X-Y 列）…"), self._import_to_origin, icon="copy"),
            sep(),
            item(i18n.t("清空全部光谱"), self._clear_all, icon="trash", danger=True),
            item(i18n.t("退出"), self.on_close, icon="x"),
        ]

    # ================================================================ 编辑
    def _menu_edit_entries(self) -> list:
        return [
            item(i18n.t("撤销"), self._undo, accelerator="Ctrl+Z", icon="undo"),
            item(i18n.t("重做"), self._redo, accelerator="Ctrl+Y", icon="redo"),
            sep(),
            item(
                i18n.t("全选光谱"),
                self.controller.select_all,
                accelerator="Ctrl+A",
                icon="check",
            ),
            item(i18n.t("取消选择"), self.controller.clear_selection, icon="x"),
            sep(),
            item(
                i18n.t("复制选中曲线数据（Excel / Origin）"),
                self._copy_selected_curves,
                accelerator="Ctrl+Shift+C",
                icon="copy",
            ),
            sep(),
            item(
                i18n.t("删除选中的光谱"),
                self._delete_selected,
                accelerator="Delete",
                icon="trash",
                danger=True,
            ),
        ]

    # ================================================================ 视图
    def _menu_view_entries(self) -> list:
        return [
            item(
                i18n.t("自动适配坐标范围"),
                self._autoscale,
                accelerator="F",
                icon="fit",
            ),
            item(i18n.t("框选缩放（只看框内范围）"), self._toggle_zoom_tool, icon="crop"),
            item(i18n.t("切换横坐标 (nm / eV)"), self._toggle_x_mode, icon="chart"),
            sep(),
            check(
                i18n.t("显示网格线（Nature 默认关闭）"),
                self._toggle_grid,
                checked=lambda: bool(self.controller.state.show_grid),
                icon="grid",
                accelerator="G",
            ),
            check(
                i18n.t("纵轴用对数坐标 (log10)"),
                self._toggle_y_log,
                checked=lambda: self.controller.state.y_log,
                icon="log",
                accelerator="L",
            ),
            check(
                i18n.t("显示图例"),
                self._toggle_legend,
                checked=lambda: bool(self._show_legend),
                icon="legend",
            ),
            check(
                i18n.t("标注数据目录"),
                self._toggle_data_dir,
                checked=lambda: bool(self._show_data_dir),
                icon="folder",
            ),
            check(
                i18n.t("显示定位竖线"),
                self._toggle_vline,
                checked=lambda: bool(self.controller.state.vline_visible),
                accelerator="V",
                icon="crosshair",
            ),
            sep(),
            item(
                i18n.t("清除积分高亮"),
                self.controller.clear_area_highlight,
                icon="clear",
            ),
            item(
                i18n.t("清除半高全宽标注"),
                self.controller.clear_fwhm_marks,
                icon="clear",
            ),
            sep(),
            item(
                i18n.t("调整坐标轴范围…"),
                lambda: self._ask_axis_range("both"),
                icon="resize",
            ),
            submenu(
                i18n.t("曲线配色"),
                [
                    item(i18n.t("单条曲线颜色…"), self._pick_current_curve_color),
                    item(i18n.t("应用渐变配色…"), self._choose_gradient_colors),
                    sep(),
                    item(i18n.t("恢复自动配色"), self._reset_all_curve_colors),
                ],
                icon="palette",
            ),
            sep(),
            radio(
                i18n.t("浅色主题"),
                lambda: self._toggle_theme("light"),
                checked=lambda: self.palette.name == "light",
            ),
            radio(
                i18n.t("暗色主题"),
                lambda: self._toggle_theme("dark"),
                checked=lambda: self.palette.name == "dark",
            ),
            check(
                i18n.t("显示右侧测量 / 日志面板"),
                self._toggle_right_panel,
                checked=lambda: bool(self._right_visible),
            ),
        ]

    # ================================================================ 工具
    def _menu_tool_entries(self) -> list:
        return [
            item(i18n.t("按波长归一化"), self._normalize, icon="normalize"),
            item(i18n.t("按波长缩放…"), self._scale, icon="resize"),
            item(i18n.t("扣基线（点图取波长）…"), self._baseline, icon="baseline"),
            item(i18n.t("上下平移…"), self._offset, icon="move-vertical"),
            item(i18n.t("800nm 突跃矫正"), self._jump_fix, icon="jump"),
            item(i18n.t("按第一激子峰归一化"), self._first_peak, icon="peak"),
            submenu(
                i18n.tr("第一激子峰寻峰方式", "First-peak detection method"),
                [
                    radio(
                        i18n.tr(
                            "能量域多尺度二阶导（推荐）", "Multi-scale 2nd Deriv (Recommended)"
                        ),
                        lambda: self._set_first_peak_method("d2_multiscale"),
                        checked=lambda: self.controller.first_peak_method() == "d2_multiscale",
                    ),
                    radio(
                        i18n.tr(
                            "二阶导 + 红边高斯精修（弱肩峰）",
                            "2nd Deriv + Red-Edge Gaussian Fit",
                        ),
                        lambda: self._set_first_peak_method("d2_red_edge_fit"),
                        checked=lambda: self.controller.first_peak_method() == "d2_red_edge_fit",
                    ),
                    radio(
                        i18n.tr("经典综合（原谱极大 + 二阶差分）", "Classic (Peak + 2nd Diff)"),
                        lambda: self._set_first_peak_method("legacy"),
                        checked=lambda: self.controller.first_peak_method() == "legacy",
                    ),
                ],
                icon="settings",
            ),
            item(i18n.t("平滑…"), self._smooth, icon="wave"),
            item(i18n.t("微分…"), self._differentiate, icon="wave"),
            sep(),
            item(i18n.t("积分面积（框选）"), self._start_area_measure, icon="area"),
            item(i18n.t("半高全宽（框选）"), self._start_fwhm_measure, icon="width"),
            sep(),
            item(
                i18n.t("鼠标拖动平移"),
                lambda: self._toggle_drag_tool("shift"),
                icon="drag",
            ),
            item(
                i18n.t("鼠标拖动缩放"),
                lambda: self._toggle_drag_tool("scale"),
                icon="resize",
            ),
        ]

    # ================================================================ 日志
    def _menu_log_entries(self) -> list:
        return [
            item(i18n.t("查看处理日志…"), self._show_log, icon="history"),
            item(i18n.t("导出日志 (TXT/JSON/CSV)…"), self._export_log, icon="export"),
            item(i18n.t("生成复现脚本 (Python)…"), self._export_repro, icon="file"),
            sep(),
            item(i18n.t("读取日志并复现…"), self._replay_log, icon="refresh"),
            item(i18n.t("读取日志并生成复现脚本…"), self._repro_from_log, icon="file"),
            sep(),
            check(
                i18n.t("自动追加写入日志文件…"),
                self._toggle_log_file,
                checked=lambda: bool(self._log_file_var.get()),
                icon="save",
            ),
            item(i18n.t("清空日志"), self.controller.clear_log, icon="trash"),
        ]

    # ================================================================ 帮助
    def _menu_help_entries(self) -> list:
        return [
            item(
                i18n.t("快捷键总览"),
                self._show_shortcuts,
                accelerator="F1",
                icon="keyboard",
            ),
            item(i18n.t("关于"), self._show_about, icon="info"),
        ]
