"""曲线配色：渐变预设、十六进制校验与统一取色。

颜色属于“视图元数据”：只影响画布、列表圆点、图例和导出图片，不写回数据、
不进处理日志，也不改变撤销栈。`Spectrum.color` 为 None 时按曲线顺序取主题
series；有自定义颜色时优先使用自定义色，因此主题切换只影响自动配色。
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from matplotlib import colormaps
from matplotlib.colors import to_hex, to_rgb

_HEX_RE = re.compile(r"^#?([0-9a-fA-F]{6})$")


@dataclass(frozen=True)
class GradientPreset:
    """一套命名的连续渐变色带。"""

    key: str
    label_zh: str
    label_en: str
    colormap: str


GRADIENT_PRESETS: tuple[GradientPreset, ...] = (
    GradientPreset("viridis", "翠羽", "Viridis", "viridis"),
    GradientPreset("cividis", "靛黄", "Cividis", "cividis"),
    GradientPreset("plasma", "品红", "Plasma", "plasma"),
    GradientPreset("coolwarm", "冷暖", "Coolwarm", "coolwarm"),
    GradientPreset("ocean", "海洋", "Ocean", "ocean"),
    GradientPreset("magma", "熔岩", "Magma", "magma"),
)

PRESET_BY_KEY: dict[str, GradientPreset] = {item.key: item for item in GRADIENT_PRESETS}
DEFAULT_GRADIENT = GRADIENT_PRESETS[0].key
FALLBACK_COLOR = "#0072B2"


def normalize_hex(value: str | None) -> str | None:
    """把 #RRGGBB / RRGGBB 规范成小写 #rrggbb；非法值返回 None。"""
    if not isinstance(value, str):
        return None
    match = _HEX_RE.match(value.strip())
    if match is None:
        return None
    return "#" + match.group(1).lower()


def preset_for(key: str | None) -> GradientPreset:
    """按 key 取渐变预设；未知 key 回退到默认预设。"""
    return PRESET_BY_KEY.get(str(key or ""), GRADIENT_PRESETS[0])


def sample_gradient(preset: str | GradientPreset, t: float) -> str:
    """在渐变条 t∈[0,1] 处取一个十六进制颜色。"""
    item = preset if isinstance(preset, GradientPreset) else preset_for(preset)
    position = max(0.0, min(1.0, float(t)))
    try:
        cmap = colormaps[item.colormap]
        return to_hex(cmap(position), keep_alpha=False)
    except (KeyError, ValueError, TypeError):
        return FALLBACK_COLOR


def gradient_colors(
    preset: str | GradientPreset, count: int, *, reverse: bool = False
) -> list[str]:
    """沿渐变条等距取 count 个颜色；单条曲线取中间色。"""
    count = max(0, int(count))
    if count == 0:
        return []
    if count == 1:
        return [sample_gradient(preset, 0.5)]
    step = 1.0 / (count - 1)
    colors = [sample_gradient(preset, index * step) for index in range(count)]
    return list(reversed(colors)) if reverse else colors


def resolve_spectrum_colors(spectra: Iterable, series: Sequence[str]) -> dict[str, str]:
    """生成 id -> 颜色。自定义色优先，其余按曲线顺序循环主题 series。"""
    palette = [normalize_hex(color) or FALLBACK_COLOR for color in (series or ())]
    if not palette:
        palette = [FALLBACK_COLOR]
    resolved: dict[str, str] = {}
    for index, spectrum in enumerate(spectra or ()):
        custom = normalize_hex(getattr(spectrum, "color", None))
        resolved[spectrum.id] = custom or palette[index % len(palette)]
    return resolved


def resolved_color(spectrum, series: Sequence[str], index: int = 0) -> str:
    """单条光谱的最终颜色（自定义优先）。"""
    custom = normalize_hex(getattr(spectrum, "color", None))
    if custom:
        return custom
    palette = [normalize_hex(color) or FALLBACK_COLOR for color in (series or ())]
    if not palette:
        return FALLBACK_COLOR
    return palette[index % len(palette)]


def nearest_gradient_t(preset: str | GradientPreset, color: str | None, samples: int = 64) -> float:
    """在预设渐变上找到与目标颜色最接近的位置参数 t。"""
    target = normalize_hex(color)
    if target is None:
        return 0.5
    try:
        tr, tg, tb = to_rgb(target)
    except ValueError:
        return 0.5
    samples = max(2, int(samples))
    best_t = 0.5
    best_distance = float("inf")
    for index in range(samples + 1):
        t = index / samples
        cr, cg, cb = to_rgb(sample_gradient(preset, t))
        distance = (cr - tr) ** 2 + (cg - tg) ** 2 + (cb - tb) ** 2
        if distance < best_distance:
            best_distance = distance
            best_t = t
    return best_t
