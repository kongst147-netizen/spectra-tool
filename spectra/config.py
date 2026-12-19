"""应用配置读写。

为什么单独成模块：v1 把"上次目录 / 窗口尺寸 / 主题"这类偏好散在 God class 里且从不
持久化，用户每次启动都要重新选目录。这里把"用户偏好"集中成一个 dataclass，
读写都走 %APPDATA%/SpectraTool/config.json，读写失败只降级为默认值，绝不打断启动。
"""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass
from pathlib import Path

APP_DIR_NAME = "SpectraTool"


def app_data_dir() -> Path:
    """返回应用数据目录（Windows: %APPDATA%/SpectraTool，其它平台按 XDG 习惯）。"""
    if os.name == "nt":
        base = os.environ.get("APPDATA")
        if base:
            return Path(base) / APP_DIR_NAME
        return Path.home() / "AppData" / "Roaming" / APP_DIR_NAME
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.join(Path.home(), ".config")
    return Path(base) / APP_DIR_NAME


def config_path() -> Path:
    """默认配置文件路径。"""
    return app_data_dir() / "config.json"


@dataclass
class AppConfig:
    """用户偏好。字段名即 JSON 键名，新增字段必须有默认值，保证旧配置可读。"""

    palette: str = "light"  # light | dark
    window_geometry: str = ""  # tk geometry 字符串，空表示自动居中
    sash_x: int = 0  # 左右分栏位置（左栏宽度 px；0 = 用布局默认宽度）
    last_dir: str = ""  # 上次打开文件的目录，作为文件对话框初始目录
    decimate: bool = True  # 显示层是否抽稀（导出始终用全量）
    show_grid: bool = False  # Nature 风格默认不显示网格
    show_legend: bool = False  # 默认不显示图例（左侧颜色圆点已能对应）
    # 在图上右上角标注数据所在目录（多目录逐行列出）；导出图片时一并带上
    show_data_dir: bool = False
    right_panel: bool = False  # 右侧测量/日志面板是否展开（默认收起，从「视图」菜单打开）
    language: str = "en"  # 界面语言：zh | en（默认英文，用户可一键切回中文）
    # 用户是否在界面里主动切过语言：没切过就一直用代码里的默认值（英文），
    # 这样老版本留下的 "zh" 不会把升级后的用户锁在中文界面里。
    language_user_set: bool = False
    # 第一激子峰自动寻峰方式（本地持久化）：
    # d2_multiscale（方案 1，默认） | d2_red_edge_fit（方案 2） | legacy（经典）
    first_peak_method: str = "d2_multiscale"

    def save_config(self, path: Path | None = None) -> None:
        """原子写入配置；任何 IO 失败都静默降级（配置丢了不影响使用）。"""
        target = Path(path) if path is not None else config_path()
        data = asdict(self)
        tmp = target.with_suffix(target.suffix + ".tmp")
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
            os.replace(tmp, target)
        except OSError:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass

    @classmethod
    def load(cls, path: Path | None = None) -> AppConfig:
        """读取配置；文件缺失/损坏/字段类型不对时回退默认值。"""
        target = Path(path) if path is not None else config_path()
        try:
            raw = json.loads(target.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return cls()
        if not isinstance(raw, dict):
            return cls()
        cfg = cls()
        for f in cls.__dataclass_fields__.values():
            if f.name in raw and isinstance(raw[f.name], type(getattr(cfg, f.name))):
                setattr(cfg, f.name, raw[f.name])
        if cfg.palette not in ("light", "dark"):
            cfg.palette = "light"
        if cfg.language not in ("zh", "en"):
            cfg.language = "en"
        if not cfg.language_user_set:
            cfg.language = "en"
        if cfg.first_peak_method not in ("d2_multiscale", "d2_red_edge_fit", "legacy"):
            cfg.first_peak_method = "d2_multiscale"
        return cfg
