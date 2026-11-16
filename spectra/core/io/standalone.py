"""唯一的数据读取器实现（标准库 + numpy，零第三方依赖）。

为什么单独放这里：复现脚本要"自包含"，最可靠的做法就是把**这份源码**嵌进去，
而不是再维护一份 287 行的字符串副本（v1 的 _REPRO_LOADER_SRC 就是那样，
主程序改读取逻辑后生成脚本不会同步，属于可复现性缺陷）。
因此本文件必须保持"可被整段嵌入"的形态：
  · 只用标准库 + numpy；
  · import 全部写在文件顶部；
  · 不 import spectra 包内其它模块。
"""

import csv
import itertools
import os
import re
import xml.etree.ElementTree as ET
import zipfile
from dataclasses import dataclass

import numpy as np

XLSX_EXTS = (".xlsx", ".xlsm", ".xltx", ".xltm")


def _zip_strict(*iterables):
    """3.9 兼容版 zip(strict=True)：长度不一致时抛 ValueError。

    本文件会被整段嵌进复现脚本，因此不能 import spectra 包内其它模块，这里自带一份。
    """
    sentinel = object()
    for row in itertools.zip_longest(*iterables, fillvalue=sentinel):
        if any(item is sentinel for item in row):
            raise ValueError("zip_strict(): 输入序列长度不一致")
        yield row


_XLSX_NS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
_XLSX_RNS = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"


@dataclass(frozen=True)
class LoadedSeries:
    """一条读入的光谱。frozen：读入后不应再被就地修改（变换都返回新数组）。"""

    name: str
    wl: np.ndarray
    values: np.ndarray
    path: str = ""  # 源文件绝对路径（UI 日志 targets / 复现计划 / 图上标注用）


@dataclass
class LoadError:
    """一个文件读取失败的原因；load_paths 用它代替抛异常，避免一个坏文件中断批量导入。"""

    path: str
    message: str


def _col_letter(idx):
    """0 基列号转 Excel 列字母（0 -> A）。"""
    s, idx = "", int(idx) + 1
    while idx:
        idx, rem = divmod(idx - 1, 26)
        s = chr(65 + rem) + s
    return s


def _xlsx_col_index(ref):
    """单元格引用（如 C12）的列字母部分转 0 基列号。"""
    idx = 0
    for ch in str(ref):
        if ch.isalpha():
            idx = idx * 26 + (ord(ch.upper()) - 64)
        else:
            break
    return max(idx - 1, 0)


def _xlsx_cell_value(cell, shared, ns):
    """取一个 <c> 节点的值：共享字符串 / 内联字符串 / 公式缓存值 / 数值。"""
    t = cell.get("t")
    if t == "inlineStr":
        node = cell.find(ns + "is")
        if node is None:
            return None
        return "".join(x.text or "" for x in node.iter(ns + "t"))
    v = cell.find(ns + "v")
    if v is None or v.text is None:
        return None
    txt = v.text.strip()
    if t == "s":
        try:
            return shared[int(txt)]
        except (ValueError, IndexError):
            return None
    if t in ("str", "e", "d"):
        return txt
    try:
        return float(txt)
    except ValueError:
        return txt


def read_xlsx_sheets(path):
    """用标准库解析 xlsx / xlsm（zip + XML），返回 [(工作表名, 二维行列表)]。

    只依赖标准库（zipfile + xml），因此打包后的 exe 与复现脚本都不需要 openpyxl。
    """
    ns = _XLSX_NS
    with zipfile.ZipFile(path) as zf:
        names = set(zf.namelist())
        shared = []
        if "xl/sharedStrings.xml" in names:
            root = ET.fromstring(zf.read("xl/sharedStrings.xml"))
            for si in root.findall(ns + "si"):
                shared.append("".join(t.text or "" for t in si.iter(ns + "t")))
        rels = {}
        if "xl/_rels/workbook.xml.rels" in names:
            for r in ET.fromstring(zf.read("xl/_rels/workbook.xml.rels")):
                rels[r.get("Id")] = r.get("Target") or ""
        refs = []
        if "xl/workbook.xml" in names:
            wb = ET.fromstring(zf.read("xl/workbook.xml"))
            for sh in wb.iter(ns + "sheet"):
                tgt = (rels.get(sh.get(_XLSX_RNS + "id")) or "").replace("\\", "/")
                tgt = tgt.lstrip("/")
                if tgt and not tgt.startswith("xl/"):
                    tgt = "xl/" + tgt
                refs.append((sh.get("name") or "Sheet", tgt))
        if not refs:
            refs = [
                (os.path.splitext(os.path.basename(n))[0], n)
                for n in sorted(names)
                if re.match(r"xl/worksheets/sheet\d+\.xml$", n)
            ]
        out = []
        for title, tgt in refs:
            if tgt not in names:
                continue
            root = ET.fromstring(zf.read(tgt))
            rows = []
            for row in root.iter(ns + "row"):
                cells = {}
                for pos, cell in enumerate(row.findall(ns + "c")):
                    ref = cell.get("r") or ""
                    col = _xlsx_col_index(ref) if ref else pos
                    cells[col] = _xlsx_cell_value(cell, shared, ns)
                if not cells:
                    rows.append([])
                    continue
                rows.append([cells.get(i) for i in range(max(cells) + 1)])
            out.append((title, rows))
    return out


