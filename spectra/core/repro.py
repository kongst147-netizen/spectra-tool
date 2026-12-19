"""复现脚本生成与校验。

关键点（这是重构要解决的核心缺陷之一）：**不再手写第二份读取器字符串**。
v1 的 _REPRO_LOADER_SRC 把 287 行读取逻辑复制进模板，主程序改读取后生成脚本
不会同步，用户拿到的"复现"可能读错数据。这里改成直接读取
spectra/core/io/standalone.py 与 spectra/core/operations.py 的源码嵌入，
生成脚本与主程序共用同一份实现，天然不会漂移。
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import numpy as np

from . import operations as _operations
from .io import standalone as _standalone


@dataclass
class ReproPlan:
    """复现计划：原始文件（name -> 绝对路径）与按顺序重放的处理步骤。"""

    files: dict[str, str]
    steps: list[dict]


def loader_source() -> str:
    """读取唯一读取器 standalone.py 的源码（供嵌入生成脚本）。"""
    return Path(_standalone.__file__).with_suffix(".py").read_text(encoding="utf-8")


def operations_source() -> str:
    """读取 operations.py 的源码；让复现脚本重放时调用与主程序相同的公式。"""
    return Path(_operations.__file__).with_suffix(".py").read_text(encoding="utf-8")


# 生成脚本模板：用 __TOKEN__ 占位再 replace，避免 f-string 里大量 {{ }} 破坏可读性
_SCRIPT_TEMPLATE = r'''# -*- coding: utf-8 -*-
"""光谱处理复现脚本（由「光谱处理工具」的处理日志自动生成）

生成时间：__GENERATED_AT__
来源日志：__SOURCE_NOTE__
原始文件：__N_FILES__ 个    处理步骤：__N_STEPS__ 步

运行方式：  python 本文件.py
输出位置：  脚本同目录下的 reproduced 文件夹（微分结果分别写入 d1 / d2 子目录）
依赖：      numpy（读取 xlsx 用标准库 zipfile/xml，无需额外安装 openpyxl）
注意：      原始数据文件需保持原位、内容不变。
            本脚本嵌入的是主程序 core 层的同一份源码，处理公式不存在第二份副本。
