"""纯 Canvas 矢量图标库：0..24 设计网格 + 线性描边。

设计约定
--------
1. 所有图标坐标写在 0..24 的网格里（SCALE = 24），视觉主体落在 2..22 之间，
   即约占画幅的 20/24，并且一定居中于 (12, 12)；渲染时按 size / 24 线性映射。
2. 统一描边：默认线宽 max(1, size * 1.7 / 24)，capstyle / joinstyle 全为 round；
   曲线一律采样成折线（三次贝塞尔 14 段、圆 4 段贝塞尔 x 6 段/象限），
   不用 create_arc 拼圆，避免小尺寸下的锯齿与接缝。
3. 每个图标是一组 path 字符串，支持 SVG 风格的 M / L / H / V / C / Z 指令，
   外加 "CIRCLE cx cy r"（描边圆）、"DISC cx cy r"（实心小圆点，如峰顶、瞳孔）
   和 "FILL x y ..."（小面积实心多边形，仅用于图钉尖等细节）。
   path 前面加 "~" 表示虚线（基线、框选框用）。
   谱线类图标（spectrum / wave / baseline / normalize / log）由 _sample() 按
   高斯峰 / 指数函数采样成折线，保证曲线连续无折角。
4. 一个图标通常 2~6 个 canvas item（最复杂的 sun 9 个）；不创建 Font、不读图片、不加依赖。
5. draw_icon 对未知名字返回 []，对 size<=0 / width<=0 / 非数值一律安静兜底，
   绝不让界面因为一个图标参数崩掉；tags 原样透传给 canvas item（便于统一重着色/
   统一删除），返回创建的 item id 列表。
"""

from __future__ import annotations

import math
import re
import tkinter as tk

# 设计网格尺寸：图标坐标都写在 0..24 的坐标系里。
SCALE = 24.0
# 默认描边占画幅比例（24 网格下 1.7px，约等于 2px 按钮线宽）。
_STROKE = 1.7
# 四段三次贝塞尔逼近标准圆的控制点系数：4/3 * tan(45° / 2)。
_KAPPA = 0.5522847498307936
# 三次贝塞尔采样段数（12~16 之间，14 段在 28px 下已看不出折线）。
_CURVE_STEPS = 14
# 路径 token：指令字 或 数字（允许负号与小数）。
_TOKEN_RE = re.compile(r"[A-Za-z]+|[-+]?(?:\d+\.?\d*|\.\d+)")


# ---------------------------------------------------------------------------
# 几何 / 路径字符串工具
# ---------------------------------------------------------------------------


def _pt(deg: float, r: float, cx: float, cy: float) -> tuple[float, float]:
    """角度（度，0=右、90=下、负值向上）→ 画布坐标。"""
    a = math.radians(deg)
    return cx + r * math.cos(a), cy + r * math.sin(a)


def _n(v: float) -> str:
    """数字 → 紧凑字符串：保留两位小数并去掉多余的 0。"""
    s = "%.2f" % v
    s = s.rstrip("0").rstrip(".")
    return "0" if s in ("", "-0") else s


def _arc(cx: float, cy: float, r: float, a0: float, a1: float) -> str:
    """a0 → a1 的圆弧：每 ≤90° 用一段三次贝塞尔，返回 "M ... C ..." 路径。"""
    sweep = a1 - a0
    segs = max(1, int(math.ceil(abs(sweep) / 90.0)))
    step = sweep / segs
    k = 4.0 / 3.0 * math.tan(math.radians(abs(step)) / 4.0) * r
    sign = 1.0 if step > 0 else -1.0
    x, y = _pt(a0, r, cx, cy)
    out = ["M %s %s" % (_n(x), _n(y))]
    for i in range(segs):
        t0 = a0 + step * i
        t1 = t0 + step
        x0, y0 = _pt(t0, r, cx, cy)
        x3, y3 = _pt(t1, r, cx, cy)
        c1x = x0 - math.sin(math.radians(t0)) * k * sign
        c1y = y0 + math.cos(math.radians(t0)) * k * sign
        c2x = x3 + math.sin(math.radians(t1)) * k * sign
        c2y = y3 - math.cos(math.radians(t1)) * k * sign
        out.append("C %s %s %s %s %s %s" % (_n(c1x), _n(c1y), _n(c2x), _n(c2y), _n(x3), _n(y3)))
    return " ".join(out)