def _xlsx_has_formulas(path):
    """表格里是否有公式单元格（用于给出"没有缓存值"的友好提示）。"""
    try:
        with zipfile.ZipFile(path) as zf:
            for n in zf.namelist():
                if re.match(r"xl/worksheets/sheet\d+\.xml$", n):
                    if re.search(rb"<f[^a-zA-Z]", zf.read(n)):
                        return True
    except Exception:
        return False
    return False


def _to_float(v):
    """尽力把单元格值转成 float，非数值返回 None。"""
    if v is None or isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        f = float(v)
        return f if np.isfinite(f) else None
    if isinstance(v, str):
        t = v.strip()
        if not t:
            return None
        try:
            f = float(t)
        except ValueError:
            return None
        return f if np.isfinite(f) else None
    return None


def _axis_like(vals):
    """判断某列是否像"波长轴"：数值够多、单调、基本等间距，且量级不像归一化强度。"""
    nums = [v for v in vals if v is not None]
    if len(nums) < 5:
        return False
    arr = np.asarray(nums, dtype=float)
    if float(arr.max() - arr.min()) <= 0:
        return False
    # 归一化/吸光度量级的单调整列不当轴（避免把单调下降的谱线误判成波长列）
    if float(arr.max()) <= 3.0 and float(arr.min()) >= -0.05:
        return False
    d = np.diff(arr)
    nz = d[d != 0]
    if nz.size == 0:
        return False
    if float(np.mean(np.sign(nz) == np.sign(nz[0]))) < 0.98:
        return False
    step = np.abs(d)
    step = step[step > 0]
    if step.size < 2:
        return False
    return float(np.std(step) / max(float(np.mean(step)), 1e-12)) <= 0.25


