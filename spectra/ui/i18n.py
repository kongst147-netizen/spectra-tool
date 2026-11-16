"""轻量界面语言切换：中文 / English。

实现方式：UI 控件构建时仍写中文（保持代码可读），切换时按中英对照表
原地替换 Label / Button / 自绘按钮 / Chip / SectionHeader / StatTile / tooltip
的文本，不重建控件、不丢运行状态。动态文案（带参数的状态栏 / Toast）由
调用方用 tr(中文, English) % args 现取，两种语言都正确。

tkinter 在这里延迟导入：controller.py 也要用 tr() 拼状态文案，而分层测试要求
"controller 不能 import tkinter"，所以模块导入阶段不能碰 tkinter。
"""

from __future__ import annotations

LANGUAGES = ("zh", "en")
# 默认英文：配置里没写语言时按英文启动（详见 AppConfig.language）
_current = "en"

ZH_TO_EN = {
    # 布局 / 面板
    "光谱项目": "Spectra",
    "光谱": "Spectra",
    "光谱预览": "Preview",
    "检查器": "Inspector",
    "测量": "Measure",
    "日志": "Log",
    "历史": "History",
    "最近结果": "Latest result",
    "尚未测量": "No measurements yet",
    "处理日志": "Processing log",
    "操作历史": "History",
    "删除": "Delete",
    "清空": "Clear",
    "打开数据": "Open data",
    "处理工具": "Processing tools",
    "作用于选中的光谱": "Applies to selected spectra",
    "数据处理": "Data processing",
    "平移缩放": "Shift / scale",
    "归一化": "Normalize",
    "扣基线": "Baseline",
    "扣基线（点图）": "Baseline (pick)",
    "800 nm 矫正": "800 nm fix",
    "首峰归一化": "First-peak norm.",
    "拖动平移": "Drag shift",
    "输入平移…": "Shift…",
    "拖动缩放": "Drag scale",
    "输入缩放…": "Scale…",
    "清除标注": "Clear marks",
    "适配": "Fit",
    "框选": "Zoom box",
    "网格": "Grid",
    "对数": "Log Y",
    "图例": "Legend",
    "收起": "Collapse",
    "复制": "Copy",
    "导出日志": "Export log",
    "光谱平滑": "Smooth spectra",
    "平滑…": "Smooth…",
    "选择方法和窗口，平滑选中的光谱": "Choose a method and window to smooth selected spectra",
    "光谱微分": "Differentiate spectra",
    "微分…": "Differentiate…",
    "计算选中光谱对波长的一阶和二阶导数": "Compute first and second wavelength derivatives for selected spectra",
    "原谱": "Original",
    "一阶微分": "1st derivative",
    "二阶微分": "2nd derivative",
    "原谱 + 一阶微分": "Original + 1st derivative",
    "原谱 + 二阶微分": "Original + 2nd derivative",
    "微分拖动调整": "Drag derivative",
    "复现脚本": "Repro script",
    "半高全宽": "FWHM",
    "积分面积": "Area",
    "视图已锁定": "View locked",
    "视图：自动": "View: Auto",
    "视图：已锁定": "View: Locked",
    "F1 快捷键": "F1 Shortcuts",
    "结束 (Esc)": "Done (Esc)",
    "过滤光谱名称…": "Filter spectra…",
    "还没有可撤销的操作": "Nothing to undo yet",
    "每次处理都会记录对象、参数与结果，可导出为追溯凭据": (
        "Every operation records its target, parameters and result for traceability"
    ),
    "用左侧「积分面积 / 半高全宽」框选区间，结果显示在这里": (
        "Use Area / FWHM in the Tools menu; results appear here"
    ),
    "就绪 · 请打开光谱文件（Ctrl+O）": "Ready · Open a spectrum (Ctrl+O)",
    "就绪": "Ready",
    "尚未打开文件": "No file open",
    "光谱处理工具": "Spectra Workbench",
    # 应用栏 / 画布头 / 状态栏
    "切换界面语言（中文 / English）": "Switch language (Chinese / English)",
    "快捷键总览（F1）": "Keyboard shortcuts (F1)",
    "显示 / 隐藏检查器（测量 · 日志 · 历史）": "Show / hide inspector (measure · log · history)",
    "切换明暗主题": "Toggle light / dark theme",
    "删除选中的光谱（Delete）": "Delete selected spectra (Delete)",
    "图例：显示 / 隐藏": "Show / hide legend",
    "对数纵轴（L）": "Log y-axis (L)",
    "网格线（G）": "Grid lines (G)",
    "框选缩放：拖出要看的范围": "Zoom box: drag the range to view",
    "适配坐标范围（F）": "Fit axis range (F)",
    "收起检查器（视图菜单可重新打开）": "Collapse inspector (reopen from View menu)",
    # 左栏处理工具（按钮与悬停说明）
    "按每条光谱自身的最大值归一化到 0–1（作用于选中的光谱）": (
        "Normalize each spectrum to 0–1 by its own maximum (selected spectra)"
    ),
    "点曲线取基准波长，扣掉该波长处的基线（作用于选中的光谱）": (
        "Pick a wavelength on the plot and subtract its baseline (selected spectra)"
    ),
    "修正 800 nm 附近的突跃（作用于选中的光谱）": (
        "Correct the jump around 800 nm (selected spectra)"
    ),
    "按第一激子峰归一化（作用于选中的光谱）": (
        "Normalize at the first exciton peak (selected spectra)"
    ),
    "在图上按住曲线上下拖动来平移数值（作用于选中的光谱，Esc 退出）": (
        "Drag the curve vertically to shift values (selected spectra; Esc to exit)"
    ),
    "在图上按住曲线拖动来缩放数值（作用于选中的光谱，Esc 退出）": (
        "Drag the curve to scale values (selected spectra; Esc to exit)"
    ),
    "输入平移量，直接修改数值（作用于选中的光谱）": (
        "Enter a shift amount to change values directly (selected spectra)"
    ),
    "输入缩放系数，直接修改数值（作用于选中的光谱）": (
        "Enter a scale factor to change values directly (selected spectra)"
    ),
    "在图上框选波长区间，计算积分面积（作用于选中的光谱）": (
        "Drag a wavelength range to integrate its area (selected spectra)"
    ),
    "在图上框选波长区间，计算半高全宽 FWHM（作用于选中的光谱）": (
        "Drag a wavelength range to compute FWHM (selected spectra)"
    ),
    "清除图上的积分高亮与 FWHM 标注": "Clear area highlights and FWHM marks on the plot",
    "撤销上一步处理（Ctrl+Z）": "Undo the last operation (Ctrl+Z)",
    "重做被撤销的处理（Ctrl+Y）": "Redo the undone operation (Ctrl+Y)",
    # 右栏：日志 / 历史
    "已截断": "Truncated",
    "导出处理日志（TXT / JSON / CSV）": "Export processing log (TXT / JSON / CSV)",
    "生成可直接运行的 Python 复现脚本": "Generate a runnable Python repro script",
    "复制整段日志到剪贴板": "Copy the whole log to the clipboard",
    "双击一条历史：回退 / 前进到该步": "Double-click a history entry to jump back / forward",
    # 动态消息里出现的固定片段
    "按波长缩放": "Scale at wavelength",
    "上下平移": "Shift vertically",
    "800nm 突跃矫正": "Correct 800 nm jump",
    # 菜单
    "文件": "File",
    "编辑": "Edit",
    "视图": "View",
    "工具": "Tools",
    "帮助": "Help",
    "打开光谱文件…": "Open spectra…",
    "另存为当前光谱…": "Save current spectrum as…",
    "导出所选曲线": "Export selected curves",
    "导出所选曲线…": "Export selected curves…",
    "另存为全部（每条一个文件）…": "Save all (one file per spectrum)…",
    "另存为全部（单文件 X-Y 对）…": "Save all (single X-Y file)…",
    "保存光谱图片（PNG/SVG/PDF）…": "Save figure (PNG/SVG/PDF)…",
    "输出 Word 报告…": "Export Word report…",
    "导入 Origin（每条一对 X-Y 列）…": "Copy to Origin (X-Y pairs)…",
    "清空全部光谱": "Clear all spectra",
    "退出": "Quit",
    "撤销": "Undo",
    "重做": "Redo",
    "全选光谱": "Select all spectra",
    "取消选择": "Clear selection",
    "删除选中的光谱": "Delete selected spectra",
    "自动适配坐标范围": "Auto-fit axes",
    "框选缩放（只看框内范围）": "Zoom to box",
    "切换横坐标 (nm / eV)": "Toggle x-axis (nm / eV)",
    "显示网格线（Nature 默认关闭）": "Show grid (off by Nature style)",
    "显示网格线": "Show grid",
    "隐藏该光谱": "Hide this spectrum",
    "显示该光谱": "Show this spectrum",
    "只选中此条": "Select only this one",
    "调整坐标范围（横 + 纵）…": "Set axis range (x + y)…",
    "只调纵轴范围…": "Set y range only…",
    "只调横轴范围…": "Set x range only…",
    "纵轴用对数坐标 (log10)": "Log10 y-axis",
    "显示图例": "Show legend",
    "标注数据目录": "Show data folder",
    "复制选中曲线数据": "Copy selected curves",
    "复制选中曲线数据到剪贴板": "Copy selected curve data to the clipboard",
    "复制曲线数据到剪贴板": "Copy curve data to the clipboard",
    "标注数据目录（导出图片时一并带上）": "Show data folder (also in exported images)",
    "显示定位竖线": "Show guide line",
    "清除积分高亮": "Clear area highlight",
    "清除半高全宽标注": "Clear FWHM marks",
    "调整坐标轴范围…": "Set axis range…",
    "浅色主题": "Light theme",
    "暗色主题": "Dark theme",
    "显示右侧测量 / 日志面板": "Show right panel (measure / log)",
    "曲线配色": "Curve colors",
    "单条曲线颜色…": "Curve color…",
    "应用渐变配色…": "Apply gradient colors…",
    "恢复自动配色": "Reset auto colors",
    "曲线颜色": "Curve color",
    "曲线颜色…": "Curve color…",
    "应用渐变配色": "Apply gradient colors",
    "渐变方案": "Gradient presets",
    "选中曲线": "Selected spectra",
    "全部曲线": "All spectra",
    "反向渐变": "Reverse gradient",
    "应用到": "Apply to",
    "点击设置曲线颜色": "Click to set curve color",
    "选择渐变方案，拖动渐变条连续取色；也可直接输入十六进制。": (
        "Choose a gradient, drag the strip for continuous colors, or enter a hex value."
    ),
    "沿所选渐变等距给曲线分配颜色；自定义颜色会被覆盖。": (
        "Distribute colors evenly along the selected gradient; custom colors will be replaced."
    ),
    "请输入 #rrggbb": "Enter #rrggbb",
    "按波长归一化": "Normalize at wavelength",
    "按波长缩放…": "Scale at wavelength…",
    "扣基线（点图取波长）…": "Subtract baseline (pick wavelength)…",
    "上下平移…": "Shift vertically…",
    "按第一激子峰归一化": "Normalize at first exciton peak",
    "积分面积（框选）": "Area (box select)",
    "半高全宽（框选）": "FWHM (box select)",
    "鼠标拖动平移": "Drag to shift",
    "鼠标拖动缩放": "Drag to scale",
    "查看处理日志…": "View processing log…",
    "导出日志 (TXT/JSON/CSV)…": "Export log (TXT/JSON/CSV)…",
    "生成复现脚本 (Python)…": "Generate repro script (Python)…",
    "读取日志并复现…": "Replay log…",
    "读取日志并生成复现脚本…": "Read log and generate repro script…",
    "自动追加写入日志文件…": "Auto-append to log file…",
    "清空日志": "Clear log",
    "导出积分面积结果 (CSV)…": "Export area results (CSV)…",
    "导出半高全宽结果 (CSV)…": "Export FWHM results (CSV)…",
    "快捷键总览": "Keyboard shortcuts",
    "快捷键": "Shortcuts",
    "离屏操作都能用键盘完成；Esc 随时取消当前工具": (
        "Every action works from the keyboard; Esc cancels the current tool"
    ),
    "关闭": "Close",
    "打开光谱文件": "Open spectra",
    "保存光谱图片": "Save figure",
    "聚焦光谱过滤框": "Focus the spectrum filter",
    "显示 / 隐藏网格": "Toggle grid",
    "线性 / 对数纵轴": "Linear / log y-axis",
    "显示 / 隐藏定位竖线": "Toggle guide line",
    "鼠标拖动平移工具（再按退出）": "Drag-to-shift tool (press again to exit)",
    "列表聚焦时切换当前光谱（+Shift 连选）": "Switch current spectrum in the list (+Shift extends)",
    "列表聚焦时重命名当前光谱": "Rename current spectrum in the list",
    "列表聚焦时显示 / 隐藏当前光谱": "Toggle current spectrum in the list",
    "微调定位竖线 0.1 nm（+Shift 1 nm）": "Nudge guide line 0.1 nm (+Shift 1 nm)",
    "退出当前工具 / 测量，再按清除标注": (
        "Exit the current tool / measurement; press again to clear marks"
    ),
    "快捷键总览（本窗口）": "Keyboard shortcuts (this window)",
    "滚轮": "Mouse wheel",
    "以光标为中心缩放（+Shift 只缩横轴）": "Zoom at cursor (+Shift: x-axis only)",
    "数值框 ↑ / ↓": "Numeric field ↑ / ↓",
    "微调 ±1（+Shift ±10，+Ctrl ±0.1）": "Step ±1 (+Shift ±10, +Ctrl ±0.1)",
    "双击坐标轴": "Double-click an axis",
    "手动调整坐标范围": "Set the axis range manually",
    "右键图表": "Right-click the plot",
    "视图菜单（对数 / 网格 / 范围）": "View menu (log / grid / range)",
    "双击列表项": "Double-click a list item",
    "重命名光谱": "Rename the spectrum",
    "关于": "About",
    # 对话框兜底（调用方可能仍传中文按钮名 / 标题）
    "确定": "OK",
    "取消": "Cancel",
    "应用": "Apply",
    "复制全部": "Copy all",
    "复制详情": "Copy details",
    "已复制": "Copied",
    "详情": "Details",
    "收起详情": "Hide details",
    "准备中…": "Preparing…",
    "色值": "Hex",
    "自动适配": "Auto-fit",
    "已复制到剪贴板": "Copied to clipboard",
    "应用渐变": "Apply gradient",
}


