"""本地 HTTP JSON-RPC Bridge 服务（仅监听 127.0.0.1 + Bearer Token 鉴权）。"""

from __future__ import annotations

import json
import os
import secrets
import threading
from collections.abc import Callable
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from .. import __version__
from .dispatcher import BridgeDispatcher
from .protocol import (
    BridgeSessionInfo,
    bridge_session_path,
    json_safe,
    remove_session_file,
    write_session_file,
)


class _QuietHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True


class BridgeServer:
    """运行在后台守护线程上的轻量本地 HTTP 服务。"""

    def __init__(
        self,
        dispatcher: BridgeDispatcher,
        *,
        host: str = "127.0.0.1",
        port: int = 0,
        token: str | None = None,
        session_path: str | os.PathLike[str] | None = None,
        invoke_on_main: Callable[[Callable[[], Any]], Any] | None = None,
    ):
        self.dispatcher = dispatcher
        self.host = host
        self.requested_port = int(port)
        self.token = token or secrets.token_urlsafe(24)
        self.session_path = bridge_session_path(session_path)
        self.invoke_on_main = invoke_on_main
        self._dispatch_lock = threading.Lock()
        self._httpd: _QuietHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self.info: BridgeSessionInfo | None = None

    def _run_dispatch(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        if self.invoke_on_main is not None:
            return self.invoke_on_main(lambda: self.dispatcher.dispatch(method, params))
        with self._dispatch_lock:
            return self.dispatcher.dispatch(method, params)

    def _make_handler(self):
        server = self

        class _Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
                # 不向 stdout/stderr 刷屏（MCP stdio 或 windowed exe 中尤其重要）
                return

            def _send_json(self, status: int, payload: dict[str, Any]) -> None:
                body = json.dumps(json_safe(payload), ensure_ascii=False, allow_nan=False).encode(
                    "utf-8"
                )
                self.send_response(status)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def _authorized(self) -> bool:
                header = self.headers.get("Authorization", "")
                expected = f"Bearer {server.token}"
                return secrets.compare_digest(header, expected)

            def do_GET(self) -> None:  # noqa: N802
                if self.path.split("?", 1)[0] != "/health":
                    self._send_json(404, {"ok": False, "error": "Not found"})
                    return
                if not self._authorized():
                    self._send_json(401, {"ok": False, "error": "Unauthorized"})
                    return
                result = server._run_dispatch("health", {})
                self._send_json(200, result)

            def do_POST(self) -> None:  # noqa: N802
                if self.path.split("?", 1)[0] != "/rpc":
                    self._send_json(404, {"ok": False, "error": "Not found"})
                    return
                if not self._authorized():
                    self._send_json(401, {"ok": False, "error": "Unauthorized"})
                    return
                try:
                    length = int(self.headers.get("Content-Length", "0"))
                except ValueError:
                    length = 0
                raw = self.rfile.read(length) if length > 0 else b"{}"
                try:
                    body = json.loads(raw.decode("utf-8"))
                except Exception:
                    self._send_json(400, {"ok": False, "error": "Invalid JSON body"})
                    return
                if not isinstance(body, dict) or not body.get("method"):
                    self._send_json(400, {"ok": False, "error": "Missing 'method'"})
                    return
                method = str(body["method"])
                params = body.get("params") if isinstance(body.get("params"), dict) else {}
                try:
                    result = server._run_dispatch(method, params)
                    self._send_json(200, result)
                except Exception as exc:
                    self._send_json(500, {"ok": False, "error": str(exc)})

        return _Handler

    def start(self) -> BridgeSessionInfo:
        if self._httpd is not None and self.info is not None:
            return self.info
        self._httpd = _QuietHTTPServer((self.host, self.requested_port), self._make_handler())
        bound_port = int(self._httpd.server_address[1])
        self.info = BridgeSessionInfo(
            pid=os.getpid(),
            host=self.host,
            port=bound_port,
            token=self.token,
            started_at=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            version=__version__,
        )
        write_session_file(self.info, self.session_path)
        self._thread = threading.Thread(
            target=self._httpd.serve_forever, name="spectra-bridge", daemon=True
        )
        self._thread.start()
        return self.info

    def stop(self) -> None:
        info = self.info
        httpd = self._httpd
        self._httpd = None
        if httpd is not None:
            try:
                httpd.shutdown()
            except Exception:
                pass
            try:
                httpd.server_close()
            except Exception:
                pass
        if info is not None:
            remove_session_file(self.session_path, expected_pid=info.pid, expected_port=info.port)
