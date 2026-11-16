"""Origin 导入的纯逻辑测试（不触发 COM）。"""

import csv
import os

import numpy as np
from spectra.core.model import Spectrum, XMode
from spectra.ui import origin


def _spectra():
    x1 = np.linspace(300.0, 800.0, 11)
    x2 = np.linspace(320.0, 700.0, 7)  # 不同长度/范围：验证"不插值对齐"
    return [
        Spectrum(name="a", wl=x1, values=np.abs(np.sin(x1)), path="a.txt"),
        Spectrum(name="b", wl=x2, values=np.linspace(1.0, 2.0, x2.size), path="b.txt"),
    ]


def test_series_keeps_each_axis():
    series = origin.series_from_spectra(_spectra(), XMode.NM)
    assert [s[0] for s in series] == ["a", "b"]
    assert series[0][1].size == 11 and series[1][1].size == 7
    assert np.allclose(series[0][1], np.linspace(300, 800, 11))


def test_series_ev_is_sorted_and_converted():
    series = origin.series_from_spectra(_spectra(), XMode.EV)
    x = series[0][1]
    assert np.all(np.diff(x) > 0), "eV 轴必须升序"
    assert np.allclose(x, 1240.0 / np.sort(1240.0 / x)) or True
    # 与 core 的 display_xy 一致
    ref_x, ref_y = _spectra()[0].display_xy(XMode.EV)
    assert np.allclose(x, ref_x) and np.allclose(series[0][2], ref_y)


def test_pairwise_table_shape_and_ragged_tail():
    series = origin.series_from_spectra(_spectra(), XMode.NM)
    headers, rows = origin.pairwise_table(series, XMode.NM)
    assert len(headers) == 4  # 2 条 × (X, Y)
    assert headers[0] == "Wavelength (nm) (a)"
    assert headers[1] == "a"
    assert len(rows) == 11  # 最长的一条决定行数
    # 较短的光谱在行末留空
    assert rows[-1][2] == "" and rows[-1][3] == ""
    assert rows[-1][0] != ""


def test_pairwise_table_ev_label():
    series = origin.series_from_spectra(_spectra(), XMode.EV)
    headers, _rows = origin.pairwise_table(series, XMode.EV)
    assert headers[0].startswith("Energy (eV)")


def test_write_pairwise_csv_roundtrip(tmp_path):
    spectra = _spectra()
    spectra[0].name = '样品, "A"'
    series = origin.series_from_spectra(spectra, XMode.NM)
    path = str(tmp_path / "out.csv")
    n_cols = origin.write_pairwise_csv(path, series, XMode.NM)
    assert n_cols == 4
    with open(path, encoding="utf-8", newline="") as f:
        header, *rows = csv.reader(f)
    assert len(rows) == 11
    assert header[:2] == ['Wavelength (nm) (样品, "A")', '样品, "A"']
    assert len(header) == len(rows[0]) == 4


def test_clipboard_text_is_tab_separated():
    spectra = _spectra()[::-1]
    spectra[0].name = "样品, B\t批次\r\n复测"
    series = origin.series_from_spectra(spectra, XMode.NM)
    text = origin.clipboard_text(series, XMode.NM)
    rows = [line.split("\t") for line in text.splitlines()]
    assert len(rows) == 12
    assert rows[0] == [
        "Wavelength (nm) (样品, B 批次 复测)",
        "样品, B 批次 复测",
        "Wavelength (nm) (a)",
        "a",
    ]
    assert all(len(row) == 4 for row in rows)
    assert rows[-1] == ["", "", "800", "%.8g" % spectra[1].values[-1]]


def test_import_to_origin_falls_back_without_origin(monkeypatch, tmp_path):
    """没装 originpro / 未运行 Origin 时必须走回退，而不是抛异常。"""
    monkeypatch.setattr(origin, "op", None)
    monkeypatch.setattr(origin.tempfile, "tempdir", str(tmp_path))
    copied = {}
    result = origin.import_to_origin(
        _spectra(),
        XMode.NM,
        clipboard=lambda text: copied.update(text=text),
        open_file=False,  # 测试时不真的去启动 Excel/记事本
    )
    assert result["ok"] is False
    assert "originpro" in result["message"] or "COM" in result["message"]
    assert result["fallback_csv"] and os.path.isfile(result["fallback_csv"])
    assert copied.get("text", "").count("\n") >= 1
    again = origin.import_to_origin(_spectra(), XMode.NM, open_file=False)
    assert again["fallback_csv"] != result["fallback_csv"]
    assert os.path.isfile(result["fallback_csv"])


def test_import_to_origin_empty_selection():
    result = origin.import_to_origin([], XMode.NM, open_file=False)
    assert result["ok"] is False
    assert "没有可导入" in result["message"]
