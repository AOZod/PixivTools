"""OneBot 11 HTTP 客户端与事件上报服务器（NapCat 兼容）。"""

from __future__ import annotations

import json
import threading
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

MAX_EVENT_BODY = 16 * 1024 * 1024


class OneBotError(RuntimeError):
    def __init__(self, message: str, retcode=None):
        super().__init__(message)
        self.retcode = retcode


def text_segments(text: str) -> list[dict]:
    return [{"type": "text", "data": {"text": str(text)}}]


def media_segment(path: Path, kind: str) -> dict:
    return {
        "type": "video" if kind == "video" else "image",
        "data": {"file": Path(path).as_uri()},
    }


class OneBotClient:
    """通过 HTTP 调用 OneBot 11 API。"""

    def __init__(self, base_url: str, token: str = "", timeout: float = 15.0):
        self.base_url = str(base_url or "").strip().rstrip("/")
        self.token = str(token or "").strip()
        self.timeout = timeout

    def call(self, action: str, **params) -> dict:
        if not self.base_url:
            raise OneBotError("尚未填写 OneBot HTTP 地址")
        body = json.dumps(params, ensure_ascii=False).encode("utf-8")
        request = urllib.request.Request(
            "%s/%s" % (self.base_url, action),
            data=body,
            headers={"Content-Type": "application/json; charset=utf-8"},
            method="POST",
        )
        if self.token:
            request.add_header("Authorization", "Bearer %s" % self.token)
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                raw = response.read()
        except urllib.error.HTTPError as exc:
            detail = ""
            try:
                raw_error = exc.read().decode("utf-8", "replace").strip()
            except Exception:
                raw_error = ""
            if raw_error:
                try:
                    data = json.loads(raw_error)
                    if isinstance(data, dict):
                        detail = str(data.get("message") or data.get("wording") or "")
                except ValueError:
                    detail = raw_error
            detail = " ".join(detail.split())[:120]
            message = "OneBot 返回 HTTP %s" % exc.code
            if detail:
                message += "：%s" % detail
            raise OneBotError(message) from exc
        except (urllib.error.URLError, OSError) as exc:
            raise OneBotError("无法连接 OneBot：%s" % exc) from exc
        try:
            payload = json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError) as exc:
            raise OneBotError("OneBot 返回内容不是有效 JSON") from exc
        if not isinstance(payload, dict):
            raise OneBotError("OneBot 返回格式不正确")
        retcode = payload.get("retcode")
        status = str(payload.get("status") or "")
        if status not in ("ok", "async") or retcode not in (0, None):
            message = str(payload.get("wording") or payload.get("message") or "retcode=%s" % retcode)
            raise OneBotError(message, retcode)
        return payload.get("data") or {}

    def get_login_info(self) -> dict:
        return self.call("get_login_info")

    def send_group_text(self, group_id: int, text: str) -> dict:
        return self.call("send_group_msg", group_id=int(group_id), message=text_segments(text))

    def send_group(self, group_id: int, message: list[dict]) -> dict:
        return self.call("send_group_msg", group_id=int(group_id), message=message)

    def send_private(
        self,
        user_id: int,
        message: list[dict],
        group_id: int | None = None,
    ) -> dict:
        params = {"user_id": int(user_id), "message": message}
        if group_id:
            params["group_id"] = int(group_id)
        return self.call("send_private_msg", **params)

    def send_private_text(self, user_id: int, text: str, group_id: int | None = None) -> dict:
        return self.send_private(user_id, text_segments(text), group_id)

    def send_group_forward(
        self,
        group_id: int,
        messages: list[dict],
        summary: str = "",
    ) -> dict:
        params = {"group_id": int(group_id), "messages": messages}
        if summary:
            params["summary"] = summary
        return self.call("send_group_forward_msg", **params)

    def send_private_forward(
        self,
        user_id: int,
        messages: list[dict],
        group_id: int | None = None,
        summary: str = "",
    ) -> dict:
        params = {"user_id": int(user_id), "messages": messages}
        if group_id:
            params["group_id"] = int(group_id)
        if summary:
            params["summary"] = summary
        return self.call("send_private_forward_msg", **params)


