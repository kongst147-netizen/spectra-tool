# -*- coding: utf-8 -*-
"""生成应用图标（assets/app.ico 与 assets/app_256.png）。

为什么用脚本而不是手放一张 PNG：
- 图标需要 16/24/32/48/64/128/256 多个尺寸，Windows 任务栏、资源管理器、
  安装包快捷方式各自取不同尺寸；只给一个 256 再让系统硬缩放，小尺寸会糊。
- 每个尺寸单独按"该尺寸的像素网格"重新绘制（几何、线宽都随尺寸变化），
  再用 4 倍超采样 + LANCZOS 缩小得到抗锯齿边缘，16 px 下依然能看出峰形。
- 圆角方块 + 设计令牌里的主色 #2563eb，与 v2 主题的 accent 保持一致，
  避免图标和界面两种蓝。

用法：
    python build/make_icon.py
产物：
    assets/app.ico       多尺寸图标（PyInstaller icon / 窗口 iconbitmap 用）
    assets/app_256.png   README 展示用
"""

from __future__ import annotations

import math
import os

from PIL import Image, ImageDraw

# 与 spectra/ui/theme.py 的 LIGHT.accent / accent_hover 同源，
# 这样图标、按钮、选中态在视觉上属于同一套色板。
ACCENT = "#2f6fed"  # 主色（与 spectra/ui/theme.py LIGHT.accent 一致）
ACCENT_TOP = "#4480f7"  # 顶部略亮的同色相，给纯色块一点体积感
CURVE = "#ffffff"  # 白色光谱曲线

SIZES = (16, 24, 32, 48, 64, 128, 256)
SUPERSAMPLE = 4  # 超采样倍数：4 倍足够，再高只是浪费内存

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ASSETS_DIR = os.path.join(REPO_ROOT, "assets")


def _hex_to_rgb(value: str) -> tuple[int, int, int]:
    """#rrggbb -> (r, g, b)。"""
    value = value.lstrip("#")
    return tuple(int(value[i : i + 2], 16) for i in (0, 2, 4))


def _gauss(t: float, center: float, sigma: float) -> float:
    """高斯峰。用高斯叠加来造"吸收谱"的形状，比手写贝塞尔控制点好调。"""
    return math.exp(-0.5 * ((t - center) / sigma) ** 2)


def _signal(t: float) -> float:
    """单位横坐标 t∈[0,1] 上的相对强度（0~1，供绘图使用）。

    形状与界面里的 spectrum 图标同源：长波侧一条平缓基线，短波方向先起一个
    小肩峰，随后是又窄又高的主激子峰，高能侧收一个小起伏——模拟真实吸收谱，
    而不是一条对称的正弦；窄主峰缩到 16~24 px 时仍然能看出"尖峰"而不是"胖包"。
    """
    baseline = 0.10 + 0.04 * t
    shoulder = 0.17 * _gauss(t, 0.34, 0.050)
    main_peak = 0.74 * _gauss(t, 0.585, 0.048)
    ripple = 0.04 * _gauss(t, 0.82, 0.035)
    return baseline + shoulder + main_peak + ripple


def _rounded_mask(size: int, radius: float, inset: float) -> Image.Image:
    """圆角方块蒙版（灰度），用于给渐变底色切出圆角。"""
    mask = Image.new("L", (size, size), 0)
    draw = ImageDraw.Draw(mask)
    draw.rounded_rectangle(
        [inset, inset, size - inset - 1, size - inset - 1],
        radius=radius,
        fill=255,
    )
    return mask


def _curve_points(s: int) -> list[tuple[float, float]]:
    """按超采样后的画布尺寸采样曲线的中心线坐标。"""
    x0, x1 = 0.145 * s, 0.855 * s
    y_top, y_bottom = 0.175 * s, 0.665 * s
    steps = max(int(s * 0.7), 96)
    points: list[tuple[float, float]] = []
    for i in range(steps + 1):
        t = i / steps
        # 图像 y 轴向下，所以用 y_bottom - 强度 * 高度
        points.append((x0 + (x1 - x0) * t, y_bottom - _signal(t) * (y_bottom - y_top)))
    return points