def _spin(cx: float, cy: float, r: float, a0: float, a1: float, head: float = 3.5) -> str:
    """圆弧 + 末端 V 形箭头（箭头顺着圆弧前进方向），用于刷新 / 历史。"""
    sign = 1.0 if a1 > a0 else -1.0
    tx, ty = _pt(a1, r, cx, cy)
    base = math.degrees(
        math.atan2(math.cos(math.radians(a1)) * sign, -math.sin(math.radians(a1)) * sign)
    )
    wings = []
    for off in (-34.0, 34.0):
        a = math.radians(base + off)
        wings.append((tx - head * math.cos(a), ty - head * math.sin(a)))
    return _arc(cx, cy, r, a0, a1) + " M %s %s L %s %s L %s %s" % (
        _n(wings[0][0]),
        _n(wings[0][1]),
        _n(tx),
        _n(ty),
        _n(wings[1][0]),
        _n(wings[1][1]),
    )


def _ring_points(cx: float, cy: float, r: float, seg: int = 6) -> list[tuple[float, float]]:
    """四段三次贝塞尔逼近标准圆，再每象限采样 seg 段成折线（共 4*seg 点）。"""
    pts: list[tuple[float, float]] = []
    for q in range(4):
        a0 = q * 90.0
        x0, y0 = _pt(a0, r, cx, cy)
        x3, y3 = _pt(a0 + 90.0, r, cx, cy)
        c1x = x0 - math.sin(math.radians(a0)) * r * _KAPPA
        c1y = y0 + math.cos(math.radians(a0)) * r * _KAPPA
        c2x = x3 + math.sin(math.radians(a0 + 90.0)) * r * _KAPPA
        c2y = y3 - math.cos(math.radians(a0 + 90.0)) * r * _KAPPA
        for i in range(1, seg + 1):
            t = i / seg
            u = 1.0 - t
            b0 = u * u * u
            b1 = 3.0 * u * u * t
            b2 = 3.0 * u * t * t
            b3 = t * t * t
            pts.append(
                (b0 * x0 + b1 * c1x + b2 * c2x + b3 * x3, b0 * y0 + b1 * c1y + b2 * c2y + b3 * y3)
            )
    return pts


def _gear(cx: float, cy: float, r_out: float, r_in: float, teeth: int = 8) -> str:
    """八齿齿轮外轮廓（多边形，靠 round join 消除尖角）。"""
    parts: list[str] = []
    pitch = 360.0 / teeth
    for i in range(teeth):
        base = i * pitch
        for deg, r in (
            (base - 13.0, r_in),
            (base - 9.0, r_out),
            (base + 9.0, r_out),
            (base + 13.0, r_in),
        ):
            x, y = _pt(deg, r, cx, cy)
            parts.append("%s %s" % (_n(x), _n(y)))
    return "M " + " L ".join(parts) + " Z"


def _sample(x0: float, x1: float, fn, steps: int = 90) -> str:
    """把 y = fn(x) 采样成折线路径（谱线 / 指数曲线，保证没有折角）。"""
    pts = []
    for i in range(steps + 1):
        x = x0 + (x1 - x0) * i / steps
        pts.append("%s %s" % (_n(x), _n(fn(x))))
    return "M " + " L ".join(pts)


def _gauss(x: float, center: float, width: float) -> float:
    """单位高斯峰，用于拼吸收谱。"""
    u = (x - center) / width
    return math.exp(-u * u)


def _bezier(p0, c1, c2, p3, t: float) -> tuple[float, float]:
    """三次贝塞尔取一点。"""
    u = 1.0 - t
    b0 = u * u * u
    b1 = 3.0 * u * u * t
    b2 = 3.0 * u * t * t
    b3 = t * t * t
    return (
        b0 * p0[0] + b1 * c1[0] + b2 * c2[0] + b3 * p3[0],
        b0 * p0[1] + b1 * c1[1] + b2 * c2[1] + b3 * p3[1],
    )


# ---------------------------------------------------------------------------
# 图标定义：按界面分组，全部坐标落在 0..24 网格内
# ---------------------------------------------------------------------------