def _table_frames(rows):
    """把二维表格拆成 [(x 列号, [y 列号...])]，并给出每列标题与数值列。

    约定（Origin / Excel 常见的导出方式）：
      · 成对排列：第 1 列波长、第 2 列数据、第 3 列波长、第 4 列数据 ……
      · 共用波长：第 1 列波长，后面若干列都是同一波长下的数据
    两种都能识别；纯"一列波长 + 一列数据"的单组文件同样适用。
    """
    rows = [list(r) for r in rows]
    first = last = None
    for i, r in enumerate(rows):
        if any(_to_float(v) is not None for v in r):
            if first is None:
                first = i
            last = i
    if first is None:
        return [], {}, []
    ncol = max(len(r) for r in rows[first : last + 1])
    block = [list(r) + [None] * (ncol - len(r)) for r in rows[first : last + 1]]

    labels = {}
    for c in range(ncol):
        lab = ""
        for r in rows[:first]:
            v = r[c] if c < len(r) else None
            if isinstance(v, str) and v.strip():
                lab = v.strip()
        if not lab:
            v = block[0][c]
            if isinstance(v, str) and v.strip():
                lab = v.strip()
        labels[c] = lab

    cols = [[_to_float(r[c]) for r in block] for c in range(ncol)]
    while cols and all(v is None for v in cols[-1]):
        cols.pop()
    ncol = len(cols)
    labels = dict((c, labels[c]) for c in range(ncol))

    def count(c):
        return sum(1 for v in cols[c] if v is not None)

    def monotonic(c):
        """该列数值是否基本单调（成对排布里第一列应是波长，才会单调）。"""
        nums = [v for v in cols[c] if v is not None]
        if len(nums) < 2:
            return False
        d = np.diff(np.asarray(nums, dtype=float))
        nz = d[d != 0]
        if nz.size == 0:
            return False
        return float(np.mean(np.sign(nz) == np.sign(nz[0]))) >= 0.9

    # A 组：以"像轴的列"为起点，后续同组数据列都挂在它上面（支持共用波长）
    axes = [c for c in range(ncol) if _axis_like(cols[c])]
    groups = []
    for k, a in enumerate(axes):
        nxt = axes[k + 1] if k + 1 < len(axes) else ncol
        ys = [b for b in range(a + 1, nxt) if count(b) >= 2]
        if ys:
            groups.append((a, ys))
    # B 组：严格成对（第 1 列波长 + 第 2 列数据交替），且第 1 列确实单调
    pairs = []
    for a in range(0, ncol - 1, 2):
        if count(a) >= 2 and count(a + 1) >= 2 and monotonic(a):
            pairs.append((a, [a + 1]))
    # 谁覆盖的数据列更多就用谁：成对排布覆盖 1 列/组，共用波长分组可能覆盖多列；
    # 数量相同时以"共用波长分组"为准（第一列是轴的把握更大）
    cover_groups = sum(len(ys) for _a, ys in groups)
    frames = pairs if len(pairs) > cover_groups else groups
    if not frames:
        # 兜底：波长列乱序（不单调）时仍按成对读取
        frames = [
            (a, [a + 1]) for a in range(0, ncol - 1, 2) if count(a) >= 2 and count(a + 1) >= 2
        ]
    return frames, labels, cols


def _safe_name(text, limit=32):
    """把工作表名 / 表头文本整理成可放进光谱名里的短标签。"""
    t = re.sub(r"[\s/\\:*?\"<>|\[\]]+", "_", str(text or "").strip())
    return t.strip("_")[:limit]


def spectrum_filenames(names, prefix="", extension=".txt"):
    """为光谱导出和复现生成目录内互不冲突的文件名。"""
    used = set()
    for name in names:
        safe = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", name).rstrip(" .") or "spectrum"
        stem = prefix + safe
        device = stem.partition(".")[0].rstrip().upper()
        if re.fullmatch(r"CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|(?:COM|LPT)[0-9¹²³]", device):
            stem = "_" + stem
        filename = stem + extension
        index = 2
        while filename.casefold() in used:
            filename = "%s_%d%s" % (stem, index, extension)
            index += 1
        used.add(filename.casefold())
        yield filename


def load_text_spectrum(path):
    """txt / csv：第一列波长、第二列强度。自动跳过表头与非数值行。"""
    wl, val = [], []
    with open(path, encoding="utf-8-sig", errors="replace") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            parts = [p for p in re.split(r"[,\t; ]+", line) if p != ""]
            if len(parts) < 2:
                continue
            try:
                x, y = float(parts[0]), float(parts[1])
            except ValueError:
                continue
            wl.append(x)
            val.append(y)
    wl = np.asarray(wl, dtype=float)
    val = np.asarray(val, dtype=float)
    if wl.size:
        o = np.argsort(wl)
        wl, val = wl[o], val[o]
    return wl, val


# v1 里 txt 读取叫 load_spectrum；保留别名，方便沿用旧调用点
load_spectrum = load_text_spectrum


def _legacy_pairwise_names(line, prefix, delimiter):
    """旧版未给表头加引号；用每对列重复的曲线名识别原来的边界。"""
    sep = re.escape(delimiter)
    pair = re.compile(re.escape(prefix) + r"(.*?)\)" + sep + r"\1(?:" + sep + r"|$)")
    names = []
    start = 0
    while start < len(line):
        match = pair.match(line, start)
        if not match:
            return None
        names.append(match[1])
        start = match.end()
    return names


