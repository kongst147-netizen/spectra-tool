"""导出与写盘工具。

契约第 7 节只给 core 定义了"复现脚本"和"校验"，没有导出图片/Word/CSV 的 API；
但 UI 又必须能导出，所以把"唯一允许写文件的地方"集中在这个模块，controller
不做裸 open()。这样既守住"ui 不散落 IO"的底线，也方便以后把导出逻辑上收到
core/export.py（只需把这里的函数搬过去，调用点不变）。

所有函数只负责"把给定数据写成文件"，不做任何数值变换。
"""

from __future__ import annotations

import csv
import errno
import os
import tempfile
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path

import numpy as np

from .._compat import zip_strict
from ..core.io.standalone import spectrum_filenames
from ..core.model import Spectrum, XMode

SPECTRUM_TEXT_FORMAT = "%.8g"


class SourceOverwriteError(OSError):
    """导出路径指向已加载的源文件。"""


def check_export_paths(paths, spectra: list[Spectrum]) -> None:
    sources = {os.path.normcase(os.path.realpath(sp.path)) for sp in spectra if sp.path}
    for path in paths:
        if os.path.normcase(os.path.realpath(path)) in sources:
            raise SourceOverwriteError(path)


def write_table(
    path: str, header, rows, *, encoding="utf-8", exclusive=False, delimiter=None
) -> str:
    """写完表格再提交文件；逐条导出时独占目标文件名。"""
    if delimiter is None:
        delimiter = "," if str(path).lower().endswith(".csv") else "\t"
    tmp_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", dir=Path(path).absolute().parent, encoding=encoding, newline="", delete=False
        ) as f:
            tmp_path = Path(f.name)
            writer = csv.writer(f, delimiter=delimiter)
            writer.writerow(header)
            writer.writerows(rows)
        if exclusive and os.name != "nt":
            os.link(tmp_path, path)
        else:
            replace = os.rename if exclusive else os.replace  # Windows rename 不覆盖目标
            replace(tmp_path, path)
            tmp_path = None
    finally:
        if tmp_path is not None:
            tmp_path.unlink(missing_ok=True)
    return path


# ---------------------------------------------------------------- 光谱数据


def write_spectrum_text(path: str, wl, values, *, exclusive=False) -> str:
    """单条光谱写成两列文本（与 v1 的 _write_file 格式一致）。"""
    points = zip_strict(np.asarray(wl, dtype=float), np.asarray(values, dtype=float))
    rows = ((SPECTRUM_TEXT_FORMAT % x, SPECTRUM_TEXT_FORMAT % y) for x, y in points)
    return write_table(path, ("Wavelength (nm)", "Signal"), rows, exclusive=exclusive)


def write_all_separate(base_path: str, spectra: list[Spectrum]) -> list[str]:
    """每条光谱一个文件：文件名 = 目标名 + 光谱名 + 扩展名。"""
    root, ext = os.path.splitext(base_path)
    directory, prefix = os.path.split(root)
    names = spectrum_filenames((sp.name for sp in spectra), prefix + "_", ext)
    targets = [os.path.join(directory, name) for name in names]
    check_export_paths(targets, spectra)
    for target in targets:
        if os.path.lexists(target):
            raise FileExistsError(errno.EEXIST, os.strerror(errno.EEXIST), target)
    for target, sp in zip_strict(targets, spectra):
        write_spectrum_text(target, sp.wl, sp.values, exclusive=True)
    return targets


def _mode(x_mode) -> XMode:
    return XMode.EV if str(getattr(x_mode, "value", x_mode)).lower().endswith("ev") else XMode.NM


def x_label(x_mode) -> str:
    return "Energy (eV)" if _mode(x_mode) == XMode.EV else "Wavelength (nm)"


def series_from_spectra(
    spectra: list[Spectrum], x_mode=XMode.NM
) -> list[tuple[str, np.ndarray, np.ndarray]]:
    """整理成 (名称, x, y)，各自保留自己的横坐标轴。"""
    mode = _mode(x_mode)
    series = []
    for sp in spectra:
        x, y = sp.display_xy(mode)
        series.append((sp.name, np.asarray(x, dtype=float), np.asarray(y, dtype=float)))
    return series


def pairwise_rows(
    series: list[tuple[str, np.ndarray, np.ndarray]], x_mode=XMode.NM
) -> Iterator[list[str]]:
    """成对 X/Y 列的矩形表，短列在行末留空。"""
    label = x_label(x_mode)
    headers = []
    for name, _x, _y in series:
        headers += ["%s (%s)" % (label, name), name]
    yield headers
    n_rows = max((max(x.size, y.size) for _n, x, y in series), default=0)
    for i in range(n_rows):
        row = []
        for _n, x, y in series:
            row.append("%.8g" % x[i] if i < x.size else "")
            row.append("%.8g" % y[i] if i < y.size else "")
        yield row


