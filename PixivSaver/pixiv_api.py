"""Pixiv 网页接口的最小封装：登录态、限速、重试与原图下载。"""

from __future__ import annotations

import json
import os
import re
import socket
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

BASE = "https://www.pixiv.net"
UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
LOGIN_HINT = "登录态无效或已过期，请重新复制 PHPSESSID"
_ORIGINAL_SOCKET = socket.socket


class PixivError(Exception):
    """接口返回错误或网络请求失败。"""

    def __init__(self, message: str = "", retryable: bool = True):
        super().__init__(message)
        self.retryable = bool(retryable)


class PixivRateLimitError(PixivError):
    """Pixiv 持续限流，本次请求已放弃。"""


class ByteCounter:
    """线程安全的下载字节计数，供界面计算实时速度。"""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._value = 0

    def add(self, amount: int) -> None:
        if amount <= 0:
            return
        with self._lock:
            self._value += int(amount)

    def value(self) -> int:
        with self._lock:
            return self._value


class _GlobalLimiter:
    """所有任务共用的请求节流器，遇到 429 时全局冷却。"""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._next_at = 0.0
        self._cooldown_until = 0.0
        self.interval = 0.35

    def acquire(self) -> None:
        with self._lock:
            now = time.monotonic()
            start = max(now, self._next_at, self._cooldown_until)
            self._next_at = start + self.interval
            wait = start - now
        if wait > 0:
            time.sleep(wait)

    def penalize(self, seconds: float) -> None:
        with self._lock:
            now = time.monotonic()
            self._cooldown_until = max(self._cooldown_until, now + seconds)
            self._next_at = max(self._next_at, self._cooldown_until)
            self.interval = min(2.0, self.interval * 1.6)

    def reward(self) -> None:
        with self._lock:
            if self.interval > 0.35:
                self.interval = max(0.35, self.interval * 0.985)


LIMITER = _GlobalLimiter()


def normalize_cookie(raw: str) -> str:
    raw = (raw or "").strip()
    if raw.lower().startswith("cookie:"):
        raw = raw[7:].strip()
    match = re.search(r"PHPSESSID=([^;\s]+)", raw, re.I)
    if match:
        return "PHPSESSID=" + match.group(1)
    if raw and not re.search(r"[;\s=]", raw):
        return "PHPSESSID=" + raw
    return raw


def _retry_after_seconds(headers) -> int:
    try:
        value = headers.get("Retry-After") if headers else None
        if value is None:
            return 0
        return max(1, min(120, int(float(value))))
    except (TypeError, ValueError):
        return 0


def validate_proxy(raw: str) -> str:
    """只校验代理地址格式，不创建连接、不修改全局 socket。"""
    proxy = (raw or "").strip()
    if not proxy:
        return ""
    address = proxy if "://" in proxy else "http://" + proxy
    parsed = urllib.parse.urlparse(address)
    scheme = (parsed.scheme or "http").lower()
    if not parsed.hostname:
        raise PixivError("代理地址格式不正确：%s" % proxy)
    try:
        parsed.port
    except ValueError:
        raise PixivError("代理端口不正确：%s" % proxy) from None
    if scheme.startswith("socks"):
        try:
            import socks  # noqa: F401
        except ImportError as exc:
            raise PixivError("当前环境缺少 SOCKS 支持，请改用 HTTP 代理") from exc
        return "socks5://%s:%d" % (parsed.hostname, parsed.port or 1080)
    if scheme not in ("http", "https"):
        raise PixivError("仅支持 http:// 或 socks5:// 代理")
    return "http://%s:%d" % (parsed.hostname, parsed.port or 8080)