_ICONS: dict[str, tuple[str, ...]] = {
    # ---- 品牌 / 应用 ----
    # 吸收谱：两个高斯峰 + 一条基线，是全套里最讲究的一个
    "spectrum": (
        _sample(
            2.2,
            21.8,
            lambda x: 17.4 - 5.6 * _gauss(x, 7.6, 2.0) - 12.6 * _gauss(x, 15.2, 1.9),
            140,
        ),
        "M 2.2 20.8 H 21.8",
    ),
    # 山峰 + 峰顶实心圆点（首峰识别）
    "peak": (
        "M 2.3 19.4 L 8.1 9 L 11.6 14.5 L 15.6 6.8 L 21.7 19.4",
        "DISC 15.6 6.8 1.3",
    ),
    # ---- 数据 / 文件 ----
    "folder": (
        "M 3.9 6.9 H 8.5 L 10.4 9 H 20.1 C 20.9 9 21.4 9.5 21.4 10.3 "
        "V 18.1 C 21.4 18.9 20.9 19.4 20.1 19.4 H 3.9 C 3.1 19.4 2.6 18.9 2.6 18.1 "
        "V 8.2 C 2.6 7.4 3.1 6.9 3.9 6.9 Z",
    ),
    "file": (
        "M 6.2 2.6 H 13.1 L 18.9 8.4 V 20.4 C 18.9 21 18.4 21.5 17.8 21.5 "
        "H 6.2 C 5.6 21.5 5.1 21 5.1 20.4 V 3.7 C 5.1 3.1 5.6 2.6 6.2 2.6 Z",
        "M 13.1 2.6 V 8.4 H 18.9",
    ),
    "file-plus": (
        "M 6.2 2.6 H 13.1 L 18.9 8.4 V 20.4 C 18.9 21 18.4 21.5 17.8 21.5 "
        "H 6.2 C 5.6 21.5 5.1 21 5.1 20.4 V 3.7 C 5.1 3.1 5.6 2.6 6.2 2.6 Z",
        "M 13.1 2.6 V 8.4 H 18.9",
        "M 11.9 13.5 V 19.3 M 9 16.4 H 14.8",
    ),
    # 文件夹 + 向上箭头（打开数据）
    "open": (
        "M 3.7 10.8 H 8.2 L 10 12.6 H 20.2 C 20.9 12.6 21.4 13.1 21.4 13.8 "
        "V 19.6 C 21.4 20.3 20.9 20.8 20.2 20.8 H 3.8 C 3.1 20.8 2.6 20.3 2.6 19.6 "
        "V 11.6 C 2.6 11.1 3.1 10.8 3.7 10.8 Z",
        "M 12 9 V 2.9 M 8.7 6.2 L 12 2.9 L 15.3 6.2",
    ),
    "trash": (
        "M 3.4 6.7 H 20.6",
        "M 9.3 6.7 V 4.5 C 9.3 4.1 9.6 3.8 10 3.8 H 14 C 14.4 3.8 14.7 4.1 14.7 4.5 V 6.7",
        "M 5.5 6.7 L 6.5 19.7 C 6.6 20.5 7.3 21.1 8.1 21.1 H 15.9 "
        "C 16.7 21.1 17.4 20.5 17.5 19.7 L 18.5 6.7",
        "M 10.2 10.4 V 17.5 M 13.8 10.4 V 17.5",
    ),
    "plus": ("M 12 3.8 V 20.2 M 3.8 12 H 20.2",),
    "search": ("CIRCLE 10.4 10.4 7.4", "M 15.8 15.8 L 21.2 21.2"),
    "x": ("M 5.2 5.2 L 18.8 18.8 M 18.8 5.2 L 5.2 18.8",),
    "check": ("M 4.4 12.8 L 9.5 18 L 19.6 6.2",),
    "more": ("DISC 5.6 12 1.5 DISC 12 12 1.5 DISC 18.4 12 1.5",),
    "download": (
        "M 12 3.3 V 14.4",
        "M 7.7 10.4 L 12 14.4 L 16.3 10.4",
        "M 3.8 15.8 V 19 C 3.8 20.2 4.8 21.2 6 21.2 H 18 C 19.2 21.2 20.2 20.2 20.2 19 V 15.8",
    ),
    "save": (
        "M 6 3.3 H 16 L 20.7 8 V 18.2 C 20.7 19.6 19.6 20.7 18.2 20.7 "
        "H 5.8 C 4.4 20.7 3.3 19.6 3.3 18.2 V 5.8 C 3.3 4.4 4.4 3.3 5.8 3.3 Z",
        "M 7.5 3.3 V 8.8 H 14.3 V 3.3",
        "M 7.3 20.7 V 15.1 C 7.3 14.5 7.8 14 8.4 14 H 15.6 C 16.2 14 16.7 14.5 16.7 15.1 V 20.7",
    ),
    "copy": (
        "M 10.6 8.4 H 18.2 C 19.4 8.4 20.4 9.4 20.4 10.6 V 18.2 C 20.4 19.4 19.4 20.4 18.2 20.4 "
        "H 10.6 C 9.4 20.4 8.4 19.4 8.4 18.2 V 10.6 C 8.4 9.4 9.4 8.4 10.6 8.4 Z",
        "M 5.8 15.6 C 4.6 15.6 3.6 14.6 3.6 13.4 V 5.8 C 3.6 4.6 4.6 3.6 5.8 3.6 "
        "H 13.4 C 14.6 3.6 15.6 4.6 15.6 5.8",
    ),
    "export": (
        "M 3.8 10.4 V 19 C 3.8 20.2 4.8 21.2 6 21.2 H 18 C 19.2 21.2 20.2 20.2 20.2 19 V 10.4",
        "M 12 15.6 V 3.2",
        "M 7.8 7.4 L 12 3.2 L 16.2 7.4",
    ),
    # ---- 导航 / 状态 ----
    "chevron-down": ("M 5.8 8.8 L 12 15 L 18.2 8.8",),
    "chevron-right": ("M 8.8 5.8 L 15 12 L 8.8 18.2",),
    "chevron-up": ("M 5.8 15.2 L 12 9 L 18.2 15.2",),
    "chevron-left": ("M 15.2 5.8 L 9 12 L 15.2 18.2",),
    "eye": (
        "M 2.4 12 C 5.2 7.3 8.5 5.2 12 5.2 C 15.5 5.2 18.8 7.3 21.6 12 "
        "C 18.8 16.7 15.5 18.8 12 18.8 C 8.5 18.8 5.2 16.7 2.4 12 Z",
        "DISC 12 12 2.8",
    ),
    "eye-off": (
        "M 2.4 12 C 5.2 7.3 8.5 5.2 12 5.2 C 15.5 5.2 18.8 7.3 21.6 12 "
        "C 18.8 16.7 15.5 18.8 12 18.8 C 8.5 18.8 5.2 16.7 2.4 12 Z",
        "M 3.9 3.9 L 20.1 20.1",
    ),
    "lock": (
        "M 7.8 10.6 V 8.2 C 7.8 5.9 9.7 4 12 4 C 14.3 4 16.2 5.9 16.2 8.2 V 10.6",
        "M 6.2 10.6 H 17.8 C 18.7 10.6 19.4 11.3 19.4 12.2 V 19.1 C 19.4 20 18.7 20.7 17.8 20.7 "
        "H 6.2 C 5.3 20.7 4.6 20 4.6 19.1 V 12.2 C 4.6 11.3 5.3 10.6 6.2 10.6 Z",
        "DISC 12 15.2 1.2",
    ),
    "unlock": (
        "M 7.8 10.6 V 8.2 C 7.8 5.9 9.7 4 12 4 C 14.3 4 16.2 5.9 16.2 8.2",
        "M 6.2 10.6 H 17.8 C 18.7 10.6 19.4 11.3 19.4 12.2 V 19.1 C 19.4 20 18.7 20.7 17.8 20.7 "
        "H 6.2 C 5.3 20.7 4.6 20 4.6 19.1 V 12.2 C 4.6 11.3 5.3 10.6 6.2 10.6 Z",
        "DISC 12 15.2 1.2",
    ),
    "refresh": (
        _spin(12, 12, 8.2, 210, 330),
        _spin(12, 12, 8.2, 30, 150),
    ),
    # 时钟 + 逆时针箭头（历史记录）
    "history": (
        _spin(12, 12, 8.2, 175, -125, head=3.4),
        "M 12 8.6 V 12 H 15.2",
    ),
    "drag": (
        "DISC 8.6 6 1.4 DISC 15.4 6 1.4 DISC 8.6 12 1.4 DISC 15.4 12 1.4 DISC 8.6 18 1.4 DISC 15.4 18 1.4",
    ),
    # ---- 处理工具 ----
    "wave": (
        _sample(2.4, 21.6, lambda x: 12.0 - 6.4 * math.sin(2 * math.pi * (x - 2.4) / 9.6), 100),
    ),
    # 曲线 + 向上箭头（归一化）
    "normalize": (
        _sample(2.4, 14.0, lambda x: 18.8 - 8.8 * _gauss(x, 6.6, 2.7), 90),
        "M 18.8 20.2 V 4.4",
        "M 15.8 7.6 L 18.8 4.4 L 21.8 7.6",
    ),
    # 曲线 + 虚线基线
    "baseline": (
        _sample(2.4, 21.6, lambda x: 17.0 - 11.8 * _gauss(x, 12.0, 2.9), 100),
        "~ M 2.4 20.2 H 21.6",
    ),
    # 平滑阶跃（突跃）
    "jump": ("M 2.6 18.4 H 9.4 C 10.8 18.4 11.2 6.4 12.6 6.4 H 21.4",),
    "move-vertical": (
        "M 12 4 V 20",
        "M 8.4 7.6 L 12 4 L 15.6 7.6",
        "M 8.4 16.4 L 12 20 L 15.6 16.4",
    ),
    "resize": (
        "M 4.4 19.6 L 19.6 4.4",
        "M 4.4 15.8 V 19.6 H 8.2",
        "M 19.6 8.2 V 4.4 H 15.8",
    ),
    # 输入框 + 光标（"输入平移…"这类弹框按钮）
    "input": (
        "M 5.4 4.8 H 18.6 C 19.9 4.8 20.8 5.8 20.8 7.1 V 16.9 C 20.8 18.2 19.9 19.2 18.6 19.2 "
        "H 5.4 C 4.1 19.2 3.2 18.2 3.2 16.9 V 7.1 C 3.2 5.8 4.1 4.8 5.4 4.8 Z",
        "M 8.6 9 V 15",
        "M 11.4 12 H 17",
    ),
    "undo": (
        "M 9.4 14.2 L 4.6 9.4 L 9.4 4.6",
        "M 4.6 9.4 H 14.6 C 17.8 9.4 20.4 12 20.4 15.2 C 20.4 18.4 17.8 21 14.6 21 H 11.2",
    ),
    "redo": (
        "M 14.6 14.2 L 19.4 9.4 L 14.6 4.6",
        "M 19.4 9.4 H 9.4 C 6.2 9.4 3.6 12 3.6 15.2 C 3.6 18.4 6.2 21 9.4 21 H 12.8",
    ),
    # ---- 测量 ----
    "ruler": (
        "M 5 6.6 H 19 C 19.9 6.6 20.6 7.3 20.6 8.2 V 15.8 C 20.6 16.7 19.9 17.4 19 17.4 "
        "H 5 C 4.1 17.4 3.4 16.7 3.4 15.8 V 8.2 C 3.4 7.3 4.1 6.6 5 6.6 Z",
        "M 6.8 6.6 V 10 M 10.2 6.6 V 8.6 M 14.4 6.6 V 8.6 M 17.8 6.6 V 10",
    ),
    # 矩形 + 内部斜线（积分面积）
    "area": (
        "M 5 4.2 H 19 C 19.9 4.2 20.6 4.9 20.6 5.8 V 18.2 C 20.6 19.1 19.9 19.8 19 19.8 "
        "H 5 C 4.1 19.8 3.4 19.1 3.4 18.2 V 5.8 C 3.4 4.9 4.1 4.2 5 4.2 Z",
        "M 3.4 15.4 L 8.6 4.2",
        "M 6.4 19.8 L 13.6 4.2",
        "M 11.0 19.8 L 18.2 4.2",
    ),
    # 水平双箭头 + 两端竖线（半高全宽）
    "width": (
        "M 3.5 5.6 V 18.4",
        "M 20.5 5.6 V 18.4",
        "M 6 12 H 18",
        "M 9.2 8.8 L 6 12 L 9.2 15.2",
        "M 15 8.8 L 18 12 L 15 15.2",
    ),
    # 橡皮（清除标注）
    "clear": (
        "M 4.65 14.26 L 9.74 19.35 L 19.35 9.74 L 14.26 4.65 Z",
        "M 7.72 11.19 L 12.82 16.28",
    ),
    # 定位针：倒三角标记 + 竖线
    # 定位针：水滴形地图针 + 中心孔，任何尺寸下都认得出"位置"
    "pin": (
        "M 12 21.4 C 10.8 19.6 4.2 14.2 4.2 9.6 C 4.2 5.5 7.7 1.8 12 1.8 "
        "C 16.3 1.8 19.8 5.5 19.8 9.6 C 19.8 14.2 13.2 19.6 12 21.4 Z",
        "CIRCLE 12 9.6 2.5",
    ),
    # ---- 视图 ----
    "fit": (
        "M 3.4 9.4 V 3.4 H 9.4",
        "M 14.6 3.4 H 20.6 V 9.4",
        "M 20.6 14.6 V 20.6 H 14.6",
        "M 9.4 20.6 H 3.4 V 14.6",
    ),
    # 虚线框 + 放大镜（框选缩放）
    "crop": (
        "~ M 2.8 2.8 H 14.8 V 14.8 H 2.8 Z",
        "CIRCLE 17.2 17.2 4",
        "M 20 20 L 21.6 21.6",
    ),
    "grid": (
        "M 3.4 3.4 H 20.6 V 20.6 H 3.4 Z",
        "M 9.1 3.4 V 20.6",
        "M 14.9 3.4 V 20.6",
        "M 3.4 9.1 H 20.6",
        "M 3.4 14.9 H 20.6",
    ),
    # 坐标轴 + 上翘曲线（对数纵轴）
    "log": (
        "M 3.6 3.6 V 20.4 H 20.4",
        _sample(4.2, 20.2, lambda x: 20.0 - 15.4 * (1 - math.exp(-(x - 4.2) / 5.6)), 90),
    ),
    # 检查器面板开关：外框 + 右侧竖分隔线（表示右侧栏展开/收起）
    "panel": (
        "M 4.5 3.9 H 19.5 C 20.3 3.9 20.9 4.5 20.9 5.3 V 18.7 "
        "C 20.9 19.5 20.3 20.1 19.5 20.1 H 4.5 C 3.7 20.1 3.1 19.5 3.1 18.7 "
        "V 5.3 C 3.1 4.5 3.7 3.9 4.5 3.9 Z",
        "M 15.1 3.9 V 20.1",
        "M 17.4 7.2 H 18.6 M 17.4 10.2 H 18.6 M 17.4 13.2 H 18.6",
    ),
    "legend": (
        "DISC 4.8 6.4 1.4 DISC 4.8 12 1.4 DISC 4.8 17.6 1.4",
        "M 8.4 6.4 H 20.6",
        "M 8.4 12 H 20.6",
        "M 8.4 17.6 H 20.6",
    ),
    "crosshair": (
        "CIRCLE 12 12 6.2",
        "M 12 2.8 V 7.4 M 12 16.6 V 21.2 M 2.8 12 H 7.4 M 16.6 12 H 21.2",
        "DISC 12 12 1.15",
    ),
    "palette": (
        "M 12 3.4 C 6.9 3.4 3.2 7.2 3.2 11.9 C 3.2 16.6 6.9 20.4 12 20.4 "
        "C 13.1 20.4 13.9 19.7 13.9 18.7 C 13.9 17.6 14.7 16.7 15.8 16.7 "
        "C 18.8 16.7 20.5 14.5 20.5 12 C 20.5 7.2 16.9 3.4 12 3.4 Z",
        "DISC 9 8.2 1.25 DISC 14.6 8.6 1.25 DISC 7.2 13.2 1.25",
    ),
    # ---- 系统 ----
    "sun": (
        "CIRCLE 12 12 4.4",
        "M 12 2.6 V 5.2 M 12 18.8 V 21.4 M 2.6 12 H 5.2 M 18.8 12 H 21.4 "
        "M 4.95 4.95 L 6.8 6.8 M 17.2 17.2 L 19.05 19.05 "
        "M 19.05 4.95 L 17.2 6.8 M 6.8 17.2 L 4.95 19.05",
    ),
    "moon": (
        _arc(12.2, 12.2, 8.6, 18.2, 259.5),
        _arc(15.4, 9.4, 7.4, 229.9, 47.8),
    ),
    "globe": (
        "CIRCLE 12 12 8.4",
        "M 12 3.6 C 8.4 6.2 8.4 17.8 12 20.4 C 15.6 17.8 15.6 6.2 12 3.6 Z",
        "M 3.6 12 H 20.4",
    ),
    "keyboard": (
        "M 4.4 6.6 H 19.6 C 20.7 6.6 21.6 7.5 21.6 8.6 V 15.4 C 21.6 16.5 20.7 17.4 19.6 17.4 "
        "H 4.4 C 3.3 17.4 2.4 16.5 2.4 15.4 V 8.6 C 2.4 7.5 3.3 6.6 4.4 6.6 Z",
        "M 5.8 10.2 H 9 M 10.6 10.2 H 13.8 M 15.4 10.2 H 18.6",
        "M 8.2 14.2 H 15.8",
    ),
    "help": (
        "CIRCLE 12 12 8.4",
        "M 8.9 9.4 C 8.9 7.4 10.4 6.1 12.1 6.1 C 13.8 6.1 15.1 7.3 15.1 9 "
        "C 15.1 11.5 12 11.7 12 14.3",
        "DISC 12 17.5 1.1",
    ),
    "info": (
        "CIRCLE 12 12 8.4",
        "M 12 11.2 V 16.9",
        "DISC 12 8.3 1.1",
    ),
    "warning": (
        "M 10.5 4.7 C 11.1 3.5 12.9 3.5 13.5 4.7 L 21.2 18.7 C 21.8 19.9 21 21.1 19.7 21.1 "
        "H 4.3 C 3 21.1 2.2 19.9 2.8 18.7 Z",
        "M 12 9.4 V 14.6",
        "DISC 12 17.6 1.05",
    ),
    "error": (
        "CIRCLE 12 12 8.4",
        "M 8.7 8.7 L 15.3 15.3 M 15.3 8.7 L 8.7 15.3",
    ),
    "success": (
        "CIRCLE 12 12 8.4",
        "M 7.6 12.3 L 10.8 15.6 L 16.6 8.6",
    ),
    "settings": (
        _gear(12, 12, 8.5, 6.4),
        "CIRCLE 12 12 2.9",
    ),
    "menu": ("M 3.8 6.8 H 20.2 M 3.8 12 H 20.2 M 3.8 17.2 H 20.2",),
    "sliders": (
        "M 3.2 6.4 H 20.8 M 3.2 12 H 20.8 M 3.2 17.6 H 20.8",
        "DISC 15.6 6.4 2.1 DISC 8.4 12 2.1 DISC 13.6 17.6 2.1",
    ),
    "chart": (
        "M 3.6 3.6 V 20.4 H 20.4",
        "M 7.6 20.4 V 13.2",
        "M 12 20.4 V 8.4",
        "M 16.4 20.4 V 15.6",
    ),
}

