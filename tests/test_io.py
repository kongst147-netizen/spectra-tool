"""文本及 Excel 数据读入、批量容错与合成光谱。"""

import zipfile
from pathlib import Path

import numpy as np
import openpyxl
import pytest
from spectra._compat import zip_strict
from spectra.core.io import LoadError, load_paths, load_spectra


def _write_text(path, text):
    Path(path).write_text(text, encoding="utf-8")
    return str(path)


# ---------------------------------------------------------------- txt / csv
def test_txt_reads_header_commas_tabs_and_sorts(tmp_path):
    p = tmp_path / "scan 01.TXT"
    _write_text(p, "Wavelength,Signal\n500,5\n400\t4\nbad line\n450;4.5\n\n")
    series = load_spectra(str(p))
    assert len(series) == 1
    s = series[0]
    assert s.name == "scan 01"  # txt 名称 = 文件名去扩展名（v1 规则）
    assert s.wl.tolist() == [400.0, 450.0, 500.0]  # 读入后按波长升序
    assert s.values.tolist() == [4.0, 4.5, 5.0]
    assert s.path == str(p.resolve())  # 源文件绝对路径（UI 日志/复现计划要用）


def test_csv_reads_comma(tmp_path):
    p = tmp_path / "sample.csv"
    _write_text(p, "300,1.5\n301,2.5\n302,3.5\n")
    s = load_spectra(str(p))[0]
    assert s.name == "sample"
    assert s.wl.tolist() == [300.0, 301.0, 302.0]
    assert s.values.tolist() == [1.5, 2.5, 3.5]


# ---------------------------------------------------------------- 错误与批量
def test_read_legacy_unquoted_pairwise_csv(tmp_path):
    path = tmp_path / "pair.csv"
    path.write_text(
        "Wavelength (nm) (sample, A),sample, A,Wavelength (nm) (B),B\n"
        "400,1,450,10\n"
        ",,550,20\n",
        encoding="utf-8",
    )
    first, second = load_spectra(path)
    assert [first.name, second.name] == ["sample, A", "B"]
    assert first.wl.tolist() == [400] and first.values.tolist() == [1]
    assert second.wl.tolist() == [450, 550] and second.values.tolist() == [10, 20]


def test_read_pairwise_distinguishes_duplicate_labels(tmp_path):
    path = tmp_path / "pair.csv"
    path.write_text(
        "Wavelength (nm) (a),a,Wavelength (nm) (a),a,Wavelength (nm) (a_2),a_2\n"
        "400,1,450,2,500,3\n",
        encoding="utf-8",
    )
    spectra = load_spectra(path)
    assert [sp.name for sp in spectra] == ["a", "a_3", "a_2"]
    assert [sp.values.tolist() for sp in spectra] == [[1], [2], [3]]


def test_old_xls_rejected(tmp_path):
    p = tmp_path / "old.xls"
    p.write_bytes(b"")
    with pytest.raises(ValueError) as ei:
        load_spectra(str(p))
    assert "不支持老式 .xls" in str(ei.value)


def test_load_paths_collects_errors_and_reports_progress(tmp_path):
    good = tmp_path / "good.txt"
    _write_text(good, "1,10\n2,20\n")
    missing = tmp_path / "missing.txt"
    progress = []
    series, errors = load_paths(
        [str(good), str(missing)],
        on_progress=lambda done, total: progress.append((done, total)),
    )
    assert [s.name for s in series] == ["good"]
    assert len(errors) == 1
    assert isinstance(errors[0], LoadError)
    assert errors[0].path == str(missing)
    assert progress == [(1, 2), (2, 2)]


def test_load_paths_empty():
    assert load_paths([]) == ([], [])


def test_load_paths_catches_corrupt_xlsx(tmp_path):
    bad = tmp_path / "bad.xlsx"
    bad.write_bytes(b"not a zip file")
    series, errors = load_paths([str(bad)])
    assert series == []
    assert len(errors) == 1 and errors[0].path == str(bad)


# ---------------------------------------------------------------- xlsx
def _expected(xs, center, amp):
    """造一条"像强度"的列：非单调、量级 < 3，避免被 v1 的波长轴启发式误判。

    v1 的 _axis_like 会把"max>3 且基本单调"的列当成波长轴（防把吸光度列当轴），
    所以测试数据必须落在归一化强度量级内，否则读出来的组数会不同。
    """
    x = np.asarray(xs, dtype=float)
    return amp * np.exp(-0.5 * ((x - center) / 8.0) ** 2)