class EventServer:
    """接收 NapCat 的 HTTP 事件上报，每个事件在独立线程处理。"""

    def __init__(self, host: str, port: int, on_event, logger=None):
        self.host = str(host or "127.0.0.1")
        self.port = int(port)
        self.on_event = on_event
        self.logger = logger or (lambda _text: None)
        self._server: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()

    @property
    def running(self) -> bool:
        return self._server is not None

    @property
    def bound_port(self) -> int:
        server = self._server
        if server is not None:
            try:
                return int(server.server_address[1])
            except (IndexError, TypeError, ValueError):
                pass
        return self.port

    def start(self) -> None:
        if self._server is not None:
            return
        self._stop.clear()
        server = ThreadingHTTPServer((self.host, self.port), _EventHandler)
        server.daemon_threads = True
        server.app = self  # type: ignore[attr-defined]
        self._server = server
        self._thread = threading.Thread(
            target=server.serve_forever,
            kwargs={"poll_interval": 0.2},
            name="PixivQQBot-EventServer",
            daemon=True,
        )
        self._thread.start()

    def stop(self) -> None:
        server = self._server
        self._server = None
        if server is not None:
            try:
                server.shutdown()
            except Exception:
                pass
            try:
                server.server_close()
            except Exception:
                pass
        if self._thread is not None:
            self._thread.join(timeout=2.0)
            self._thread = None
        self._stop.set()

    def dispatch(self, payload: dict) -> None:
        if self._stop.is_set():
            return
        threading.Thread(target=self._invoke, args=(payload,), daemon=True).start()

    def _invoke(self, payload: dict) -> None:
        try:
            self.on_event(payload)
        except Exception as exc:  # 单个事件异常不能影响服务
            self.logger("处理事件失败：%s" % exc)


class _EventHandler(BaseHTTPRequestHandler):
    server_version = "PixivQQBot/1.0"

    def _read_chunked(self) -> bytes | None:
        """NapCat 的 HTTP 上报使用 chunked 编码，需要手动解包。"""
        chunks: list[bytes] = []
        total = 0
        while True:
            line = self.rfile.readline(65536)
            if not line:
                return None
            size_text = line.strip().split(b";", 1)[0]
            try:
                size = int(size_text, 16)
            except ValueError:
                return None
            if size < 0:
                return None
            if size == 0:
                for _ in range(32):
                    trailer = self.rfile.readline(65536)
                    if trailer in (b"\r\n", b"\n", b""):
                        break
                return b"".join(chunks)
            total += size
            if total > MAX_EVENT_BODY:
                return None
            data = self.rfile.read(size)
            if len(data) != size:
                return None
            chunks.append(data)
            self.rfile.read(2)  # 每个分块后的 CRLF

    def _read_body(self) -> bytes | None:
        transfer = str(self.headers.get("Transfer-Encoding") or "").lower()
        if "chunked" in transfer:
            return self._read_chunked()
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            return None
        if length <= 0 or length > MAX_EVENT_BODY:
            return None
        return self.rfile.read(length)

    def do_POST(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler 约定
        app: EventServer = self.server.app  # type: ignore[attr-defined]
        if urlparse(self.path).path != "/event":
            self.send_error(404)
            return
        body = self._read_body()
        if body is None:
            app.logger(
                "事件上报被拒绝：无法读取请求体（Transfer-Encoding=%s，Content-Length=%s）"
                % (
                    self.headers.get("Transfer-Encoding") or "无",
                    self.headers.get("Content-Length") or "无",
                )
            )
            self.send_error(400)
            return
        try:
            payload = json.loads(body.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            app.logger("事件上报被拒绝：请求体不是有效 JSON")
            self.send_error(400)
            return
        if not isinstance(payload, dict):
            self.send_error(400)
            return
        self.send_response(204)
        self.end_headers()
        app.dispatch(payload)

    def log_message(self, format: str, *args) -> None:  # noqa: A002
        return
