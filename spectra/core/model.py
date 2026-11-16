"""core 数据模型：单条光谱（Spectrum）与横坐标模式（XMode）。

只依赖 numpy，绝不 import tkinter / matplotlib：core 层要被测试、CLI、
复现脚本直接复用，不能把 GUI 依赖带进来。
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from enum import Enum

import numpy as np


class XMode(str, Enum):
    """横坐标单位：波长 nm / 能量 eV。用 str 枚举保证与 v1 的字符串比较兼容。"""

    NM = "nm"
    EV = "ev"


@dataclass
class Spectrum:
    """单条光谱：名称、波长（nm，升序）、强度。"""

    name: str
    wl: np.ndarray
    values: np.ndarray
    path: str | None = None  # 源文件完整路径（图片标注 / 日志对象）
    id: str = field(default_factory=lambda: uuid.uuid4().hex)
    visible: bool = True
    color: str | None = None  # 用户指定曲线颜色（#rrggbb）；None = 按顺序自动配色
    derivatives: np.ndarray | None = field(default=None, repr=False, compare=False)

    def __post_init__(self):
        # v1 在构造时就统一成 float 数组；这里保持一致，避免下游各自再转换
        self.wl = np.asarray(self.wl, dtype=float)
        self.values = np.asarray(self.values, dtype=float)

    def value_at(self, wave_nm: float) -> float:
        """插值得到指定波长处的强度值（波长已按升序排列）。"""
        if self.wl.size == 0:
            return 0.0
        if self.wl.size == 1:
            return float(self.values[0])
        return float(np.interp(wave_nm, self.wl, self.values))

    def replace_values(self, values: np.ndarray) -> None:
        """更新原谱强度，同时失效由上一版强度计算的微分。"""
        self.values = values
        self.derivatives = None

    def display_xy(self, mode: XMode, derivative_order: int = 0) -> tuple[np.ndarray, np.ndarray]:
        """返回当前横坐标模式下的显示 x/y（x 始终升序）。

        nm 模式直接返回原数组（不拷贝，绘图/积分都不该为此付拷贝成本）；
        eV 模式 x=1240/wl，波长升序对应能量降序，所以要按 x 重新排序。
        """
        values = self.values
        if derivative_order:
            if self.derivatives is None:
                return self.wl[:0], values[:0]
            values = self.derivatives[derivative_order - 1]
        if mode == XMode.EV or mode == "ev":
            x = 1240.0 / self.wl
            order = np.argsort(x)
            return x[order], values[order]
        return self.wl, values

    def copy(self) -> Spectrum:
        """复制一条光谱（数组 copy()，新 id；用于撤销快照 / 派生数据）。"""
        return Spectrum(
            name=self.name,
            wl=self.wl.copy(),
            values=self.values.copy(),
            path=self.path,
            visible=self.visible,
            color=self.color,
            derivatives=self.derivatives.copy() if self.derivatives is not None else None,
        )