def _load_pairwise_text(path, src_path, delimiter):
    nm_prefix = "Wavelength (nm) ("
    ev_prefix = "Energy (eV) ("
    with open(path, encoding="utf-8-sig", errors="replace", newline="") as f:
        first_line = f.readline()
        first_cell = first_line.lstrip('"')
        prefix = next((p for p in (nm_prefix, ev_prefix) if first_cell.startswith(p)), None)
        if prefix is None:
            return None
        names = _legacy_pairwise_names(first_line.rstrip("\r\n"), prefix, delimiter)
        if names is None:
            f.seek(0)
            rows = csv.reader(f, delimiter=delimiter)
            header = next(rows, [])
            names = header[1::2]
            if not names or header[::2] != [prefix + name + ")" for name in names]:
                return None
        else:
            rows = csv.reader(f, delimiter=delimiter)

        points = [[] for _ in names]
        for row in rows:
            for pair in range(min(len(row) // 2, len(points))):
                try:
                    x, y = float(row[2 * pair]), float(row[2 * pair + 1])
                except ValueError:
                    continue
                points[pair].append((x, y))

    out = []
    taken = set(names)
    seen = set()
    for name, xy in _zip_strict(names, points):
        if not xy:
            continue
        if name in seen:
            # 复现按名称定位列，给重复标签加序号并保留原本就带序号的标签。
            index = 2
            while "%s_%d" % (name, index) in taken:
                index += 1
            name = "%s_%d" % (name, index)
            taken.add(name)
        seen.add(name)
        wl, values = np.asarray(xy, dtype=float).T
        if prefix == ev_prefix:
            with np.errstate(divide="ignore"):
                wl = 1240.0 / wl  # 与 Spectrum.display_xy 的换算一致
        order = np.argsort(wl)
        out.append(LoadedSeries(name=name, wl=wl[order], values=values[order], path=src_path))
    return out


def load_spectra(path):
    """读取一个数据文件，返回 [LoadedSeries, ...]。

    · txt / csv：默认读前两列；本工具导出的成对表按 X/Y 列读取
    · xlsx / xlsm：一个文件可能含多条光谱——工作表里每出现一组
      "一列波长 + 一列数据"就单独读成一条，多个工作表逐个读取
    · 成对表保留曲线名称（重名加序号），其余沿用 v1 的 base[_sheet][_列标签][_n]
    """
    ext = os.path.splitext(path)[1].lower()
    base = os.path.splitext(os.path.basename(path))[0]
    src_path = os.path.abspath(path)  # 统一存绝对路径，UI 不必再自己拼
    if ext == ".xls":
        raise ValueError("不支持老式 .xls 文件，请另存为 .xlsx 后重试。")
    if ext not in XLSX_EXTS:
        delimiter = "," if ext == ".csv" else "\t"
        pairwise = _load_pairwise_text(path, src_path, delimiter)
        if pairwise is not None:
            return pairwise
        wl, val = load_text_spectrum(path)
        return [LoadedSeries(name=base, wl=wl, values=val, path=src_path)]

    parsed = []
    for title, rows in read_xlsx_sheets(path):
        frames, labels, cols = _table_frames(rows)
        series = []
        for a, ys in frames:
            for b in ys:
                xs, yv = [], []
                for x, y in _zip_strict(cols[a], cols[b]):
                    if x is None or y is None:
                        continue
                    xs.append(x)
                    yv.append(y)
                if len(xs) < 2:
                    continue
                wl = np.asarray(xs, dtype=float)
                val = np.asarray(yv, dtype=float)
                order = np.argsort(wl)
                series.append((wl[order], val[order], labels.get(b) or labels.get(a) or "", b))
        if series:
            parsed.append((title, series))
    if not parsed:
        if _xlsx_has_formulas(path):
            raise ValueError(
                "该表格里的数据是公式，且文件没有保存计算结果（缓存值）。\n"
                "请用 Excel / WPS 打开该文件、另存一次，再重新读取。"
            )
        return []

    multi_sheet = len(parsed) > 1
    out, seen = [], {}
    for sheet_index, (title, series) in enumerate(parsed, 1):
        need_tag = len(series) > 1
        for idx, (wl, val, lab, col) in enumerate(series, 1):
            parts = [base]
            if multi_sheet:
                parts.append(_safe_name(title) or "Sheet%d" % sheet_index)
            if need_tag:
                parts.append(_safe_name(lab) or _col_letter(col) or "列%d" % idx)
            name = "_".join(p for p in parts if p)
            if name in seen:
                seen[name] += 1
                name = "%s_%d" % (name, seen[name])
            else:
                seen[name] = 1
            out.append(LoadedSeries(name=name, wl=wl, values=val, path=src_path))
    return out
