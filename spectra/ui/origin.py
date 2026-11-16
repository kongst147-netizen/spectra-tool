"""Origin 导入（可选能力）。

策略与 v1 一致：
- 装了 originpro 且 Origin 处于外部模式（op.oext）→ 直接写入已运行的 Origin：
  每条光谱写成一对独立 X/Y 列，**各自保留自己的波长轴**（不同测量的范围/步长不同，
  统一插值会截断或外推，属于篡改数据）；再新建 graph 逐条叠加。
- 否则 → 回退：导出 CSV、用默认程序打开、并把 TAB 分隔文本复制到剪贴板，
  用户可以在 Origin 里手动粘贴。

本模块不做数值变换，也不写日志（日志由 controller 负责）。
"""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

import numpy as np

from ..core.model import Spectrum, XMode
from . import exporters, i18n
from .exporters import series_from_spectra, x_label

try:  # originpro 依赖本机 Origin，属于可选依赖
    import originpro as op
except Exception:  # ImportError 之外，COM 初始化失败也当不可用
    op = None


def pairwise_table(
    series: list[tuple[str, np.ndarray, np.ndarray]], x_mode=XMode.NM
) -> tuple[list[str], list[list[str]]]:
    rows = exporters.pairwise_rows(series, x_mode)
    return next(rows), list(rows)


def clipboard_text(series: list[tuple[str, np.ndarray, np.ndarray]], x_mode=XMode.NM) -> str:
    """TAB 分隔文本，便于直接粘进 Origin 工作表。"""
    headers, rows = pairwise_table(series, x_mode)
    # 文本剪贴板用制表符和换行分隔单元格，列名不能再含这些分隔符。
    clean_headers = [
        " ".join(header.replace("\t", " ").replace("\0", " ").splitlines()) for header in headers
    ]
    lines = ["\t".join(clean_headers)]
    lines += ["\t".join(row) for row in rows]
    return "\n".join(lines)


def write_pairwise_csv(
    path: str, series: list[tuple[str, np.ndarray, np.ndarray]], x_mode=XMode.NM
) -> int:
    rows = exporters.pairwise_rows(series, x_mode)
    headers = next(rows)
    exporters.write_table(path, headers, rows, delimiter=",")
    return len(headers)


def _write_to_running_origin(series, x_mode) -> dict:
    """通过 originpro 写入已运行的 Origin；返回 {"ok", "message", "detail"}。"""
    if op is None:
        return {
            "ok": False,
            "message": i18n.tr(
                "当前环境未安装 originpro 包。", "The originpro package is not installed."
            ),
            "detail": "",
        }
    try:
        if not getattr(op, "oext", False):
            return {
                "ok": False,
                "message": i18n.tr(
                    "originpro 未处于外部模式（请先启动 Origin 再导入）。",
                    "originpro is not in external mode (start Origin before importing).",
                ),
                "detail": "",
            }
        try:
            op.set_show(True)  # 把 Origin 窗口带到前台
        except Exception:
            pass
        wks = op.new_sheet("w", "spectra")
        label = x_label(x_mode)
        for i, (name, x, y) in enumerate(series):
            wks.from_list(2 * i, x.tolist(), lname="%s (%s)" % (label, name), axis="X")
            wks.from_list(2 * i + 1, y.tolist(), lname=name)
        try:  # 绘图失败不影响数据已写入
            graph = op.new_graph()
            for i in range(len(series)):
                graph[0].add_plot(wks, colx=2 * i, coly=2 * i + 1)
        except Exception:
            pass
        n_axes = len(
            {
                (round(float(x[0]), 6), round(float(x[-1]), 6), int(x.size))
                for _n, x, _y in series
                if x.size
            }
        )
        return {
            "ok": True,
            "message": i18n.tr(
                "已将 %d 条光谱写入已运行的 Origin（新建 worksheet 并绘图）。\n\n"
                "每条光谱独立成对 X/Y 列（共 %d 列），各自保留自己的波长轴，"
                "未做统一插值（其中 %d 种不同的波长范围/点数）。",
                "Wrote %d spectra into the running Origin (new worksheet + plot).\n\n"
                "Each spectrum has its own X/Y column pair (%d columns in total), each keeps "
                "its own wavelength axis and no common resampling was applied (%d distinct "
                "axis ranges/point counts).",
            )
            % (len(series), 2 * len(series), n_axes),
            "detail": "%d 条光谱，成对 X/Y 列，未插值（%s 模式）" % (len(series), label),
        }
    except Exception as exc:
        return {
            "ok": False,
            "message": i18n.tr("originpro 导入失败：%s", "originpro import failed: %s") % exc,
            "detail": "",
        }