class PixivClient:
    def __init__(
        self,
        cookie: str = "",
        proxy: str = "",
        on_notice=None,
        stop_event=None,
        pause_event=None,
        byte_counter: ByteCounter | None = None,
    ):
        self.cookie = normalize_cookie(cookie)
        self.proxy = (proxy or "").strip()
        self.on_notice = on_notice
        self.stop_event = stop_event
        self.pause_event = pause_event
        self.byte_counter = byte_counter
        self._opener = self._build_opener()

    def _wait_if_paused(self) -> None:
        while self.pause_event is not None and not self.pause_event.is_set():
            if self.stop_event and self.stop_event.is_set():
                raise PixivError("已停止")
            time.sleep(0.15)

    def _sleep(self, seconds: float) -> None:
        end = time.monotonic() + max(0.0, seconds)
        while True:
            self._wait_if_paused()
            if self.stop_event and self.stop_event.is_set():
                raise PixivError("已停止")
            remain = end - time.monotonic()
            if remain <= 0:
                return
            time.sleep(min(0.25, remain))

    # ---------- 代理 ----------

    def _build_opener(self) -> urllib.request.OpenerDirector:
        socket.socket = _ORIGINAL_SOCKET
        if not self.proxy:
            return urllib.request.build_opener()
        address = self.proxy if "://" in self.proxy else "http://" + self.proxy
        parsed = urllib.parse.urlparse(address)
        scheme = (parsed.scheme or "http").lower()
        host = parsed.hostname
        if not host:
            raise PixivError("代理地址格式不正确：%s" % self.proxy)
        try:
            port = parsed.port
        except ValueError:
            raise PixivError("代理端口不正确：%s" % self.proxy) from None

        if scheme.startswith("socks"):
            try:
                import socks
            except ImportError as exc:
                raise PixivError("当前环境缺少 SOCKS 支持，请改用 HTTP 代理") from exc
            port = port or 1080
            socks.set_default_proxy(
                socks.SOCKS5, host, port, True, parsed.username, parsed.password,
            )
            socket.socket = socks.socksocket
            self.proxy = "socks5://%s:%d" % (host, port)
            return urllib.request.build_opener()

        if scheme not in ("http", "https"):
            raise PixivError("仅支持 http:// 或 socks5:// 代理")
        port = port or 8080
        auth = ""
        if parsed.username:
            auth = "%s:%s@" % (
                urllib.parse.quote(parsed.username),
                urllib.parse.quote(parsed.password or ""),
            )
        proxy_url = "http://%s%s:%d" % (auth, host, port)
        self.proxy = "http://%s:%d" % (host, port)
        handler = urllib.request.ProxyHandler({"http": proxy_url, "https": proxy_url})
        return urllib.request.build_opener(handler)

    # ---------- 基础请求 ----------

    def _headers(self, accept: str = "application/json") -> dict:
        headers = {
            "User-Agent": UA,
            "Accept": accept,
            "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
            "Referer": BASE + "/",
        }
        if self.cookie:
            headers["Cookie"] = self.cookie
        return headers

    def _notice(self, message: str) -> None:
        if self.on_notice:
            self.on_notice(message)

    def _api(self, path: str, params: dict | list | None = None, attempts: int = 6):
        url = BASE + path
        if params:
            url += "?" + urllib.parse.urlencode(params)
        last_error = ""
        for attempt in range(attempts):
            self._wait_if_paused()
            LIMITER.acquire()
            self._wait_if_paused()
            request = urllib.request.Request(url, headers=self._headers())
            retry_after = 0
            try:
                with self._opener.open(request, timeout=30) as response:
                    retry_after = _retry_after_seconds(response.headers)
                    payload = json.loads(response.read().decode("utf-8"))
            except urllib.error.HTTPError as exc:
                if exc.code == 403:
                    raise PixivError("Pixiv 返回 403：" + LOGIN_HINT) from exc
                if exc.code == 404:
                    raise PixivError("作品或作者不存在（404）") from exc
                if exc.code == 429:
                    delay = _retry_after_seconds(exc.headers) or min(60, 5 * (2 ** attempt))
                    LIMITER.penalize(delay)
                    self._notice("Pixiv 请求过于频繁（429），等待约 %d 秒后重试…" % delay)
                    last_error = "请求过于频繁（429）"
                    continue
                if 500 <= exc.code < 600:
                    last_error = "Pixiv 服务器错误（%d）" % exc.code
                    self._sleep(1.5 * (attempt + 1))
                    continue
                raise PixivError("请求失败（HTTP %d）" % exc.code) from exc
            except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError) as exc:
                last_error = "网络异常：%s" % exc
                self._sleep(1.2 * (attempt + 1))
                continue
            if payload.get("error"):
                message = str(payload.get("message") or "未知错误")
                lower = message.lower()
                if "rate limit" in lower or "頻繁" in message:
                    delay = retry_after or min(60, 5 * (2 ** attempt))
                    LIMITER.penalize(delay)
                    self._notice("Pixiv 请求过于频繁，等待约 %d 秒后重试…" % delay)
                    last_error = message
                    continue
                if "login" in lower or "ログイン" in message:
                    raise PixivError("Pixiv 拒绝访问：%s（%s）" % (message, LOGIN_HINT))
                raise PixivError("Pixiv 返回错误：%s" % message)
            LIMITER.reward()
            return payload.get("body")
        if "429" in last_error or "频繁" in last_error:
            raise PixivRateLimitError("Pixiv 持续限流，已停止当前任务；请稍后再试")
        raise PixivError(last_error or "请求失败")

    # ---------- 业务接口 ----------

    def user_work_ids(self, user_id: str) -> list[str]:
        body = self._api("/ajax/user/%s/profile/all" % user_id, {"lang": "zh"}) or {}
        ids: set[str] = set()
        for key in ("illusts", "manga"):
            data = body.get(key) or {}
            if isinstance(data, dict):
                ids.update(str(item) for item in data.keys())
        return sorted(ids, key=lambda item: int(item) if item.isdigit() else 0)

    def user_illusts_batch(
        self,
        user_id: str,
        work_ids: list[str],
        batch_size: int = 50,
    ) -> dict[str, dict]:
        """一次请求读取多个作品的详情，返回 {作品ID: 详情}。"""
        result: dict[str, dict] = {}
        ids = [str(item) for item in work_ids]
        size = max(1, int(batch_size))
        for start in range(0, len(ids), size):
            chunk = ids[start:start + size]
            params: list[tuple[str, str]] = [("ids[]", work_id) for work_id in chunk]
            params.extend(
                [
                    ("work_category", "illustManga"),
                    ("is_first_page", "1"),
                    ("lang", "zh"),
                ]
            )
            body = self._api("/ajax/user/%s/profile/illusts" % user_id, params) or {}
            works = body.get("works") if isinstance(body, dict) else None
            entries = []
            if isinstance(works, dict):
                for key, value in works.items():
                    if isinstance(value, dict):
                        value = dict(value)
                        value.setdefault("id", str(key))
                        entries.append(value)
            elif isinstance(works, list):
                entries = [value for value in works if isinstance(value, dict)]
            for work in entries:
                work_id = str(work.get("id") or "")
                if work_id in chunk:
                    result[work_id] = work
        return result

    def illust_detail(self, work_id: str) -> dict:
        return self._api("/ajax/illust/%s" % work_id, {"lang": "zh"}) or {}

    def illust_pages(self, work_id: str) -> list[dict]:
        return self._api("/ajax/illust/%s/pages" % work_id, {"lang": "zh"}) or []

    def ugoira_meta(self, work_id: str) -> dict:
        return self._api("/ajax/illust/%s/ugoira_meta" % work_id, {"lang": "zh"}) or {}

    # ---------- 文件下载 ----------

    def download(self, url: str, dest: Path, stop: threading.Event | None = None) -> int:
        dest.parent.mkdir(parents=True, exist_ok=True)
        part = dest.with_name(dest.name + ".part")
        if dest.exists() and dest.stat().st_size == 0:
            try:
                dest.unlink()
            except OSError:
                pass
        headers = self._headers(
            accept="image/avif,image/webp,image/*,*/*;q=0.8",
        )
        last_error: Exception | None = None
        for attempt in range(3):
            self._wait_if_paused()
            if stop and stop.is_set():
                raise PixivError("已停止", retryable=False)
            try:
                request = urllib.request.Request(url, headers=headers)
                with self._opener.open(request, timeout=45) as response:
                    expected = int(response.headers.get("Content-Length") or 0)
                    received = 0
                    with open(part, "wb") as handle:
                        while True:
                            self._wait_if_paused()
                            if stop and stop.is_set():
                                raise PixivError("已停止", retryable=False)
                            chunk = response.read(65536)
                            if not chunk:
                                break
                            handle.write(chunk)
                            received += len(chunk)
                            if self.byte_counter is not None:
                                self.byte_counter.add(len(chunk))
                    if expected and received != expected:
                        raise PixivError("文件不完整")
                self._finalize(part, dest)
                return received
            except urllib.error.HTTPError as exc:
                if exc.code == 403:
                    raise PixivError("原图被拒绝（403）：" + LOGIN_HINT, retryable=False) from exc
                if exc.code == 404:
                    raise PixivError("原图不存在（404）", retryable=False) from exc
                if exc.code == 429:
                    delay = _retry_after_seconds(exc.headers) or min(30, 5 * (attempt + 1))
                    self._notice("图片下载被限流（429），等待约 %d 秒…" % delay)
                    last_error = PixivError("下载被限流（429）")
                    self._sleep(delay)
                    continue
                last_error = PixivError("下载失败（HTTP %d）" % exc.code)
                self._sleep(1.5 * (attempt + 1))
            except (urllib.error.URLError, TimeoutError) as exc:
                last_error = PixivError("下载中断：%s" % exc)
                self._sleep(1.5 * (attempt + 1))
            except OSError as exc:
                last_error = PixivError("写入临时文件失败：%s" % exc)
                self._sleep(1.5 * (attempt + 1))
        if part.exists():
            try:
                part.unlink()
            except OSError:
                pass
        raise last_error or PixivError("下载失败")

    def _finalize(self, part: Path, dest: Path) -> None:
        """把 .part 原子改名为目标文件；被占用时短间隔重试。"""
        last_error: Exception | None = None
        for attempt in range(10):
            try:
                os.replace(part, dest)
                return
            except OSError as exc:
                last_error = exc
                winerror = getattr(exc, "winerror", None)
                if winerror not in (5, 32, 33) and not isinstance(exc, PermissionError):
                    raise PixivError("写入文件失败：%s" % exc) from exc
                self._sleep(min(2.0, 0.2 * (attempt + 1)))
        raise PixivError(
            "目标文件被其他程序占用，无法写入：%s（临时文件：%s）" % (dest, part)
        ) from last_error