def write_pairwise(
    base_path: str, spectra: list[Spectrum], x_mode=XMode.NM
) -> tuple[str, int, int]:
    """将多条光谱写进一个表格，各自保留自己的横轴。"""
    rows = pairwise_rows(series_from_spectra(spectra, x_mode), x_mode)
    headers = next(rows)
    write_table(base_path, headers, rows)
    return base_path, len(spectra), len(headers)


# ---------------------------------------------------------------- 日志


def write_log(path: str, log) -> str:
    """日志按扩展名导出 TXT / JSON / CSV（格式与 v1 一致）。"""
    low = str(path).lower()
    if low.endswith(".json"):
        with open(path, "w", encoding="utf-8") as f:
            f.write(log.to_json())
    elif low.endswith(".csv"):
        with open(path, "w", encoding="utf-8-sig", newline="") as f:
            writer = csv.writer(f)
            writer.writerows(log.to_csv_rows())  # 第一行就是表头
    else:
        with open(path, "w", encoding="utf-8") as f:
            f.write(log.text())
    return path


def write_log_beside(target_path: str, log) -> str | None:
    """在导出文件同目录写一份处理日志（TXT）；失败返回 None，不打断主流程。"""
    try:
        log_path = os.path.splitext(target_path)[0] + "_处理日志.txt"
        with open(log_path, "w", encoding="utf-8") as f:
            f.write(log.text())
        return log_path
    except OSError:
        return None


# ---------------------------------------------------------------- 测量结果 CSV


def export_area_csv(path: str, data: dict) -> str:
    """积分面积结果 CSV/TXT（列与 v1 export_area_csv 一致）。"""
    unit = data.get("unit", "nm")
    header = [
        "序号",
        "名称",
        "净面积",
        "绝对面积",
        "区间下限(%s)" % unit,
        "区间上限(%s)" % unit,
        "实际起始(%s)" % unit,
        "实际结束(%s)" % unit,
        "面积单位",
        "横坐标",
        "积分方式",
        "时间",
    ]
    rows = []
    for i, row in enumerate(data.get("rows", []), 1):
        rows.append(
            [
                str(i),
                str(row.get("name", "")),
                "%.8g" % float(row.get("net", 0.0)),
                "%.8g" % float(row.get("gross", 0.0)),
                "%.8g" % float(data.get("x1", 0.0)),
                "%.8g" % float(data.get("x2", 0.0)),
                "%.8g" % float(row.get("lo", 0.0)),
                "%.8g" % float(row.get("hi", 0.0)),
                "%s·(y轴单位)" % unit,
                str(data.get("x_mode", "nm")),
                str(data.get("source", "")),
                str(data.get("time", "")),
            ]
        )
    return write_table(path, header, rows, encoding="utf-8-sig")


def export_fwhm_csv(path: str, data: dict) -> str:
    """半高全宽结果 CSV/TXT（列与 v1 export_fwhm_csv 一致）。"""
    header = [
        "名称",
        "源文件",
        "区间下限(nm)",
        "区间上限(nm)",
        "峰位(nm)",
        "峰高",
        "基线",
        "半高高度",
        "左半高(nm)",
        "右半高(nm)",
        "FWHM(nm)",
    ]
    rows = []
    for row in data.get("rows", []):
        rows.append(
            [
                str(row.get("name", "")),
                str(row.get("path", "") or ""),
                "%.6g" % float(data.get("x1_nm", 0.0)),
                "%.6g" % float(data.get("x2_nm", 0.0)),
                "%.6g" % float(row.get("peak_nm", 0.0)),
                "%.6g" % float(row.get("peak_y", 0.0)),
                "%.6g" % float(row.get("base", 0.0)),
                "%.6g" % float(row.get("half_h", 0.0)),
                "%.6g" % float(row.get("left_nm", 0.0)),
                "%.6g" % float(row.get("right_nm", 0.0)),
                "%.6g" % float(row.get("fwhm_nm", 0.0)),
            ]
        )
    return write_table(path, header, rows, encoding="utf-8-sig")


# ---------------------------------------------------------------- Word 报告


def export_word(path: str, png_path: str, log_name: str = "") -> str:
    """生成 Word 报告：标题 + 时间 + 图片 + 图注（不列数据表/来源文件，与 v1 一致）。"""
    from docx import Document
    from docx.shared import Inches

    doc = Document()
    doc.add_heading("光谱处理报告", level=0)
    para = doc.add_paragraph()
    para.add_run("生成时间：%s" % datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
    doc.add_picture(png_path, width=Inches(6.2))
    doc.paragraphs[-1].alignment = 1  # 居中
    doc.add_paragraph("图 1：光谱图（竖线已隐藏，右上角标注当前参照光谱文件路径）")
    if log_name:
        doc.add_paragraph("完整处理日志见同目录文件：%s" % log_name)
    doc.save(path)
    return path


def write_text(path: str, text: str) -> str:
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)
    return path