EN_TO_ZH = {en: zh for zh, en in ZH_TO_EN.items()}


def _tk():
    """延迟导入 tkinter（controller 引用本模块时不能把 GUI 依赖带进来）。"""
    import tkinter

    return tkinter


def get_language() -> str:
    return _current


def is_en() -> bool:
    return _current == "en"


def set_language(lang: str) -> str:
    global _current
    _current = lang if lang in LANGUAGES else "zh"
    return _current


def tr(zh: str, en: str) -> str:
    """中英文成对给出；带参数的动态文案由调用方拼好再格式化。"""
    return en if _current == "en" else zh


class language_scope:
    """临时切换"当前语言"，退出时还原。

    用途：复现校验报告这类**写进文件的可追溯凭据**要固定中文（与处理日志一致），
    不能因为界面语言切到英文就变成英文——否则历史日志、导出的报告、测试断言
    会随语言漂移。界面文案仍然跟随 _current。
    """

    def __init__(self, lang: str):
        self._lang = lang if lang in LANGUAGES else _current
        self._previous = _current

    def __enter__(self) -> str:
        global _current
        self._previous = _current
        _current = self._lang
        return _current

    def __exit__(self, *_exc) -> None:
        global _current
        _current = self._previous


def t(zh: str) -> str:
    """按对照表翻译已有中文文案（没有词条时原样返回）。

    菜单/右键菜单是"每次展开时现建"的，用这个函数取文案就能天然跟随语言切换，
    不需要把新控件注册进 apply_language 的遍历。
    """
    return ZH_TO_EN.get(zh, zh) if _current == "en" else zh