# 按定义顺序排列的名字（画廊/菜单要稳定顺序，所以另给一个元组）。
ICON_ORDER: tuple[str, ...] = tuple(_ICONS)
# 全部图标名（对外只读集合）。
ICON_NAMES: frozenset[str] = frozenset(_ICONS)


# ---------------------------------------------------------------------------
# 路径解析：把图标定义编译成绘制原语（模块导入时一次性完成）
# ---------------------------------------------------------------------------


def _flush(out: list[tuple], pts: list[tuple[float, float]], closed: bool, dashed: bool) -> None:
    """一段子路径收尾：把折线（闭合时补回起点）写进原语列表。"""
    if len(pts) > 1:
        out.append(("L", tuple(pts + [pts[0]] if closed else pts), dashed))


def _parse(paths: tuple[str, ...]) -> tuple[tuple, ...]:
    """把一组 path 编译成 ("L", 折线点, 虚线) / ("D", x, y, r) 原语。"""
    out: list[tuple] = []
    for raw in paths:
        dashed = raw.startswith("~")
        tokens = _TOKEN_RE.findall(raw[1:] if dashed else raw)
        pts: list[tuple[float, float]] = []
        start = (0.0, 0.0)
        cur = (0.0, 0.0)
        closed = False

        idx = 0
        while idx < len(tokens):
            cmd = tokens[idx]
            if not cmd[0].isalpha():
                raise ValueError("图标路径缺少指令: %r" % raw)
            idx += 1
            args: list[float] = []
            while idx < len(tokens) and not tokens[idx][0].isalpha():
                args.append(float(tokens[idx]))
                idx += 1
            if cmd == "M":
                _flush(out, pts, closed, dashed)
                pts, closed = [], False
                first = True
                for j in range(0, len(args) - 1, 2):
                    cur = (args[j], args[j + 1])
                    if first:
                        start = cur
                        pts = [cur]
                        first = False
                    else:
                        pts.append(cur)
            elif cmd == "L":
                for j in range(0, len(args) - 1, 2):
                    cur = (args[j], args[j + 1])
                    pts.append(cur)
            elif cmd == "H":
                for v in args:
                    cur = (v, cur[1])
                    pts.append(cur)
            elif cmd == "V":
                for v in args:
                    cur = (cur[0], v)
                    pts.append(cur)
            elif cmd == "C":
                if len(args) < 6:
                    raise ValueError("C 指令参数不足: %r" % raw)
                for j in range(0, len(args) - 5, 6):
                    p0 = cur
                    c1 = (args[j], args[j + 1])
                    c2 = (args[j + 2], args[j + 3])
                    p3 = (args[j + 4], args[j + 5])
                    for s in range(1, _CURVE_STEPS + 1):
                        pts.append(_bezier(p0, c1, c2, p3, s / float(_CURVE_STEPS)))
                    cur = p3
            elif cmd == "Z":
                closed = True
                cur = start
            elif cmd == "CIRCLE":
                _flush(out, pts, closed, dashed)
                pts, closed = [], False
                if len(args) < 3:
                    raise ValueError("CIRCLE 参数不足: %r" % raw)
                for j in range(0, len(args) - 2, 3):
                    out.append(
                        ("L", tuple(_ring_points(args[j], args[j + 1], args[j + 2])), dashed)
                    )
            elif cmd == "DISC":
                _flush(out, pts, closed, dashed)
                pts, closed = [], False
                if len(args) < 3:
                    raise ValueError("DISC 参数不足: %r" % raw)
                for j in range(0, len(args) - 2, 3):
                    out.append(("D", args[j], args[j + 1], args[j + 2]))
            elif cmd == "FILL":
                _flush(out, pts, closed, dashed)
                pts, closed = [], False
                if len(args) < 6 or len(args) % 2:
                    raise ValueError("FILL 需要成对坐标: %r" % raw)
                out.append(("F", tuple((args[j], args[j + 1]) for j in range(0, len(args), 2))))
            else:
                raise ValueError("未知的路径指令: %s" % cmd)
        _flush(out, pts, closed, dashed)
    return tuple(out)


