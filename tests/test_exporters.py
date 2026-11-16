"""导出/写盘模块测试（exporters.py 是 UI 层唯一的写盘出口）。"""

import csv
import os
import zipfile
from pathlib import Path

import numpy as np
import pytest
from spectra.core.io import load_spectra
from spectra.core.log import ProcessingLog
from spectra.core.model import Spectrum, XMode
from spectra.ui import exporters


def _spec(name="a", n=11):
    x = np.linspace(300.0, 800.0, n)
    return Spectrum(name=name, wl=x, values=np.linspace(1.0, 2.0, n), path=name + ".txt")


def test_write_spectrum_text_tab_and_csv(tmp_path):
    sp = _spec()
    tab = str(tmp_path / "a.txt")
    exporters.write_spectrum_text(tab, sp.wl, sp.values)
    lines = open(tab, encoding="utf-8").read().splitlines()
    assert lines[0] == "Wavelength (nm)\tSignal"
    assert "\t" in lines[1] and len(lines) == 12

    csv = str(tmp_path / "a.csv")
    exporters.write_spectrum_text(csv, sp.wl, sp.values)
    assert open(csv, encoding="utf-8").readline().strip() == "Wavelength (nm),Signal"


def test_write_all_separate(tmp_path):
    base = str(tmp_path / "out.txt")
    written = exporters.write_all_separate(base, [_spec("固纬 A"), _spec("bad/name")])
    assert len(written) == 2
    for path in written:
        assert os.path.isfile(path)
    names = [os.path.basename(p) for p in written]
    assert any("固纬 A" in n for n in names)
    assert any("bad_name" in n for n in names)  # 非法字符被替换


def test_write_all_separate_numbers_name_collisions(tmp_path):
    spectra = [_spec("run/a", n=3), _spec("run_a", n=4), _spec("RUN_A", n=5)]
    written = exporters.write_all_separate(str(tmp_path / "out.csv"), spectra)
    assert [Path(path).name.casefold() for path in written] == [
        "out_run_a.csv",
        "out_run_a_2.csv",
        "out_run_a_3.csv",
    ]
    assert [load_spectra(path)[0].wl.size for path in written] == [3, 4, 5]


def test_write_all_separate_checks_existing_paths_before_writing(tmp_path):
    existing = tmp_path / "out_b.csv"
    existing.write_text("keep", encoding="utf-8")
    with pytest.raises(FileExistsError) as exc:
        exporters.write_all_separate(str(tmp_path / "out.csv"), [_spec("a"), _spec("b")])
    assert Path(exc.value.filename) == existing
    assert existing.read_text(encoding="utf-8") == "keep"
    assert not (tmp_path / "out_a.csv").exists()


def test_write_pairwise_ragged(tmp_path):
    path = str(tmp_path / "pair.csv")
    _p, n, cols = exporters.write_pairwise(path, [_spec(n=11), _spec("b", n=7)])
    assert n == 2 and cols == 4
    rows = open(path, encoding="utf-8").read().splitlines()
    assert len(rows) == 12  # 1 表头 + 11 行
    assert rows[-1].split(",")[2] == ""  # 较短光谱行末留空


@pytest.mark.parametrize("extension,delimiter", [("csv", ","), ("txt", "\t")])
@pytest.mark.parametrize("x_mode", [XMode.NM, XMode.EV])
def test_pairwise_roundtrip_keeps_axes_and_quoted_names(tmp_path, extension, delimiter, x_mode):
    spectra = [_spec('样品, "A"\t甲\n次', n=7), _spec("b", n=11)]
    path = tmp_path / ("pair." + extension)
    exporters.write_pairwise(str(path), spectra, x_mode)
    with path.open(encoding="utf-8", newline="") as f:
        header, *rows = csv.reader(f, delimiter=delimiter)
    assert header[1::2] == [sp.name for sp in spectra]
    assert len(rows) == 11 and all(len(row) == 4 for row in rows)
    assert rows[-1][:2] == ["", ""]

    loaded = load_spectra(path)
    assert [sp.name for sp in loaded] == [sp.name for sp in spectra]
    for actual, expected in zip(loaded, spectra):
        np.testing.assert_allclose(actual.wl, expected.wl, rtol=1e-6)
        np.testing.assert_allclose(actual.values, expected.values, rtol=1e-6)


def test_write_log_three_formats(tmp_path):
    log = ProcessingLog()
    log.add("打开文件", detail="x.txt", targets=[{"name": "a", "path": "x.txt"}])
    log.add("按波长归一化", params={"wave_nm": 520.0})

    txt = str(tmp_path / "log.txt")
    exporters.write_log(txt, log)
    text = open(txt, encoding="utf-8").read()
    assert "处理日志" in text and "按波长归一化" in text

    js = str(tmp_path / "log.json")
    exporters.write_log(js, log)
    assert '"entries"' in open(js, encoding="utf-8").read()

    csv = str(tmp_path / "log.csv")
    exporters.write_log(csv, log)
    header = open(csv, encoding="utf-8-sig").readline()
    assert header.strip() != "" and len(header.split(",")) >= 3


def test_export_area_csv(tmp_path):
    path = str(tmp_path / "area.csv")
    exporters.export_area_csv(
        path,
        {
            "unit": "nm",
            "x1": 440.0,
            "x2": 500.0,
            "x_mode": "nm",
            "source": "框选",
            "rows": [{"name": "a, b", "net": 1.5, "gross": 1.6, "lo": 440.0, "hi": 500.0}],
        },
    )
    with open(path, encoding="utf-8-sig", newline="") as f:
        header, row = csv.reader(f)
    assert len(header) == len(row)
    assert header[2] == "净面积" and row[1:3] == ["a, b", "1.5"]


def test_export_fwhm_csv(tmp_path):
    path = str(tmp_path / "fwhm.csv")
    exporters.export_fwhm_csv(
        path,
        {
            "x1_nm": 455.0,
            "x2_nm": 490.0,
            "rows": [
                {
                    "name": 'sample "a", b',
                    "path": "a, b.txt",
                    "peak_nm": 470.0,
                    "peak_y": 1.09,
                    "base": 0.19,
                    "half_h": 0.44,
                    "left_nm": 460.2,
                    "right_nm": 480.2,
                    "fwhm_nm": 19.97,
                }
            ],
        },
    )
    with open(path, encoding="utf-8-sig", newline="") as f:
        header, row = csv.reader(f)
    assert len(header) == len(row)
    assert row[:2] == ['sample "a", b', "a, b.txt"]
    assert header[-1] == "FWHM(nm)" and row[-1] == "19.97"


def test_export_word_with_image(tmp_path):
    from matplotlib.figure import Figure

    png = str(tmp_path / "fig.png")
    fig = Figure(figsize=(2, 2))
    fig.add_subplot(111).plot([0, 1], [0, 1])
    fig.savefig(png, dpi=100)

    docx = str(tmp_path / "r.docx")
    exporters.export_word(docx, png, log_name="r_处理日志.txt")
    assert os.path.getsize(docx) > 5000
    with zipfile.ZipFile(docx) as zf:
        assert any(n.startswith("word/media/") for n in zf.namelist())


def test_write_text(tmp_path):
    p = str(tmp_path / "x.py")
    assert exporters.write_text(p, "print(1)\n") == p
    assert open(p, encoding="utf-8").read() == "print(1)\n"