def localize(text: str) -> str:
    """把一段文案对齐到当前语言（中文查正向表，英文查反向表）。"""
    value = str(text or "")
    if _current == "en":
        return ZH_TO_EN.get(value, value)
    return EN_TO_ZH.get(value, value)


def count_text(count: int) -> str:
    if not is_en():
        return "%d 条" % count
    return "%d item" % count if count == 1 else "%d items" % count


def _target(text: str, lang: str) -> str | None:
    """查表：返回 text 在 lang 下的译文（没有词条返回 None）。"""
    return ZH_TO_EN.get(text) if lang == "en" else EN_TO_ZH.get(text)


def _translate_var(widget, lang: str) -> None:
    """textvariable 型标签（状态栏 / 悬停读数等）按当前值双向查表替换。"""
    tk = _tk()
    try:
        var_name = widget.cget("textvariable")
    except (tk.TclError, AttributeError):
        return
    if not var_name:
        return
    try:
        value = widget.getvar(var_name)
    except tk.TclError:
        return
    if not isinstance(value, str) or not value:
        return
    translated = _target(value, lang)
    if translated is not None and translated != value:
        try:
            widget.setvar(var_name, translated)
        except tk.TclError:
            pass


def _iter_text_slots(widget, tk):
    """产出控件上的静态文案槽：(key, getter, setter)。

    覆盖三类：普通 tk/ttk 控件的 -text 选项、自绘控件（ToolButton / Chip /
    SectionHeader）的 _text + set_text、StatTile 的 caption / footnote。
    """
    slots = []
    try:
        text = widget.cget("text")
    except (tk.TclError, AttributeError):
        text = None
    if isinstance(text, str) and text:
        slots.append(
            (
                "text",
                lambda w=widget: str(w.cget("text")),
                lambda value, w=widget: w.configure(text=value),
            )
        )
    setter = getattr(widget, "set_text", None)
    if callable(setter):

        def get_self(w=widget) -> str:
            value = getattr(w, "text", None)
            if not isinstance(value, str):
                value = getattr(w, "_text", "")
            return str(value or "")

        slots.append(("self", get_self, setter))
    if hasattr(widget, "_caption") and callable(getattr(widget, "set_data", None)):
        for attr in ("caption", "footnote"):

            def get_attr(w=widget, a=attr) -> str:
                return str(getattr(w, "_" + a, "") or "")

            def set_attr(value, w=widget, a=attr) -> None:
                w.set_data(**{a: value})

            slots.append((attr, get_attr, set_attr))
    return slots