"""
import os
import re
import json
import numpy as np

# ==================== 处理公式（嵌入 spectra/core/operations.py）====================
__OPS_SRC__

# ==================== 数据读取（嵌入 spectra/core/io/standalone.py）====================
__LOADER_SRC__

PLAN = json.loads(__PLAN_JSON__)

OUT_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "reproduced")


def main():
    data = {}
    derivatives = {}
    ref_cache = {}
    for name, path in PLAN["files"].items():
        try:
            series = load_spectra(path)
        except Exception as e:
            print(f"! 无法读取 {path}：{e}")
            continue
        if not series:
            print(f"! {path} 中没有可用的数据列")
            continue
        pick = None
        for item in series:
            if item.name == name:
                pick = item
                break
        if pick is None:
            pick = series[0]
            print(f"  ! 未找到与日志同名的数据列，改用：{pick.name}")
        data[name] = [np.asarray(pick.wl, dtype=float),
                      np.asarray(pick.values, dtype=float)]
        print(f"载入 {name}  <-  {path}  ({data[name][0].size} 点)")

    for i, step in enumerate(PLAN["steps"], 1):
        action = step["action"]
        params = step.get("params") or {}
        if action in ("光谱微分", "光谱平滑", "微分拖动调整"):
            targets = [t["name"] for t in step.get("targets") or [] if t["name"] in PLAN["files"]]
            try:
                if not targets:
                    raise ValueError("缺少处理对象")
                if action == "光谱微分":
                    if params.get("x_unit") != "nm":
                        raise ValueError("缺少微分的波长单位")
                    derivatives.update({
                        name: differentiate(*data[name], params["method"], params["window"])
                        for name in targets
                    })
                elif action == "微分拖动调整":
                    derivatives.update({
                        name: transform_derivative(data[name][0], derivatives[name], params["order"],
                                                   params["tool"], float(params["value"]))
                        for name in targets
                    })
                else:
                    smoothed = {
                        name: apply_smooth(*data[name], params["method"], params["window"],
                                           params.get("degree", 3))
                        for name in targets
                    }
                    for name, values in smoothed.items():
                        data[name][1] = values
                        derivatives.pop(name, None)
            except (KeyError, ValueError, np.linalg.LinAlgError) as exc:
                print(f"  ! [{i:02d}] {action}：{exc}，已跳过")
                continue
            print(f"[{i:02d}] {action}  ->  {', '.join(targets)}")
            continue
        keep_derivatives = (action in ("按波长缩放", "上下平移")
                            and params.get("keep_derivatives") is True)
        applied = []
        for t in step.get("targets") or []:
            name = t["name"]
            if name not in data:
                print(f"  ! 跳过 {name}（不在已载入文件中）")
                continue
            wl, val = data[name]
            if action == "按波长归一化":
                val = apply_normalize(wl, val, float(params["wave_nm"]))
            elif action == "按第一激子峰归一化":
                ref = (params.get("refs") or {}).get(name)
                if not ref:
                    print(f"  ! {name}：日志缺少首峰参考值，跳过")
                    continue
                val = np.asarray(val, dtype=float) / float(ref)
            elif action == "按波长缩放":
                factor = float(params["factor"])
                val = apply_scale(wl, val, factor)
                if keep_derivatives and name in derivatives:
                    derivatives[name] = apply_scale(wl, derivatives[name], factor)
            elif action == "扣基线":
                val = apply_baseline(wl, val, float(params["wave_nm"]))
            elif action == "扣参比背景":
                ref_name = params.get("reference_name", "")
                ref_path = params.get("reference_path", "")
                scale = float(params.get("scale", 1.0))
                ref_key = (ref_name, ref_path)
                if ref_key not in ref_cache:
                    if ref_path and os.path.isfile(ref_path):
                        ref_series = load_spectra(ref_path)
                        ref_pick = None
                        for item in ref_series:
                            if item.name == ref_name:
                                ref_pick = item
                                break
                        if ref_pick is None and ref_series:
                            ref_pick = ref_series[0]
                        if ref_pick is not None:
                            ref_cache[ref_key] = (
                                np.asarray(ref_pick.wl, dtype=float),
                                np.asarray(ref_pick.values, dtype=float),
                            )
                    elif ref_name in data:
                        ref_cache[ref_key] = (
                            np.array(data[ref_name][0], dtype=float, copy=True),
                            np.array(data[ref_name][1], dtype=float, copy=True),
                        )
                if ref_key not in ref_cache:
                    print(f"  ! 无法加载参比光谱 {ref_name}（{ref_path}），跳过 {name}")
                    continue
                ref_wl, ref_val = ref_cache[ref_key]
                val = apply_reference_subtract(wl, val, ref_wl, ref_val, scale)
            elif action == "上下平移":
                val = apply_offset(wl, val, float(params["delta"]))
            elif action == "800nm 突跃矫正":
                val = apply_jump_fix(wl, val, 800.0)
            else:
                print(f"  ! 未知动作，跳过：{action}")
                continue
            data[name] = [wl, val]
            if not keep_derivatives:
                derivatives.pop(name, None)
            applied.append(name)
        if applied:
            print(f"[{i:02d}] {action}  ->  {', '.join(applied)}")

    os.makedirs(OUT_DIR, exist_ok=True)
    filenames = dict(zip(PLAN["files"], spectrum_filenames(PLAN["files"])))
    for name, (wl, val) in data.items():
        for order, values in enumerate((val, *derivatives.get(name, ()))):
            folder = os.path.join(OUT_DIR, f"d{order}") if order else OUT_DIR
            os.makedirs(folder, exist_ok=True)
            out = os.path.join(folder, filenames[name])
            with open(out, "w", encoding="utf-8") as f:
                f.write("Wavelength (nm)\tSignal\n")
                for x, y in zip(wl, values):
                    f.write(f"{x:.8g}\t{y:.8g}\n")
            print("写出", out)
    print("复现完成，输出目录：", OUT_DIR)


if __name__ == "__main__":
    main()
'''


def build_repro_script(plan: ReproPlan, source_note: str = "") -> str:
    """拼装自包含复现脚本内容（仅依赖 numpy + 标准库）。

    PLAN 里 files 用绝对路径；steps 按 v1 日志结构：
    [{"action", "targets":[{"name","path"}], "params":{}}]。
    只嵌入 core 的真实源码，不做任何"公式副本"。
    """
    plan_js = json.dumps(
        {"files": dict(plan.files), "steps": list(plan.steps)},
        ensure_ascii=False,
    )
    note = source_note or "当前会话"
    return (
        _SCRIPT_TEMPLATE.replace("__GENERATED_AT__", datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
        .replace("__SOURCE_NOTE__", note)
        .replace("__N_FILES__", str(len(plan.files)))
        .replace("__N_STEPS__", str(len(plan.steps)))
        .replace("__OPS_SRC__", operations_source())
        .replace("__LOADER_SRC__", loader_source())
        .replace("__PLAN_JSON__", repr(plan_js))
    )


def validate_repro(
    original: dict[str, tuple[np.ndarray, np.ndarray]],
    replayed: dict[str, tuple[np.ndarray, np.ndarray]],
    rtol: float = 1e-6,
    atol: float = 1e-9,
) -> list[dict]:
    """逐条比较原始与复现结果，返回每条的最大偏差与是否通过。

    返回列表元素：{"name", "ok", "n_points", "max_abs_error", "max_rel_error"}；
    缺少/点数不一致时附带 "error" 字段（ok=False）。用 np.allclose 判等，
    容差语义与 numpy 一致（|a-b| <= atol + rtol*|b|）。
    """
    rows = []
    for name, (x0, y0) in original.items():
        item = {"name": name}
        if name not in replayed:
            item.update(ok=False, error="复现结果缺少该光谱")
            rows.append(item)
            continue
        x1, y1 = replayed[name]
        x0 = np.asarray(x0, dtype=float)
        y0 = np.asarray(y0, dtype=float)
        x1 = np.asarray(x1, dtype=float)
        y1 = np.asarray(y1, dtype=float)
        if x0.shape != x1.shape or y0.shape != y1.shape:
            item.update(
                ok=False, n_points=int(y0.size), error=f"点数不一致：原始 {y0.size}，复现 {y1.size}"
            )
            rows.append(item)
            continue
        dy = np.abs(y1 - y0)
        dx = np.abs(x1 - x0)
        max_abs = float(dy.max()) if dy.size else 0.0
        denom = np.maximum(np.abs(y0), 1.0)
        max_rel = float((dy / denom).max()) if dy.size else 0.0
        ok = bool(
            np.allclose(y1, y0, rtol=rtol, atol=atol) and np.allclose(x1, x0, rtol=0.0, atol=1e-9)
        )
        item.update(
            ok=ok,
            n_points=int(y0.size),
            max_abs_error=max_abs,
            max_rel_error=max_rel,
            max_x_error=float(dx.max()) if dx.size else 0.0,
        )
        rows.append(item)
    return rows
