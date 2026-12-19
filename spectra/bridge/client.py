"""Bridge 客户端：发现存活 GUI 会话，未启动时可自动拉起并置顶。"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from typing import Any

from .protocol import (
    BRIDGE_FILE_ENV,
    BridgeSessionInfo,
    bridge_session_path,
    is_pid_alive,
    read_session_file,
    remove_session_file,
)


class BridgeConnectionError(RuntimeError):
    """无法连接或启动 Spectra GUI Bridge。"""


class BridgeClient:
    """与本地 Spectra Bridge 通信的轻量标准库客户端。"""

    def __init__(
        self,
        session_path: str | os.PathLike[str] | None = None,
        *,
        auto_launch: bool = True,
        launch_cmd: list[str] | None = None,
        launch_timeout: float = 15.0,
    ):
        self.session_path = bridge_session_path(session_path)
        self.auto_launch = auto_launch
        self.launch_cmd = list(launch_cmd) if launch_cmd is not None else None
        self.launch_timeout = float(launch_timeout)

    def _http_json(
        self,
        info: BridgeSessionInfo,
        method: str,
        path: str,
        payload: dict[str, Any] | None = None,
        timeout: float = 10.0,
    ) -> dict[str, Any]:
        url = f"http://{info.host}:{info.port}{path}"
        data = json.dumps(payload or {}, ensure_ascii=False).encode("utf-8") if payload else None
        headers = {"Authorization": f"Bearer {info.token}"}
        if data is not None:
            headers["Content-Type"] = "application/json; charset=utf-8"
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8")
            return json.loads(raw)

    def _check_alive(self, info: BridgeSessionInfo) -> bool:
        if not is_pid_alive(info.pid):
            return False
        try:
            res = self._http_json(info, "GET", "/health", timeout=2.0)
            return bool(res.get("ok"))
        except Exception:
            return False

    def _spawn_gui(self) -> None:
        if self.launch_cmd is not None:
            cmd = list(self.launch_cmd)
        elif getattr(sys, "frozen", False):
            cmd = [sys.executable, "--bridge", "--bridge-file", str(self.session_path)]
        else:
            cmd = [
                sys.executable,
                "-m",
                "spectra",
                "--bridge",
                "--bridge-file",
                str(self.session_path),
            ]
        env = os.environ.copy()
        env[BRIDGE_FILE_ENV] = str(self.session_path)
        kwargs: dict[str, Any] = {
            "stdin": subprocess.DEVNULL,
            "stdout": subprocess.DEVNULL,
            "stderr": subprocess.DEVNULL,
            "env": env,
            "close_fds": True,
        }
        if os.name == "nt":
            kwargs["creationflags"] = (
                subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.DETACHED_PROCESS
            )
        else:
            kwargs["start_new_session"] = True
        subprocess.Popen(cmd, **kwargs)

    def ensure_connected(self) -> BridgeSessionInfo:
        info = read_session_file(self.session_path)
        if info is not None:
            if self._check_alive(info):
                return info
            remove_session_file(self.session_path, expected_pid=info.pid, expected_port=info.port)
        if not self.auto_launch:
            raise BridgeConnectionError(
                f"Spectra GUI bridge is not running (session file: {self.session_path})"
            )
        self._spawn_gui()
        deadline = time.monotonic() + self.launch_timeout
        while time.monotonic() < deadline:
            time.sleep(0.15)
            info = read_session_file(self.session_path)
            if info is not None and self._check_alive(info):
                return info
        raise BridgeConnectionError(
            f"Timed out waiting for Spectra GUI bridge ({self.launch_timeout:.1f}s)"
        )

    def call(
        self,
        method: str,
        params: dict[str, Any] | None = None,
        *,
        timeout: float = 60.0,
    ) -> dict[str, Any]:
        last_exc: Exception | None = None
        for attempt in range(2):
            info = self.ensure_connected()
            try:
                return self._http_json(
                    info,
                    "POST",
                    "/rpc",
                    {"method": method, "params": dict(params or {})},
                    timeout=timeout,
                )
            except (urllib.error.URLError, ConnectionError, OSError) as exc:
                last_exc = exc
                if attempt == 0 and self.auto_launch:
                    remove_session_file(
                        self.session_path, expected_pid=info.pid, expected_port=info.port
                    )
                    continue
                break
        raise BridgeConnectionError(f"Bridge RPC failed for '{method}': {last_exc}")
