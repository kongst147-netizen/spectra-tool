"""Bridge 会话描述、锁文件管理与 JSON 安全转换。"""

from __future__ import annotations

import json
import math
import os
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from ..config import app_data_dir

BRIDGE_FILE_ENV = "SPECTRA_BRIDGE_FILE"
BRIDGE_SESSION_NAME = "bridge.json"


@dataclass
class BridgeSessionInfo:
    """运行中 GUI Bridge 的连接凭据。"""

    pid: int
    host: str
    port: int
    token: str
    started_at: str
    version: str


def bridge_session_path(override: str | os.PathLike[str] | None = None) -> Path:
    """返回 Bridge 会话文件路径（优先参数，其次 SPECTRA_BRIDGE_FILE，默认 %APPDATA%）。"""
    if override:
        return Path(override)
    env_path = os.environ.get(BRIDGE_FILE_ENV)
    if env_path:
        return Path(env_path)
    return app_data_dir() / BRIDGE_SESSION_NAME


def is_pid_alive(pid: int) -> bool:
    """跨平台判断指定 PID 是否仍然存活。"""
    if not isinstance(pid, int) or pid <= 0:
        return False
    if os.name == "nt":
        try:
            import ctypes

            process_query_limited_info = 0x1000
            still_active = 259
            kernel32 = ctypes.windll.kernel32
            handle = kernel32.OpenProcess(process_query_limited_info, False, pid)
            if not handle:
                return False
            try:
                exit_code = ctypes.c_ulong(0)
                ok = kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code))
                return bool(ok and exit_code.value == still_active)
            finally:
                kernel32.CloseHandle(handle)
        except Exception:
            return False
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False


def write_session_file(info: BridgeSessionInfo, path: str | os.PathLike[str] | None = None) -> Path:
    """原子写入 bridge.json。"""
    target = bridge_session_path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(target.suffix + ".tmp")
    payload = json.dumps(asdict(info), ensure_ascii=False, indent=2)
    tmp.write_text(payload, encoding="utf-8")
    os.replace(tmp, target)
    return target


def read_session_file(
    path: str | os.PathLike[str] | None = None,
) -> BridgeSessionInfo | None:
    """读取 bridge.json；缺失或损坏时返回 None。"""
    target = bridge_session_path(path)
    try:
        raw = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(raw, dict):
        return None
    try:
        return BridgeSessionInfo(
            pid=int(raw["pid"]),
            host=str(raw["host"]),
            port=int(raw["port"]),
            token=str(raw["token"]),
            started_at=str(raw.get("started_at", "")),
            version=str(raw.get("version", "")),
        )
    except (KeyError, TypeError, ValueError):
        return None


def remove_session_file(
    path: str | os.PathLike[str] | None = None,
    *,
    expected_pid: int | None = None,
    expected_port: int | None = None,
) -> bool:
    """删除 bridge.json；若指定 expected_pid/port，仅在匹配时删除。"""
    target = bridge_session_path(path)
    if not target.exists():
        return False
    if expected_pid is not None or expected_port is not None:
        current = read_session_file(target)
        if current is not None:
            if expected_pid is not None and current.pid != expected_pid:
                return False
            if expected_port is not None and current.port != expected_port:
                return False
    try:
        target.unlink()
        return True
    except OSError:
        return False


def json_safe(obj: Any) -> Any:
    """递归转换为严格符合 JSON 规范的对象（去除 numpy 类型与 NaN/Inf）。"""
    if obj is None or isinstance(obj, (bool, str, int)):
        return obj
    if isinstance(obj, float):
        return obj if math.isfinite(obj) else None
    if isinstance(obj, dict):
        return {str(k): json_safe(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple, set)):
        return [json_safe(v) for v in obj]
    if hasattr(obj, "item") and callable(obj.item):
        try:
            return json_safe(obj.item())
        except Exception:
            pass
    if hasattr(obj, "tolist") and callable(obj.tolist):
        try:
            return json_safe(obj.tolist())
        except Exception:
            pass
    return str(obj)
