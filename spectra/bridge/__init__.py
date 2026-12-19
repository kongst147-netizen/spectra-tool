"""本地控制桥（Bridge）：让外部 MCP / CLI 安全遥控活着的 Spectra GUI。"""

from .client import BridgeClient, BridgeConnectionError
from .dispatcher import BridgeDispatcher
from .protocol import (
    BridgeSessionInfo,
    bridge_session_path,
    is_pid_alive,
    json_safe,
    read_session_file,
    remove_session_file,
    write_session_file,
)
from .server import BridgeServer

__all__ = [
    "BridgeClient",
    "BridgeConnectionError",
    "BridgeDispatcher",
    "BridgeServer",
    "BridgeSessionInfo",
    "bridge_session_path",
    "is_pid_alive",
    "json_safe",
    "read_session_file",
    "remove_session_file",
    "write_session_file",
]