def test_xlsx_multi_sheet_multi_group(tmp_path):
    xs = [float(v) for v in range(400, 420)]
    a1, b1 = _expected(xs, 408.0, 1.0), _expected(xs, 412.0, 0.8)
    c1, d1 = _expected(xs, 405.0, 1.2), _expected(xs, 415.0, 0.6)

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "pairwise"
    ws.append(["Wavelength", "A1", "Wavelength", "B1"])
    for i, x in enumerate(xs):
        ws.append([x, float(a1[i]), x, float(b1[i])])
    ws2 = wb.create_sheet("shared_x")
    ws2.append(["Wavelength", "C1", "D1"])
    for i, x in enumerate(xs):
        ws2.append([x, float(c1[i]), float(d1[i])])
    path = tmp_path / "demo.xlsx"
    wb.save(path)

    series = load_spectra(str(path))
    # 名称规则与 v1 一致：base[_sheet][_列标签][_n]
    assert [s.name for s in series] == [
        "demo_pairwise_A1",
        "demo_pairwise_B1",
        "demo_shared_x_C1",
        "demo_shared_x_D1",
    ]
    for s, exp in zip_strict(series, [a1, b1, c1, d1]):
        assert s.wl.tolist() == xs
        assert np.allclose(s.values, exp, rtol=0, atol=1e-12)
        # 一个文件里拆出的多条光谱都指向同一源文件
        assert s.path == str(path.resolve())


def _col_letter(i):
    s = ""
    i += 1
    while i:
        i, rem = divmod(i - 1, 26)
        s = chr(65 + rem) + s
    return s


def _esc(text):
    return str(text).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _write_inline_xlsx(path, rows, sheet_name="Data"):
    """手写最小 xlsx：单元格用 inlineStr（没有 sharedStrings.xml）。

    真实世界里 Excel/Origin 导出两种写法都有，读取器两条路径都要覆盖。
    """
    ns = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
    rel_ns = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
    pkg_ns = "http://schemas.openxmlformats.org/package/2006/relationships"
    cell_rows = []
    for ri, row in enumerate(rows, 1):
        cells = []
        for ci, value in enumerate(row):
            ref = _col_letter(ci) + str(ri)
            if isinstance(value, str):
                cells.append(
                    '<c r="' + ref + '" t="inlineStr"><is><t>' + _esc(value) + "</t></is></c>"
                )
            else:
                cells.append('<c r="' + ref + '"><v>' + repr(value) + "</v></c>")
        cell_rows.append('<row r="' + str(ri) + '">' + "".join(cells) + "</row>")
    sheet = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<worksheet xmlns="'
        + ns
        + '"><sheetData>'
        + "".join(cell_rows)
        + "</sheetData></worksheet>"
    )
    workbook = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<workbook xmlns="' + ns + '" xmlns:r="' + rel_ns + '"><sheets>'
        '<sheet name="' + _esc(sheet_name) + '" sheetId="1" r:id="rId1"/>'
        "</sheets></workbook>"
    )
    workbook_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="' + pkg_ns + '">'
        '<Relationship Id="rId1" Type="' + rel_ns + '/worksheet" '
        'Target="worksheets/sheet1.xml"/></Relationships>'
    )
    root_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="' + pkg_ns + '">'
        '<Relationship Id="rId1" Type="' + rel_ns + '/officeDocument" '
        'Target="xl/workbook.xml"/></Relationships>'
    )
    content_types = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" '
        'ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/xl/workbook.xml" ContentType='
        '"application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
        '<Override PartName="/xl/worksheets/sheet1.xml" ContentType='
        '"application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
        "</Types>"
    )
    with zipfile.ZipFile(str(path), "w") as zf:
        zf.writestr("[Content_Types].xml", content_types)
        zf.writestr("_rels/.rels", root_rels)
        zf.writestr("xl/workbook.xml", workbook)
        zf.writestr("xl/_rels/workbook.xml.rels", workbook_rels)
        zf.writestr("xl/worksheets/sheet1.xml", sheet)


def test_xlsx_inline_strings_without_shared_strings(tmp_path):
    xs = [400.0 + i for i in range(10)]
    ys = [0.01 * v for v in xs]
    rows = [["Wavelength", "Signal"]] + [[float(x), float(y)] for x, y in zip_strict(xs, ys)]
    path = tmp_path / "inline.xlsx"
    _write_inline_xlsx(path, rows)
    with zipfile.ZipFile(str(path)) as zf:
        assert "xl/sharedStrings.xml" not in zf.namelist()

    s = load_spectra(str(path))[0]
    assert s.name == "inline"
    assert s.wl.tolist() == xs
    assert np.allclose(s.values, ys, rtol=0, atol=1e-12)


def test_demo_reads_two_wavelength_grids(samples_dir):
    first = load_spectra(samples_dir / "sample_a.txt")[0]
    second = load_spectra(samples_dir / "sample_b.csv")[0]

    assert first.wl.tolist() == list(range(400, 851))
    assert second.wl.tolist() == list(range(420, 841, 2))
    assert first.wl[np.argmax(first.values)] == 480
    assert second.wl[np.argmax(second.values)] == 498
    assert first.values.max() == pytest.approx(0.96)
    assert second.values.max() == pytest.approx(0.61)
