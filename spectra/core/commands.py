"""命令模式：一个处理动作只写一遍，同时产出「数据变更 + 撤销快照 +
日志条目 + 复现步骤」。

v1 把同一个操作写了 4 遍（apply_xxx、_log、_apply_step_to_spectrum、
复现脚本模板），任何改动都要同步 4 处，必然漂移。这里命令对象是唯一实现：
UI 调 apply() 改数据、拿 result 写日志、用 repro_steps() 生成复现步骤、
用 snapshot()/undo() 做撤销。
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import ClassVar

import numpy as np

from .._compat import zip_strict
from . import operations as ops
from .analysis import FIRST_PEAK_METHOD_LEGACY, detect_first_exciton_peak
from .model import Spectrum


@dataclass
class CommandResult:
    """一次命令执行的结果。

    changed      被真正修改的 Spectrum.id（参考值为 0 而跳过的不会出现在这里）
    params       写进日志/复现步骤的动作参数
    per_spectrum 逐条光谱的中间数值（参考值/基线/偏移量等），便于核对与调试
    """

    changed: list[str]
    params: dict = field(default_factory=dict)
    per_spectrum: dict = field(default_factory=dict)


class Command(ABC):
    """所有处理命令的抽象基类。"""

    action: ClassVar[str] = ""  # 中文动作名：日志 action + 复现 step.action，必须与 v1 一致

    @abstractmethod
    def apply(self, spectra: list[Spectrum]) -> CommandResult:
        """对给定光谱执行变换（就地修改 spectrum.values）并返回结果。"""

    def snapshot(self, spectra: list[Spectrum]) -> dict[str, np.ndarray]:
        """默认快照：复制所有传入光谱的 values（按 id 索引），供 undo 恢复。"""
        return {sp.id: np.array(sp.values, dtype=float, copy=True) for sp in spectra}

    def undo(
        self, spectra: list[Spectrum], result: CommandResult, snapshot: dict[str, np.ndarray]
    ) -> None:
        """用快照恢复被修改的光谱（只恢复 changed 里的条目）。"""
        by_id = {sp.id: sp for sp in spectra}
        for sid in result.changed:
            sp = by_id.get(sid)
            if sp is not None and sid in snapshot:
                sp.replace_values(np.array(snapshot[sid], dtype=float, copy=True))

    def repro_steps(self, result: CommandResult, spectra: list[Spectrum]) -> list[dict]:
        """默认生成单步复现步骤：action + 命中光谱 + 参数。"""
        by_id = {sp.id: sp for sp in spectra}
        targets = [
            {"name": by_id[sid].name, "path": by_id[sid].path or ""}
            for sid in result.changed
            if sid in by_id
        ]
        return [{"action": self.action, "targets": targets, "params": dict(result.params)}]

    def detail(self, result: CommandResult) -> str:
        """日志里的中文说明（与 v1 措辞一致）；子类覆写。"""
        return ""


@dataclass(frozen=True)
class SmoothSpectrum(Command):
    """批量平滑所选光谱的当前强度。"""

    method: str = "local_polynomial"
    window: int = 9
    degree: int = 3
    action: ClassVar[str] = "光谱平滑"

    def apply(self, spectra: list[Spectrum]) -> CommandResult:
        smoothed = []
        for sp in spectra:
            try:
                smoothed.append(
                    ops.apply_smooth(sp.wl, sp.values, self.method, self.window, self.degree)
                )
            except (ValueError, np.linalg.LinAlgError) as exc:
                raise ValueError(f"{sp.name}: {exc}") from exc
        for sp, values in zip_strict(spectra, smoothed):
            sp.replace_values(values)
        params = {"method": self.method, "window": int(self.window)}
        if self.method == "local_polynomial":
            params["degree"] = int(self.degree)
        return CommandResult(changed=[sp.id for sp in spectra], params=params)

    def detail(self, result: CommandResult) -> str:
        method = {
            "local_polynomial": f"局部多项式（{self.degree} 阶）",
            "moving_average": "移动平均",
            "median": "中值滤波",
        }[self.method]
        return f"{method} · {self.window} 点"


@dataclass(frozen=True)
class Differentiate(Command):
    """对当前原谱计算两阶微分，原谱强度保留。"""

    method: str = "local_polynomial"
    window: int = 9
    action: ClassVar[str] = "光谱微分"

    def apply(self, spectra: list[Spectrum]) -> CommandResult:
        window = 3 if self.method == "finite_difference" else self.window
        derived = []
        for sp in spectra:
            try:
                derived.append(ops.differentiate(sp.wl, sp.values, self.method, window))
            except (ValueError, np.linalg.LinAlgError) as exc:
                raise ValueError(f"{sp.name}: {exc}") from exc
        for sp, values in zip_strict(spectra, derived):
            sp.derivatives = values
        return CommandResult(
            changed=[sp.id for sp in spectra],
            params={
                "method": self.method,
                "window": window,
                "degree": 3 if self.method == "local_polynomial" else 2,
                "orders": [1, 2],
                "x_unit": "nm",
            },
        )

    def detail(self, result: CommandResult) -> str:
        method = "局部三次多项式" if self.method == "local_polynomial" else "有限差分"
        return f"{method} · {result.params['window']} 点 · 对波长求一阶及二阶导数"


@dataclass(frozen=True)
class TransformDerivative(Command):
    """拖动微分图中的曲线时，修改对应阶数的微分数据。"""

    order: int
    tool: str
    value: float
    action: ClassVar[str] = "微分拖动调整"

    def apply(self, spectra: list[Spectrum]) -> CommandResult:
        adjusted = []
        for sp in spectra:
            if sp.derivatives is None:
                raise ValueError(f"{sp.name}: Calculate the derivatives first.")
            adjusted.append(
                ops.transform_derivative(sp.wl, sp.derivatives, self.order, self.tool, self.value)
            )
        for sp, values in zip_strict(spectra, adjusted):
            sp.derivatives = values
        return CommandResult(
            changed=[sp.id for sp in spectra],
            params={"order": self.order, "tool": self.tool, "value": self.value},
        )

    def detail(self, result: CommandResult) -> str:
        move = f"缩放 ×{self.value:.6g}" if self.tool == "scale" else f"平移 {self.value:+.6g}"
        return f"{self.order} 阶微分 · {move}"


@dataclass(frozen=True)
class NormalizeByWavelength(Command):
    """按指定波长处强度归一化（v1 apply_norm）。"""

    wave_nm: float
    action: ClassVar[str] = "按波长归一化"

    def apply(self, spectra: list[Spectrum]) -> CommandResult:
        refs, changed = {}, []
        for sp in spectra:
            ref = ops.value_at(sp.wl, sp.values, self.wave_nm)
            refs[sp.name] = float(ref)
            if abs(ref) < 1e-12:
                continue  # v1：参考值≈0 的光谱跳过，避免除零
            sp.replace_values(ops.apply_normalize(sp.wl, sp.values, self.wave_nm))
            changed.append(sp.id)
        return CommandResult(
            changed=changed,
            params={"wave_nm": float(self.wave_nm)},
            per_spectrum={"refs": refs},
        )

    def detail(self, result: CommandResult) -> str:
        return f"以 {self.wave_nm:.4f} nm 处强度为 1"


@dataclass(frozen=True)
class ScaleByFactor(Command):
    """Y 轴整体乘以一个倍数（v1 apply_scale）。"""

    factor: float
    keep_derivatives: bool = False
    action: ClassVar[str] = "按波长缩放"

    def apply(self, spectra: list[Spectrum]) -> CommandResult:
        changed = []
        for sp in spectra:
            previous = sp.derivatives
            sp.replace_values(ops.apply_scale(sp.wl, sp.values, self.factor))
            if self.keep_derivatives and previous is not None:
                sp.derivatives = ops.apply_scale(sp.wl, previous, self.factor)
            changed.append(sp.id)
        params = {"factor": float(self.factor)}
        if self.keep_derivatives:
            params["keep_derivatives"] = True
        return CommandResult(changed=changed, params=params)

    def detail(self, result: CommandResult) -> str:
        return f"Y 轴整体乘以 {self.factor:.6g}"


@dataclass(frozen=True)
class SubtractBaseline(Command):
    """扣基线：整体减去指定波长处强度（v1 apply_baseline）。"""

    wave_nm: float
    action: ClassVar[str] = "扣基线"

    def apply(self, spectra: list[Spectrum]) -> CommandResult:
        bases, changed = {}, []
        for sp in spectra:
            base = ops.value_at(sp.wl, sp.values, self.wave_nm)
            bases[sp.name] = float(base)
            sp.replace_values(ops.apply_baseline(sp.wl, sp.values, self.wave_nm))
            changed.append(sp.id)
        return CommandResult(
            changed=changed,
            params={"wave_nm": float(self.wave_nm)},
            per_spectrum={"bases": bases},
        )

    def detail(self, result: CommandResult) -> str:
        return f"整体减去 {self.wave_nm:.4f} nm 处的值"


@dataclass(frozen=True)
class SubtractReference(Command):
    """扣参比背景：整体减去插值后的空白/溶剂参比光谱。"""

    reference_name: str
    reference_path: str = ""
    scale: float = 1.0
    ref_wl: tuple[float, ...] = field(default=(), repr=False)
    ref_values: tuple[float, ...] = field(default=(), repr=False)
    action: ClassVar[str] = "扣参比背景"

    def apply(self, spectra: list[Spectrum]) -> CommandResult:
        if not self.ref_wl or len(self.ref_wl) != len(self.ref_values):
            raise ValueError("参比光谱数据为空或波长与强度长度不一致。")
        rx = np.asarray(self.ref_wl, dtype=float)
        ry = np.asarray(self.ref_values, dtype=float)
        scale = float(self.scale)
        changed = []
        for sp in spectra:
            if sp.name == self.reference_name and (sp.path or "") == self.reference_path:
                continue
            sp.replace_values(ops.apply_reference_subtract(sp.wl, sp.values, rx, ry, scale))
            changed.append(sp.id)
        return CommandResult(
            changed=changed,
            params={
                "reference_name": self.reference_name,
                "reference_path": self.reference_path,
                "scale": scale,
            },
        )

    def detail(self, result: CommandResult) -> str:
        return f"减去参比光谱 {self.reference_name}（×{self.scale:.6g}）"


@dataclass(frozen=True)
class OffsetBy(Command):
    """上下平移：整体加上 delta（v1 apply_offset）。"""

    delta: float
    keep_derivatives: bool = False
    action: ClassVar[str] = "上下平移"

    def apply(self, spectra: list[Spectrum]) -> CommandResult:
        changed = []
        for sp in spectra:
            previous = sp.derivatives
            sp.replace_values(ops.apply_offset(sp.wl, sp.values, self.delta))
            if self.keep_derivatives:
                sp.derivatives = previous  # 常数项的各阶导数为零
            changed.append(sp.id)
        params = {"delta": float(self.delta)}
        if self.keep_derivatives:
            params["keep_derivatives"] = True
        return CommandResult(changed=changed, params=params)

    def detail(self, result: CommandResult) -> str:
        return f"整体平移 {self.delta:+.6g}"


@dataclass(frozen=True)
class FixJump800(Command):
    """800nm 突跃矫正（v1 apply_jump_correction）。

    v1 的行为是逐条光谱判断：缺少 799/800nm 数据点的直接跳过并计数，
    不报错，所以这里用 per_spectrum 记录 offsets、用 params 记录 fixed/skipped。
    """

    action: ClassVar[str] = "800nm 突跃矫正"

    def apply(self, spectra: list[Spectrum]) -> CommandResult:
        changed, offsets = [], {}
        fixed = skipped = 0
        for sp in spectra:
            # 光谱需覆盖 799nm 与 800nm，否则无法计算突跃偏移
            if sp.wl.size == 0 or float(sp.wl.min()) > 799.0 or float(sp.wl.max()) < 800.0:
                skipped += 1
                continue
            offset = ops.value_at(sp.wl, sp.values, 799.0) - ops.value_at(sp.wl, sp.values, 800.0)
            if not np.any(sp.wl <= 799.0):
                skipped += 1
                continue
            sp.replace_values(ops.apply_jump_fix(sp.wl, sp.values, 800.0))
            offsets[sp.name] = float(offset)
            changed.append(sp.id)
            fixed += 1
        return CommandResult(
            changed=changed,
            params={"fixed": fixed, "skipped": skipped},
            per_spectrum={"offsets": offsets},
        )

    def detail(self, result: CommandResult) -> str:
        fixed = int(result.params.get("fixed", 0))
        skipped = int(result.params.get("skipped", 0))
        if fixed:
            msg = f"已矫正 800nm 突跃：{fixed} 条光谱（≤799nm 整体下移）。"
        else:
            msg = "未矫正：所选光谱需同时包含 799nm 与 800nm 处的数据点。"
        if skipped and fixed:
            msg += f"（{skipped} 条缺少 799/800nm 数据点，已跳过）"
        return msg


@dataclass(frozen=True)
class FirstPeakNormalize(Command):
    """按第一激子吸收峰归一化（v1 apply_first_peak_norm）。

    识别算法在 analysis.detect_first_exciton_peak；这里只负责"未识别/峰值为非正
    则跳过"的 v1 策略与日志参数。除法使用未取整的 ref_value，与 v1 一致
    （日志里的 refs 是显示值）。
    """

    action: ClassVar[str] = "按第一激子峰归一化"

    # 复现时优先用日志里记录的参考值（refs: name -> ref_value）：
    # 归一化依赖"检测到的峰高"，若原始数据被改动/算法升级，重新检测会得到不同的商；
    # 用记录值才能还原"当时的处理"，同时也能让脚本复现与应用内重放逐点一致。
    refs: dict | None = None
    method: str = FIRST_PEAK_METHOD_LEGACY

    def apply(self, spectra: list[Spectrum]) -> CommandResult:
        recorded = dict(self.refs or {})
        peaks, refs, changed, failed = {}, {}, [], []
        for sp in spectra:
            rec = recorded.get(sp.name)
            if rec is not None:
                ref = float(rec)
                if not (np.isfinite(ref) and ref > 0):
                    failed.append(sp.name)
                    continue
                refs[sp.name] = ref
                sp.replace_values(np.array(sp.values, dtype=float, copy=True) / ref)
                changed.append(sp.id)
                continue
            det = detect_first_exciton_peak(sp.wl, sp.values, method=self.method)
            if det is None:
                failed.append(sp.name)
                continue
            if not np.isfinite(det.ref_value) or det.ref_value <= 0:
                failed.append(sp.name)
                continue
            peaks[sp.name] = float(det.peak_nm)
            refs[sp.name] = float(det.ref_value)
            sp.replace_values(np.array(sp.values, dtype=float, copy=True) / det.ref_value)
            changed.append(sp.id)
        params: dict = {"peaks": peaks, "refs": refs}
        if self.method != FIRST_PEAK_METHOD_LEGACY:
            params["method"] = self.method
        return CommandResult(
            changed=changed,
            params=params,
            per_spectrum={"failed": failed},
        )

    def detail(self, result: CommandResult) -> str:
        peaks = result.params.get("peaks", {})
        return "；".join(f"{k}@{v:.2f} nm" for k, v in peaks.items())