def _stroke_mask(s: int, width: float) -> Image.Image:
    """用"圆头笔刷沿中心线盖印"生成曲线遮罩（L 模式）。

    为什么不用 ImageDraw.line(width=...) 或左右偏移多边形带：
    - line(width=...) 在点距小于线宽时，相邻线段四边形之间会留 1 px 横向缝隙，
      缩小后就是白色曲线上的横纹；
    - 偏移多边形在曲率大的凹侧会自交，填充后出现三角形缺口。
    圆刷盖印得到的是标准的圆头描边；盖印间距取线宽的 1/8，轮廓上看不出波浪。
    """
    mask = Image.new("L", (s, s), 0)
    draw = ImageDraw.Draw(mask)
    points = _curve_points(s)
    radius = width / 2.0
    spacing = max(1.0, width / 8.0)

    stamps: list[tuple[float, float]] = [points[0]]
    travelled = 0.0
    for prev, cur in zip(points, points[1:]):
        travelled += math.hypot(cur[0] - prev[0], cur[1] - prev[1])
        if travelled >= spacing:
            stamps.append(cur)
            travelled = 0.0
    if stamps[-1] != points[-1]:
        stamps.append(points[-1])

    for x, y in stamps:
        draw.ellipse([x - radius, y - radius, x + radius, y + radius], fill=255)
    return mask


def render(size: int) -> Image.Image:
    """按目标尺寸绘制一张 RGBA 图标。"""
    s = size * SUPERSAMPLE
    top = _hex_to_rgb(ACCENT_TOP)
    bottom = _hex_to_rgb(ACCENT)

    # 1) 竖向渐变底色：只在上半段做很轻微的提亮，避免大面积纯色显得扁平
    base = Image.new("RGB", (s, s), bottom)
    px = base.load()
    for y in range(s):
        k = y / max(s - 1, 1)
        # 顶部 1.0 -> 底部 0.0，只在 45% 以内过渡，其余保持主色
        t = max(0.0, 1.0 - k / 0.45) * 0.9
        row = tuple(round(top[i] * t + bottom[i] * (1 - t)) for i in range(3))
        for x in range(s):
            px[x, y] = row

    inset = s * 0.012
    radius = s * 0.225
    mask = _rounded_mask(s, radius, inset)
    icon = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    icon.paste(base, (0, 0), mask)

    # 2) 白色光谱曲线：先用遮罩画出圆头描边，再整体铺白
    width = max(s * 0.070, 1.9 * SUPERSAMPLE)
    stroke = _stroke_mask(s, width)
    white = Image.new("RGBA", (s, s), (255, 255, 255, 255))
    icon.paste(white, (0, 0), stroke)

    # 3) 曲线下方一条圆头基线：与界面 logo（icons "spectrum"）同一套语言，
    #    也让图标在小尺寸下多一条稳定横向视觉重量，不像单独一根飘着的曲线。
    bar = Image.new("L", (s, s), 0)
    bar_draw = ImageDraw.Draw(bar)
    bar_y = 0.820 * s
    bar_x0, bar_x1 = 0.200 * s, 0.800 * s
    radius = width / 2.0
    bar_draw.rounded_rectangle(
        [bar_x0, bar_y - radius, bar_x1, bar_y + radius],
        radius=radius,
        fill=255,
    )
    icon.paste(white, (0, 0), bar)

    return icon.resize((size, size), Image.Resampling.LANCZOS)


def main() -> int:
    """生成 ICO（多尺寸内嵌）与 256 px PNG，返回 0 表示成功。"""
    os.makedirs(ASSETS_DIR, exist_ok=True)
    rendered = {size: render(size) for size in SIZES}

    ico_path = os.path.join(ASSETS_DIR, "app.ico")
    base = rendered[256]
    extras = [rendered[size] for size in SIZES if size != 256]
    base.save(
        ico_path,
        format="ICO",
        sizes=[(size, size) for size in SIZES],
        append_images=extras,
    )

    png_path = os.path.join(ASSETS_DIR, "app_256.png")
    rendered[256].save(png_path, format="PNG")

    for path in (ico_path, png_path):
        print(f"已生成 {path}（{os.path.getsize(path) / 1024:.1f} KB）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
