"""画布共享层：绘图常量、交互工具枚举与纯函数。

拆出来的原因：
- canvas_render / canvas_interaction 都需要同一批字号、线宽常量，集中在这里避免互相 import；
- decimate / _fmt_width / _get_field 不依赖窗口状态，作为纯函数单独放置，便于直接测试。

注意：matplotlib 后端选择仍留在 canvas.py（必须在导入 matplotlib.backends 之前执行），
本模块可以被测试直接 import，不会创建任何 Tk 窗口。
"""

from __future__ import annotations

from enum import Enum
from typing import TYPE_CHECKING

import matplotlib
import numpy as np

if TYPE_CHECKING:
    from .theme import ThemeContext


# 与 v1 一致的导出比例：扁平构图，Figure 尺寸（英寸）
EXPORT_FIGSIZE = (5.6, 4.0)
EXPORT_PAD_INCHES = 0.05

# 显示层总点数预算：光谱条数多时按总预算压低单条抽稀目标
# （单条约 2×像素宽，极值保留；预算降到 45000 兼顾峰值保真与交互帧率）
DISPLAY_POINT_BUDGET = 45000

# ---- 坐标轴：经典科研风格，只留左/下 spine，刻度朝外、短线 ----
SPINE_WIDTH = 1.0
TICK_LEN = 4.5
TICK_WIDTH = 1.0
AXIS_LABEL_SIZE = 12.5
TICK_LABEL_SIZE = 10.5
LEGEND_SIZE = 9.5
FWHM_LABEL_SIZE = 8.5
VLINE_LABEL_SIZE = 9.0
DATA_DIR_SIZE = 7.0  # 右上角"数据目录"标注（比刻度略小，不抢视线）

# ---- 曲线：基础线 + 选中高亮叠加线 ----
CURVE_WIDTH = 1.6
CURVE_SELECTED_WIDTH = 2.4
CURVE_DIM_ALPHA = 0.35  # 有选中集合时，未选中曲线的透明度

# ---- 网格（默认关，由视图开关控制） ----
GRID_MAJOR_LW = 0.8
GRID_MINOR_LW = 0.6
GRID_MAJOR_ALPHA = 0.55
GRID_MINOR_ALPHA = 0.5

# ---- 定位竖线 / 积分高亮 / 空状态 ----
VLINE_DASH = (0, (4, 3))
VLINE_WIDTH = 1.2
AREA_ALPHA = 0.10
# FWHM 半高竖虚线只在 half_y 附近画一小段：取可见 y 轴高度的 4% 作为上下半径
FWHM_HALF_SPAN_RATIO = 0.04
EMPTY_GHOST_ALPHA = 0.12
EMPTY_BASELINE_ALPHA = 0.40

_MPL_READY = False


def _configure_matplotlib(theme: ThemeContext) -> None:
    """中文字体与负号设置只需做一次（多次调用也安全）。"""
    global _MPL_READY
    families = [theme.font_family, "Microsoft YaHei", "Arial", "DejaVu Sans"]
    matplotlib.rcParams.update(
        {
            "font.family": "sans-serif",
            "font.sans-serif": families,
            "axes.unicode_minus": False,
            "figure.autolayout": False,
            # 交互路径简化与分块渲染：保持峰值轮廓同时显著降低 Agg 栅格化开销
            "path.simplify": True,
            "path.simplify_threshold": 0.8,
            "agg.path.chunksize": 10000,
            # 图例/注释默认带一点圆角，避免直角方框显得生硬
            "legend.fancybox": True,
        }
    )
    _MPL_READY = True


class Tool(str, Enum):
    """交互状态机的全部状态；同一时刻只有一个。"""

    IDLE = "idle"
    SELECT = "select"
    DRAG_SHIFT = "drag_shift"
    DRAG_SCALE = "drag_scale"
    MEASURE_AREA = "measure_area"
    MEASURE_FWHM = "measure_fwhm"
    ZOOM_RANGE = "zoom_range"  # 框选缩放：拖矩形 → 只看这块，除非点"适配"
    PICK_WAVELENGTH = "pick_wavelength"  # 点一次图面取波长（扣基线用）


CURSORS = {
    Tool.IDLE: "",
    Tool.SELECT: "",
    Tool.DRAG_SHIFT: "sb_v_double_arrow",
    Tool.DRAG_SCALE: "sb_v_double_arrow",
    Tool.MEASURE_AREA: "crosshair",
    Tool.MEASURE_FWHM: "crosshair",
    Tool.ZOOM_RANGE: "crosshair",
    Tool.PICK_WAVELENGTH: "crosshair",
}


def _fmt_width(v: float) -> str:
    """FWHM / 峰位显示格式：按量级取舍，避免 0.0811 eV 被舍入成 0.08。"""
    v = abs(float(v))
    if v >= 100.0:
        return "%.1f" % v
    if v >= 10.0:
        return "%.2f" % v
    if v >= 1.0:
        return "%.3f" % v
    return "%.4f" % v


def _get_field(row, key: str, default=None):
    """兼容 dict 与 dataclass 两种标记行（core 返回 dataclass，UI 可能补字段）。"""
    if isinstance(row, dict):
        return row.get(key, default)
    return getattr(row, key, default)


def decimate(x: np.ndarray, y: np.ndarray, target: int, with_index: bool = False):
    """min-max 分桶抽稀，返回 (dx, dy)；with_index=True 时额外返回原始索引。

    每个桶保留最小/最大两点，并按原始顺序合并 —— 峰顶/谷底不会被平均掉，
    这是"抽稀但不丢峰形"的关键；O(n) 完成，不做排序。
    """
    n = int(x.size)
    if n <= max(8, target) or n < 4:
        idx = np.arange(n)
        return (x, y, idx) if with_index else (x, y)
    target = max(8, int(target))
    edges = np.linspace(0, n, target + 1).astype(np.int64)
    starts = edges[:-1]
    lens = np.diff(edges)
    lens = np.maximum(lens, 1)
    # lens 被抬起后 starts 可能与实际桶边界错位，重建连续桶
    starts = np.cumsum(np.concatenate(([0], lens[:-1])))
    lens = np.minimum(lens, n - starts)
    bucket = np.repeat(np.arange(target), lens)
    count = bucket.size
    if count <= 0:
        idx = np.arange(n)
        return (x, y, idx) if with_index else (x, y)
    y = y[:count]
    ymin = np.minimum.reduceat(y, starts)
    ymax = np.maximum.reduceat(y, starts)
    tmin = np.repeat(ymin, lens)
    tmax = np.repeat(ymax, lens)
    big = count
    pos = np.arange(count, dtype=np.int64)
    imin = np.minimum.reduceat(np.where(y == tmin, pos, big), starts)
    imin = np.where(imin >= count, starts, imin)
    imax = np.minimum.reduceat(np.where(y == tmax, pos, big), starts)
    imax = np.where(imax >= count, starts, imax)
    idx = np.union1d(imin, imax)
    idx = idx[(idx >= 0) & (idx < n)]
    return (x[idx], y[idx], idx) if with_index else (x[idx], y[idx])