def _translate_text(widget, lang: str) -> None:
    """按词表原地替换控件文案；切回中文时用记录的原文还原。"""
    tk = _tk()
    cache = getattr(widget, "_i18n_zh", None)
    if not isinstance(cache, dict):
        cache = {}
        widget._i18n_zh = cache
    for key, getter, setter in _iter_text_slots(widget, tk):
        try:
            text = getter()
        except (tk.TclError, AttributeError):
            continue
        if not text:
            continue
        if lang == "en":
            if key in cache:
                continue
            target = ZH_TO_EN.get(text)
            if target is not None:
                cache[key] = text
                try:
                    setter(target)
                except tk.TclError:
                    pass
            elif text in EN_TO_ZH:
                # 构造时已用 tr() 写成英文：记下中文原文，切回中文才能还原
                cache[key] = EN_TO_ZH[text]
        else:
            original = cache.pop(key, None)
            if original is not None:
                try:
                    setter(original)
                except tk.TclError:
                    pass
                continue
            target = EN_TO_ZH.get(text)
            if target is not None:
                try:
                    setter(target)
                except tk.TclError:
                    pass


def _translate_tooltip(widget, lang: str) -> None:
    """自绘按钮 / 图标按钮的 tooltip 是构造时固定的，这里按词表切换。"""
    text = getattr(widget, "_tooltip_text", None)
    if not isinstance(text, str) or not text:
        return
    original = getattr(widget, "_i18n_tooltip_zh", None)
    if lang == "en":
        if original is not None:
            return
        target = ZH_TO_EN.get(text)
        if target is not None:
            widget._i18n_tooltip_zh = text
            widget._tooltip_text = target
        elif text in EN_TO_ZH:
            widget._i18n_tooltip_zh = EN_TO_ZH[text]
    else:
        target = original if original is not None else EN_TO_ZH.get(text)
        if target is not None:
            widget._tooltip_text = target
            widget._i18n_tooltip_zh = None