def _fallback(series, x_mode, reason: str, clipboard=None, open_file: bool = True) -> dict:
    """回退路径：CSV + 默认程序打开 + 剪贴板。"""
    csv_path = None
    try:
        with tempfile.NamedTemporaryFile(
            prefix="spectra_export_", suffix=".csv", delete=False
        ) as f:
            csv_path = f.name
        write_pairwise_csv(csv_path, series, x_mode)
    except OSError:
        if csv_path:
            try:
                Path(csv_path).unlink(missing_ok=True)
            except OSError:
                pass
        csv_path = None
    if open_file and csv_path:
        try:
            os.startfile(csv_path)  # 仅 Windows；失败不影响后续
        except Exception:
            pass
    text = clipboard_text(series, x_mode)
    copied = False
    if clipboard is not None:
        try:
            clipboard(text)
            copied = True
        except Exception:
            copied = False
    msg = (
        reason or i18n.tr("未能通过 COM 写入 Origin。", "Could not write to Origin via COM.")
    ) + "\n"
    if csv_path:
        msg += (
            i18n.tr(
                "\n已导出 CSV 并用默认程序打开：\n%s\n",
                "\nExported a CSV and opened it with the default app:\n%s\n",
            )
            % csv_path
        )
    msg += i18n.tr(
        "\n已按「每条光谱一对 X/Y 列」整理 %d 条光谱（各自保留横轴，未插值统一）。",
        "\nPrepared %d spectra as one X/Y column pair each (own axes, no resampling).",
    ) % len(series)
    msg += (
        i18n.tr(
            "\n已复制到剪贴板（TAB 分隔），可在 Origin 中手动粘贴。",
            "\nCopied to the clipboard (TAB separated); paste it into Origin manually.",
        )
        if copied
        else i18n.tr(
            "\n（剪贴板不可用，请直接使用上面的 CSV。）",
            "\n(Clipboard unavailable; use the CSV above.)",
        )
    )
    return {
        "ok": False,
        "message": msg,
        "fallback_csv": csv_path,
        "detail": "回退 CSV：%s；剪贴板：%s；原因：%s"
        % (csv_path or "失败", "已复制" if copied else "不可用", reason),
        "clipboard_copied": copied,
    }


def import_to_origin(
    spectra: list[Spectrum], x_mode=XMode.NM, clipboard=None, open_file: bool = True
) -> dict:
    """导入 Origin 的统一入口；返回 dict（不抛异常，UI 只负责展示）。

    返回键：ok / message / detail / fallback_csv（可能为 None）/ clipboard_copied。
    """
    if not spectra:
        return {
            "ok": False,
            "message": i18n.tr("没有可导入的光谱。", "There are no spectra to import."),
            "detail": "",
        }
    series = series_from_spectra(spectra, x_mode)
    result = _write_to_running_origin(series, x_mode)
    if result.get("ok"):
        result.setdefault("fallback_csv", None)
        result.setdefault("clipboard_copied", False)
        return result
    return _fallback(
        series, x_mode, result.get("message", ""), clipboard=clipboard, open_file=open_file
    )
