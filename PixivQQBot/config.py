"""配置、运行目录与开机自启。"""

from __future__ import annotations

import json
import os
import re
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

APP_NAME = "PixivQQBot"
APP_VERSION = "1.3.2"

CONFIG_DIR = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / APP_NAME
CONFIG_FILE = CONFIG_DIR / "config.json"
DAILY_FILE = CONFIG_DIR / "daily.json"
LOG_FILE = CONFIG_DIR / "bot.log"
ERROR_FILE = CONFIG_DIR / "error.log"

GALLERY_DIR = CONFIG_DIR.parent / "PixivGallery"
GALLERY_INDEX = GALLERY_DIR / "library_index.json"
GALLERY_DAILY_FILE = GALLERY_DIR / "daily_random.json"

AUTOSTART_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"


def _split_tokens(text: str) -> list[str]:
    return [item for item in re.split(r"[\s,，、;；]+", str(text or "")) if item]


def parse_group_ids(value) -> list[int]:
    """把「123, 456」「123 456」或列表统一成去重的群号列表。"""
    if isinstance(value, (list, tuple, set)):
        tokens = [str(item) for item in value]
    else:
        tokens = _split_tokens(str(value or ""))
    result: list[int] = []
    for token in tokens:
        token = token.strip()
        if token.isdigit() and int(token) > 0 and int(token) not in result:
            result.append(int(token))
    return result


def parse_tags(value) -> list[str]:
    if isinstance(value, (list, tuple, set)):
        items = [str(item).strip() for item in value]
    else:
        items = [item.strip() for item in re.split(r"[\n,，、;；]+", str(value or ""))]
    result: list[str] = []
    seen: set[str] = set()
    for item in items:
        lowered = item.casefold()
        if item and lowered not in seen:
            seen.add(lowered)
            result.append(item)
    return result


@dataclass
class AppConfig:
    api_base: str = "http://127.0.0.1:3000"
    api_token: str = ""
    group_ids: list[int] = field(default_factory=list)
    listen_host: str = "127.0.0.1"
    listen_port: int = 5701
    slot_count: int = 10
    cooldown_days: int = 30
    max_media: int = 0
    exclude_favorites: bool = True
    blocked_tags: list[str] = field(default_factory=list)
    auto_start: bool = True
    minimize_to_tray: bool = True
    autostart: bool = False
    debug_qq: int = 0

    @classmethod
    def load(cls, path: Path = CONFIG_FILE) -> "AppConfig":
        config = cls()
        try:
            data = json.loads(Path(path).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return config
        if not isinstance(data, dict):
            return config
        if isinstance(data.get("api_base"), str):
            config.api_base = data["api_base"]
        if isinstance(data.get("api_token"), str):
            config.api_token = data["api_token"]
        config.group_ids = parse_group_ids(data.get("group_ids"))
        if isinstance(data.get("listen_host"), str) and data["listen_host"].strip():
            config.listen_host = data["listen_host"].strip()
        config.listen_port = _clamp_int(data.get("listen_port"), 1024, 65535, 5701)
        config.slot_count = _clamp_int(data.get("slot_count"), 1, 10, 10)
        config.cooldown_days = _clamp_int(data.get("cooldown_days"), 0, 365, 30)
        config.max_media = _clamp_int(data.get("max_media"), 0, 100, 0)
        config.exclude_favorites = bool(data.get("exclude_favorites", True))
        config.blocked_tags = parse_tags(data.get("blocked_tags"))
        config.auto_start = bool(data.get("auto_start", True))
        config.minimize_to_tray = bool(data.get("minimize_to_tray", True))
        config.autostart = bool(data.get("autostart", False))
        config.debug_qq = _clamp_int(data.get("debug_qq"), 0, 999999999999, 0)
        config.normalize()
        return config

    def normalize(self) -> None:
        base = str(self.api_base or "").strip().rstrip("/")
        if base and not re.match(r"^https?://", base, re.IGNORECASE):
            base = "http://" + base
        self.api_base = base or "http://127.0.0.1:3000"
        self.api_token = str(self.api_token or "").strip()
        self.group_ids = parse_group_ids(self.group_ids)
        self.listen_host = str(self.listen_host or "127.0.0.1").strip() or "127.0.0.1"
        self.listen_port = _clamp_int(self.listen_port, 1024, 65535, 5701)
        self.slot_count = _clamp_int(self.slot_count, 1, 10, 10)
        self.cooldown_days = _clamp_int(self.cooldown_days, 0, 365, 30)
        self.max_media = _clamp_int(self.max_media, 0, 100, 0)
        self.blocked_tags = parse_tags(self.blocked_tags)
        self.debug_qq = _clamp_int(self.debug_qq, 0, 999999999999, 0)

    def save(self, path: Path = CONFIG_FILE) -> None:
        self.normalize()
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        data = {
            "version": 1,
            "api_base": self.api_base,
            "api_token": self.api_token,
            "group_ids": self.group_ids,
            "listen_host": self.listen_host,
            "listen_port": self.listen_port,
            "slot_count": self.slot_count,
            "cooldown_days": self.cooldown_days,
            "max_media": self.max_media,
            "exclude_favorites": self.exclude_favorites,
            "blocked_tags": self.blocked_tags,
            "auto_start": self.auto_start,
            "minimize_to_tray": self.minimize_to_tray,
            "autostart": self.autostart,
            "debug_qq": self.debug_qq,
        }
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, path)


def _clamp_int(value, low: int, high: int, default: int) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        return default
    return max(low, min(high, number))


def append_log(text: str) -> None:
    """写入运行日志，超过 2MB 时轮换一次。"""
    try:
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        if LOG_FILE.is_file() and LOG_FILE.stat().st_size > 2 * 1024 * 1024:
            backup = LOG_FILE.with_name(LOG_FILE.name + ".1")
            try:
                backup.unlink()
            except OSError:
                pass
            LOG_FILE.replace(backup)
        with LOG_FILE.open("a", encoding="utf-8") as handle:
            handle.write("[%s] %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), text))
    except OSError:
        pass


def _autostart_command() -> str:
    if getattr(sys, "frozen", False):
        return '"%s" --minimized' % sys.executable
    python = Path(sys.executable)
    if python.name.lower() == "python.exe":
        pythonw = python.with_name("pythonw.exe")
        if pythonw.is_file():
            python = pythonw
    script = Path(__file__).resolve().with_name("main.py")
    return '"%s" "%s" --minimized' % (python, script)


def apply_autostart(enabled: bool) -> None:
    """写入或删除当前用户的启动项；非 Windows 环境直接忽略。"""
    if os.name != "nt":
        return
    import winreg

    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, AUTOSTART_KEY, 0, winreg.KEY_SET_VALUE) as key:
        if enabled:
            winreg.SetValueEx(key, APP_NAME, 0, winreg.REG_SZ, _autostart_command())
        else:
            try:
                winreg.DeleteValue(key, APP_NAME)
            except FileNotFoundError:
                pass


def autostart_enabled() -> bool:
    if os.name != "nt":
        return False
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, AUTOSTART_KEY, 0, winreg.KEY_READ) as key:
            winreg.QueryValueEx(key, APP_NAME)
        return True
    except OSError:
        return False