def _translate_segments(widget, lang: str) -> None:
    """分段控件（检查器页签 / nm-eV）的文案在构造时固定，按词表整组替换。"""
    segments = getattr(widget, "_segments", None)
    if not isinstance(segments, list) or not segments:
        return
    if not callable(getattr(widget, "_redraw", None)):
        return
    originals = getattr(widget, "_i18n_segments_zh", None)
    if lang == "en":
        if isinstance(originals, list):
            return
        translated = []
        originals = []
        changed = False
        for value, label in segments:
            originals.append((value, label))
            target = ZH_TO_EN.get(label)
            if target is not None:
                changed = True
                translated.append((value, target))
            elif label in EN_TO_ZH:
                changed = True
                translated.append((value, label))
            else:
                translated.append((value, label))
        if not changed:
            return
        widget._i18n_segments_zh = originals
        widget._segments = translated
    else:
        if not isinstance(originals, list):
            return
        widget._segments = list(originals)
        widget._i18n_segments_zh = None
    tk = _tk()
    try:
        metrics = getattr(widget, "_apply_metrics", None)
        if callable(metrics):
            metrics()
        widget._redraw()
    except tk.TclError:
        pass


def _translate_menu(menu, lang: str) -> None:
    tk = _tk()
    try:
        end = menu.index("end")
    except tk.TclError:
        return
    if end is None:
        return
    originals = getattr(menu, "_i18n_zh", None)
    if originals is None:
        originals = {}
        menu._i18n_zh = originals
    for index in range(int(end) + 1):
        try:
            kind = menu.type(index)
            label = menu.entrycget(index, "label")
        except tk.TclError:
            continue
        if kind == "cascade":
            try:
                submenu = menu.nametowidget(menu.entrycget(index, "menu"))
            except (tk.TclError, KeyError):
                submenu = None
            if submenu is not None:
                _translate_menu(submenu, lang)
        if not label:
            continue
        if lang == "en":
            if index not in originals:
                translated = ZH_TO_EN.get(str(label))
                if translated is not None:
                    originals[index] = str(label)
                    try:
                        menu.entryconfigure(index, label=translated)
                    except tk.TclError:
                        pass
        elif index in originals:
            try:
                menu.entryconfigure(index, label=originals.pop(index))
            except tk.TclError:
                pass


def translate_menu(menu) -> None:
    """右键菜单等按需创建的菜单，弹出前按当前语言刷一次。"""
    _translate_menu(menu, _current)


def _walk(widget, lang: str) -> None:
    tk = _tk()
    if isinstance(widget, tk.Menu):
        _translate_menu(widget, lang)
        return
    _translate_var(widget, lang)
    _translate_text(widget, lang)
    _translate_tooltip(widget, lang)
    _translate_segments(widget, lang)
    try:
        children = widget.winfo_children()
    except tk.TclError:
        return
    for child in children:
        _walk(child, lang)


def apply_language(root, lang: str) -> str:
    """切换当前语言并把 root 下（含各类 Toplevel 与菜单栏）的文案刷新一遍。"""
    set_language(lang)
    try:
        menu_name = root.cget("menu")
    except Exception:
        menu_name = ""
    if menu_name:
        try:
            _walk(root.nametowidget(menu_name), _current)
        except Exception:
            pass
    _walk(root, _current)
    return _current