_COMPILED: dict[str, tuple[tuple, ...]] = {name: _parse(paths) for name, paths in _ICONS.items()}


# ---------------------------------------------------------------------------
# 对外 API
# ---------------------------------------------------------------------------


def icon_exists(name: str) -> bool:
    """名字是否存在（大小写敏感，非字符串一律 False）。"""
    return isinstance(name, str) and name in _COMPILED


def draw_icon(
    target: tk.Canvas,
    name: str,
    cx: float,
    cy: float,
    size: float,
    color: str,
    *,
    width: float | None = None,
    tags: tuple[str, ...] = (),
) -> list[int]:
    """以 (cx, cy) 为中心画一个 size×size 的图标，返回创建的 canvas item id 列表。

    未知名字返回 [] 且绝不抛异常；size <= 0 按最小 1 处理；width 缺省按
    max(1.0, size * 1.7 / 24) 随尺寸缩放。
    """
    spec = _COMPILED.get(name) if isinstance(name, str) else None
    if spec is None:
        return []
    try:
        size = float(size)
        cx = float(cx)
        cy = float(cy)
    except (TypeError, ValueError):
        return []
    if not math.isfinite(size) or size <= 0.0:
        size = 1.0
    if not math.isfinite(cx):
        cx = 0.0
    if not math.isfinite(cy):
        cy = 0.0
    if width is None:
        stroke = max(1.0, size * _STROKE / SCALE)
    else:
        try:
            stroke = float(width)
        except (TypeError, ValueError):
            stroke = 1.0
        if not math.isfinite(stroke) or stroke <= 0.0:
            stroke = 1.0
    try:
        tags = tuple(tags) if tags else ()
    except TypeError:
        tags = ()

    scale = size / SCALE
    ox = cx - 12.0 * scale
    oy = cy - 12.0 * scale
    dash = (max(2, int(round(size * 0.14))), max(2, int(round(size * 0.10))))
    created: list[int] = []
    for prim in spec:
        if prim[0] == "D":
            _, gx, gy, gr = prim
            r = gr * scale
            x = ox + gx * scale
            y = oy + gy * scale
            created.append(
                target.create_oval(x - r, y - r, x + r, y + r, fill=color, outline="", tags=tags)
            )
        elif prim[0] == "F":
            flat: list[float] = []
            for gx, gy in prim[1]:
                flat.append(ox + gx * scale)
                flat.append(oy + gy * scale)
            created.append(target.create_polygon(*flat, fill=color, outline="", tags=tags))
        else:
            _, grid_pts, dashed = prim
            flat: list[float] = []
            for gx, gy in grid_pts:
                flat.append(ox + gx * scale)
                flat.append(oy + gy * scale)
            opts = {
                "fill": color,
                "width": stroke,
                "capstyle": "round",
                "joinstyle": "round",
                "smooth": False,
                "tags": tags,
            }
            if dashed:
                opts["dash"] = dash
            created.append(target.create_line(*flat, **opts))
    return created
