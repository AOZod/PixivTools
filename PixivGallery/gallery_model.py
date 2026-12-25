"""图库扫描、元数据、缩略图与收藏库文件操作。"""

from __future__ import annotations

import hashlib
import json
import os
import random
import re
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

from PySide6.QtCore import QObject, QRunnable, QSize, Signal
from PySide6.QtGui import QColor, QImage, QImageReader, QPainter, QPen

APP_NAME = "PixivGallery"
CONFIG_DIR = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / APP_NAME
CONFIG_FILE = CONFIG_DIR / "config.json"
INDEX_FILE = CONFIG_DIR / "library_index.json"
INDEX_VERSION = 1
CACHE_DIR = CONFIG_DIR / "cache"
THUMB_DIR = CACHE_DIR / "thumbs"
POSTER_DIR = CACHE_DIR / "posters"
XP_FILE = CONFIG_DIR / "xp_works.json"
INFINITE_RANDOM_FILE = CONFIG_DIR / "infinite_random.json"
XP_VERSION = 1
INFINITE_RANDOM_VERSION = 1

MARKER_NAME = ".pixiv.json"
VIDEO_NAME = "ugoira.mp4"
IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp"}

ACTION_DEFS = [
    ("prev_image", "上一张"),
    ("next_image", "下一张"),
    ("zoom_in", "放大"),
    ("zoom_out", "缩小"),
    ("zoom_reset", "还原缩放"),
    ("favorite_work", "收藏作品"),
    ("favorite_image", "收藏单图"),
    ("prev_work", "上一个作品首图"),
    ("next_work", "下一个作品首图"),
    ("autoplay", "自动播放"),
    ("immersive", "沉浸模式"),
    ("close_image", "关闭图片"),
]
ACTION_LABELS = dict(ACTION_DEFS)

DEFAULT_SHORTCUTS = {
    "prev_image": ["A", "Left", "WheelUp"],
    "next_image": ["D", "Right", "WheelDown"],
    "zoom_in": ["W", "Up", "Ctrl+WheelUp", "+", "Shift+="],
    "zoom_out": ["S", "Down", "Ctrl+WheelDown", "-"],
    "zoom_reset": ["R"],
    "favorite_work": ["F"],
    "favorite_image": ["G"],
    "prev_work": ["Q"],
    "next_work": ["E"],
    "autoplay": ["J"],
    "immersive": ["F12"],
    "close_image": ["Esc"],
}


# ---------------------------------------------------------------- 配置


class Config:
    def __init__(self):
        self.library_roots: list[str] = []
        self.favorites_root: str = ""
        self.shortcut_revision = 1
        self.shortcuts: dict[str, list[str]] = {key: list(value) for key, value in DEFAULT_SHORTCUTS.items()}
        self.blocked_tags: list[str] = []
        self.copy_info_include_path = False
        self.background_refresh = True
        self.view_nx_visible = True
        self.view_nx_size = 46
        self.view_nx_opacity = 100
        self.view_nx_outline = False
        self.view_continuous = True
        self.view_autoplay_interval = 3.0
        self.view_play_order = "sequential"
        self.view_play_direction = "forward"
        self.load()

    def load(self) -> None:
        try:
            data = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        roots = data.get("library_roots")
        if isinstance(roots, list):
            self.library_roots = [os.path.normpath(str(item)) for item in roots if str(item).strip()]
        self.favorites_root = os.path.normpath(str(data.get("favorites_root") or "")) if data.get("favorites_root") else ""
        self.shortcut_revision = int(data.get("shortcut_revision") or 0)
        shortcuts = data.get("shortcuts")
        if isinstance(shortcuts, dict):
            for key, value in shortcuts.items():
                if key in ACTION_LABELS and isinstance(value, list):
                    self.shortcuts[key] = [str(item) for item in value if str(item).strip()]
            for key, value in DEFAULT_SHORTCUTS.items():
                self.shortcuts.setdefault(key, list(value))
        if self.shortcut_revision < 1:
            for token in ("+", "Shift+="):
                if token not in self.shortcuts["zoom_in"]:
                    self.shortcuts["zoom_in"].append(token)
            if "-" not in self.shortcuts["zoom_out"]:
                self.shortcuts["zoom_out"].append("-")
            self.shortcut_revision = 1
        blocked = data.get("blocked_tags")
        if isinstance(blocked, list):
            self.blocked_tags = sorted({str(tag).strip() for tag in blocked if str(tag).strip()}, key=str.casefold)
        self.copy_info_include_path = bool(data.get("copy_info_include_path", False))
        self.background_refresh = bool(data.get("background_refresh", True))
        self.view_nx_visible = bool(data.get("view_nx_visible", True))
        try:
            self.view_nx_size = max(16, min(96, int(data.get("view_nx_size", 46))))
        except (TypeError, ValueError):
            self.view_nx_size = 46
        try:
            self.view_nx_opacity = max(10, min(100, int(data.get("view_nx_opacity", 100))))
        except (TypeError, ValueError):
            self.view_nx_opacity = 100
        self.view_nx_outline = bool(data.get("view_nx_outline", False))
        self.view_continuous = bool(data.get("view_continuous", True))
        try:
            self.view_autoplay_interval = max(1.0, min(60.0, float(data.get("view_autoplay_interval", 3.0))))
        except (TypeError, ValueError):
            self.view_autoplay_interval = 3.0
        order = str(data.get("view_play_order") or "sequential")
        self.view_play_order = order if order in ("sequential", "random") else "sequential"
        direction = str(data.get("view_play_direction") or "forward")
        self.view_play_direction = direction if direction in ("forward", "reverse") else "forward"

    def save(self) -> None:
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        data = {
            "library_roots": self.library_roots,
            "favorites_root": self.favorites_root,
            "shortcuts": self.shortcuts,
            "shortcut_revision": self.shortcut_revision,
            "blocked_tags": self.blocked_tags,
            "copy_info_include_path": self.copy_info_include_path,
            "background_refresh": self.background_refresh,
            "view_nx_visible": self.view_nx_visible,
            "view_nx_size": self.view_nx_size,
            "view_nx_opacity": self.view_nx_opacity,
            "view_nx_outline": self.view_nx_outline,
            "view_continuous": self.view_continuous,
            "view_autoplay_interval": self.view_autoplay_interval,
            "view_play_order": self.view_play_order,
            "view_play_direction": self.view_play_direction,
        }
        CONFIG_FILE.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

    def bindings_for(self, action: str) -> list[str]:
        return self.shortcuts.get(action, [])

    @property
    def blocked_tag_set(self) -> set[str]:
        return set(self.blocked_tags)


# ---------------------------------------------------------------- 快捷键显示


def friendly_token(token: str) -> str:
    arrows = {"Left": "←", "Right": "→", "Up": "↑", "Down": "↓"}
    prefix = ""
    name = token
    for mod in ("Ctrl+", "Shift+", "Alt+"):
        if name.startswith(mod):
            prefix += mod.replace("+", "+")
            name = name[len(mod):]
    if name == "WheelUp":
        return prefix + "滚轮↑"
    if name == "WheelDown":
        return prefix + "滚轮↓"
    return prefix + arrows.get(name, name)


def friendly_bindings(tokens: list[str]) -> str:
    return " / ".join(friendly_token(token) for token in tokens) if tokens else "未设置"


# ---------------------------------------------------------------- 文件工具


def natural_key(name: str) -> list:
    return [int(part) if part.isdigit() else part.lower() for part in re.split(r"(\d+)", name)]


def find_ffmpeg() -> str | None:
    bases: list[Path] = []
    if getattr(sys, "frozen", False):
        bases.append(Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent)))
        bases.append(Path(sys.executable).parent)
    bases.append(Path(__file__).resolve().parent)
    for base in bases:
        for relative in ("ffmpeg.exe", "bin/ffmpeg.exe", "ffmpeg/ffmpeg.exe"):
            candidate = base / relative
            if candidate.is_file():
                return str(candidate)
    found = shutil.which("ffmpeg")
    if found:
        return found
    try:
        import imageio_ffmpeg

        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        return None


def send_to_recycle_bin(paths: list[Path]) -> bool:
    existing = [str(path) for path in paths if path and path.exists()]
    if not existing:
        return True
    try:
        from send2trash import send2trash

        send2trash(existing)
        return True
    except Exception:
        return False


# ---------------------------------------------------------------- 数据结构


@dataclass
class Media:
    path: Path
    kind: str  # image / video


@dataclass
class Work:
    folder: Path
    root: Path
    rel: str
    title: str
    author: str
    date: str
    tags: list[str]
    work_id: str
    media: list[Media]
    author_id: str = ""
    favorite: bool = False
    favorite_names: set[str] = field(default_factory=set)

    @property
    def count(self) -> int:
        return len(self.media)

    @property
    def media_names(self) -> set[str]:
        return {item.path.name for item in self.media}

    @property
    def key(self) -> str:
        return str(self.folder)

    @property
    def has_video(self) -> bool:
        return any(item.kind == "video" for item in self.media)


def _read_marker(folder: Path) -> dict:
    try:
        data = json.loads((folder / MARKER_NAME).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _clean_author(parent_name: str) -> str:
    name = re.sub(r"-\d+$", "", parent_name).strip()
    return name or parent_name


def _media_in_folder(folder: Path, filenames: list[str]) -> list[Media]:
    images = [
        Media(folder / name, "image")
        for name in filenames
        if Path(name).suffix.lower() in IMAGE_SUFFIXES and not name.startswith(".")
    ]
    images.sort(key=lambda item: natural_key(item.path.name))
    media = list(images)
    for name in filenames:
        if name.lower() == VIDEO_NAME:
            media.append(Media(folder / name, "video"))
    return media


def _make_work(folder: Path, root: Path, filenames: list[str]) -> Work:
    data = _read_marker(folder)
    parent_name = folder.parent.name or root.name
    author = str(data.get("author") or "").strip()
    if not author:
        if folder.parent != root:
            author = _clean_author(parent_name)
        elif re.search(r"-\d+$", root.name):
            author = _clean_author(root.name)
        else:
            author = "未知作者"
    title = str(data.get("title") or "").strip()
    date = str(data.get("date") or "").strip()[:10]
    tags = [str(tag) for tag in (data.get("tags") or []) if str(tag).strip()]

    match = re.match(r"^(\d{4}-\d{2}-\d{2})-(.+)$", folder.name)
    if match:
        date = date or match.group(1)
        title = title or match.group(2)
    if not title:
        title = folder.name

    media = _media_in_folder(folder, filenames)
    if not date:
        if media:
            try:
                date = time.strftime("%Y-%m-%d", time.localtime(media[0].path.stat().st_mtime))
            except OSError:
                date = ""
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", date):
        date = ""

    try:
        relative = folder.relative_to(root)
        rel = relative.as_posix()
        if rel == ".":
            rel = root.name
    except ValueError:
        rel = folder.name

    identity_source = parent_name if folder.parent != root else root.name
    id_match = re.search(r"-(\d+)$", identity_source)
    author_id = id_match.group(1) if id_match else ""
    if not author_id:
        author_id = str(data.get("author_id") or data.get("authorId") or "")

    return Work(
        folder=folder,
        root=root,
        rel=rel,
        title=title,
        author=author,
        date=date,
        tags=tags,
        work_id=str(data.get("id") or ""),
        media=media,
        author_id=author_id,
    )


def scan_library(roots: list[str], favorites_root: str = "", progress=None, cancelled=None) -> list[Work]:
    works: list[Work] = []
    excluded = {os.path.normcase(os.path.abspath(favorites_root))} if favorites_root else set()
    seen: set[str] = set()
    seen_dirs = 0
    for root_text in roots:
        root = Path(root_text)
        if not root.is_dir():
            continue
        for dirpath, dirnames, filenames in os.walk(root):
            if cancelled and cancelled():
                return works
            dirnames[:] = sorted(name for name in dirnames if not name.startswith("."))
            current = Path(dirpath)
            current_key = os.path.normcase(os.path.abspath(current))
            if current_key in excluded:
                dirnames[:] = []
                continue
            media = _media_in_folder(current, filenames)
            if media and current_key not in seen:
                seen.add(current_key)
                works.append(_make_work(current, root, filenames))
            seen_dirs += 1
            if progress and seen_dirs % 200 == 0:
                progress(seen_dirs)
    works.sort(key=lambda work: natural_key(work.title))
    works.sort(key=lambda work: work.date or "0000-00-00", reverse=True)
    return works


# ---------------------------------------------------------------- 图库索引缓存


def _folder_mtime_ns(path: Path) -> int:
    try:
        return path.stat().st_mtime_ns
    except OSError:
        return 0


def work_index_entry(work: Work) -> dict:
    return {
        "folder": str(work.folder),
        "root": str(work.root),
        "rel": work.rel,
        "title": work.title,
        "author": work.author,
        "date": work.date,
        "tags": list(work.tags),
        "work_id": work.work_id,
        "author_id": work.author_id,
        "media": [
            {"name": media.path.name, "kind": media.kind}
            for media in work.media
        ],
        "mtime_ns": _folder_mtime_ns(work.folder),
    }


def work_from_index(entry: dict) -> Work | None:
    try:
        folder = Path(str(entry["folder"]))
        root = Path(str(entry["root"]))
        media = [
            Media(folder / str(item["name"]), str(item.get("kind") or "image"))
            for item in (entry.get("media") or [])
            if item.get("name")
        ]
        if not media:
            return None
        return Work(
            folder=folder,
            root=root,
            rel=str(entry.get("rel") or folder.name),
            title=str(entry.get("title") or folder.name),
            author=str(entry.get("author") or "未知作者"),
            date=str(entry.get("date") or "")[:10],
            tags=[str(tag) for tag in (entry.get("tags") or []) if str(tag).strip()],
            work_id=str(entry.get("work_id") or ""),
            media=media,
            author_id=str(entry.get("author_id") or ""),
        )
    except (KeyError, TypeError, ValueError):
        return None


def load_library_index() -> dict | None:
    try:
        data = json.loads(INDEX_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or int(data.get("version") or 0) != INDEX_VERSION:
        return None
    if not isinstance(data.get("works"), list):
        return None
    return data


def save_library_index(
    works: list[Work],
    roots: list[str],
    favorites_root: str,
    favorites_index: dict[str, set[str]],
) -> None:
    try:
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        payload = {
            "version": INDEX_VERSION,
            "library_roots": [os.path.normpath(str(root)) for root in roots],
            "favorites_root": os.path.normpath(favorites_root) if favorites_root else "",
            "saved_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            "works": [work_index_entry(work) for work in works],
            "favorites": {
                str(key): sorted(str(name) for name in names)
                for key, names in favorites_index.items()
            },
        }
        tmp = INDEX_FILE.with_name(INDEX_FILE.name + ".tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, INDEX_FILE)
    except OSError:
        pass


def index_works(data: dict) -> list[Work]:
    works: list[Work] = []
    for entry in data.get("works") or []:
        if not isinstance(entry, dict):
            continue
        work = work_from_index(entry)
        if work is not None:
            works.append(work)
    return works


def index_favorites(data: dict) -> dict[str, set[str]]:
    result: dict[str, set[str]] = {}
    favorites = data.get("favorites") or {}
    if not isinstance(favorites, dict):
        return result
    for key, names in favorites.items():
        if isinstance(names, list):
            result[str(key)] = {str(name) for name in names}
    return result


def scan_library_incremental(
    roots: list[str],
    previous_entries: list[dict],
    favorites_root: str = "",
    progress=None,
    cancelled=None,
) -> list[Work]:
    """按文件夹修改时间复用缓存，只重新读取有变化的作品文件夹。"""
    previous: dict[str, dict] = {}
    for entry in previous_entries or []:
        if not isinstance(entry, dict):
            continue
        folder = str(entry.get("folder") or "")
        if folder:
            previous[os.path.normcase(os.path.abspath(folder))] = entry
    works: list[Work] = []
    excluded = {os.path.normcase(os.path.abspath(favorites_root))} if favorites_root else set()
    seen: set[str] = set()
    seen_dirs = 0
    for root_text in roots:
        root = Path(root_text)
        if not root.is_dir():
            continue
        for dirpath, dirnames, filenames in os.walk(root):
            if cancelled and cancelled():
                return works
            dirnames[:] = sorted(name for name in dirnames if not name.startswith("."))
            current = Path(dirpath)
            current_key = os.path.normcase(os.path.abspath(current))
            if current_key in excluded:
                dirnames[:] = []
                continue
            entry = previous.get(current_key)
            if entry is not None:
                try:
                    changed = current.stat().st_mtime_ns != int(entry.get("mtime_ns") or -1)
                except OSError:
                    changed = True
                if not changed:
                    cached = work_from_index(entry)
                    if cached is not None and current_key not in seen:
                        seen.add(current_key)
                        works.append(cached)
                    seen_dirs += 1
                    if progress and seen_dirs % 200 == 0:
                        progress(seen_dirs)
                    continue
            media = _media_in_folder(current, filenames)
            if media and current_key not in seen:
                seen.add(current_key)
                works.append(_make_work(current, root, filenames))
            seen_dirs += 1
            if progress and seen_dirs % 200 == 0:
                progress(seen_dirs)
    works.sort(key=lambda work: natural_key(work.title))
    works.sort(key=lambda work: work.date or "0000-00-00", reverse=True)
    return works


def scan_favorites_index(favorites_root: str) -> dict[str, set[str]]:
    index: dict[str, set[str]] = {}
    root = Path(favorites_root) if favorites_root else None
    if not root or not root.is_dir():
        return index
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [name for name in dirnames if not name.startswith(".")]
        names = {
            name
            for name in filenames
            if Path(name).suffix.lower() in IMAGE_SUFFIXES or name.lower() == VIDEO_NAME
        }
        if names:
            current = Path(dirpath)
            try:
                rel = current.relative_to(root).as_posix()
            except ValueError:
                continue
            index[rel if rel != "." else root.name] = names
    return index


def apply_favorite_state(works: list[Work], favorites_index: dict[str, set[str]]) -> None:
    for work in works:
        names = favorites_index.get(work.rel, set())
        work.favorite = bool(names)
        work.favorite_names = set(names)


# ---------------------------------------------------------------- 收藏操作


def _write_marker(folder: Path, work: Work) -> None:
    data = {
        "id": work.work_id,
        "title": work.title,
        "author": work.author,
        "date": work.date,
        "tags": work.tags,
        "source": str(work.folder),
        "saved_at": time.strftime("%Y-%m-%d %H:%M:%S"),
    }
    (folder / MARKER_NAME).write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def _favorite_target(work: Work, favorites_root: str) -> Path:
    return Path(favorites_root) / Path(work.rel)


def copy_work_to_favorites(work: Work, favorites_root: str) -> Path:
    target = _favorite_target(work, favorites_root)
    target.mkdir(parents=True, exist_ok=True)
    for media in work.media:
        shutil.copy2(media.path, target / media.path.name)
    marker = work.folder / MARKER_NAME
    if marker.is_file():
        if not (target / MARKER_NAME).is_file():
            shutil.copy2(marker, target / MARKER_NAME)
    elif not (target / MARKER_NAME).is_file():
        _write_marker(target, work)
    return target


def copy_image_to_favorites(work: Work, media: Media, favorites_root: str) -> Path:
    target = _favorite_target(work, favorites_root)
    target.mkdir(parents=True, exist_ok=True)
    shutil.copy2(media.path, target / media.path.name)
    marker = work.folder / MARKER_NAME
    if marker.is_file():
        if not (target / MARKER_NAME).is_file():
            shutil.copy2(marker, target / MARKER_NAME)
    elif not (target / MARKER_NAME).is_file():
        _write_marker(target, work)
    return target / media.path.name


def favorite_work_names(work: Work) -> set[str]:
    return set(work.media_names)


def remove_favorite_work(work: Work, favorites_root: str) -> bool:
    target = _favorite_target(work, favorites_root)
    return send_to_recycle_bin([target])


def remove_favorite_image(work: Work, media: Media, favorites_root: str) -> bool:
    target = _favorite_target(work, favorites_root)
    image = target / media.path.name
    if not image.exists():
        return True
    if not send_to_recycle_bin([image]):
        return False
    try:
        remaining = [
            path
            for path in target.iterdir()
            if path.suffix.lower() in IMAGE_SUFFIXES or path.name.lower() == VIDEO_NAME
        ]
    except OSError:
        remaining = []
    if not remaining:
        send_to_recycle_bin([target])
    return True


# ---------------------------------------------------------------- 缩略图


def _poster_path(video: Path) -> Path:
    try:
        stat = video.stat()
    except OSError:
        stat = None
    key = hashlib.sha1(
        ("%s|%s|%s" % (video, getattr(stat, "st_mtime_ns", 0), getattr(stat, "st_size", 0))).encode("utf-8")
    ).hexdigest()
    return POSTER_DIR / (key + ".jpg")


def video_poster(video: Path) -> Path | None:
    cached = _poster_path(video)
    if cached.is_file():
        return cached
    ffmpeg = find_ffmpeg()
    if not ffmpeg:
        return None
    POSTER_DIR.mkdir(parents=True, exist_ok=True)
    creation = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
    try:
        result = subprocess.run(
            [
                ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
                "-ss", "0", "-i", str(video), "-frames:v", "1", "-q:v", "3", str(cached),
            ],
            capture_output=True, creationflags=creation,
        )
    except OSError:
        return None
    return cached if result.returncode == 0 and cached.is_file() else None


def _thumb_path(source: Path) -> Path:
    try:
        stat = source.stat()
    except OSError:
        stat = None
    key = hashlib.sha1(
        ("%s|%s|%s" % (source, getattr(stat, "st_mtime_ns", 0), getattr(stat, "st_size", 0))).encode("utf-8")
    ).hexdigest()
    return THUMB_DIR / (key + ".jpg")


def placeholder_image(size: int = 320, video: bool = False) -> QImage:
    image = QImage(size, size, QImage.Format_RGB32)
    image.fill(QColor("#eef1f5"))
    painter = QPainter(image)
    painter.setRenderHint(QPainter.Antialiasing)
    painter.setPen(QPen(QColor("#c4cad3"), 2))
    painter.drawRoundedRect(8, 8, size - 16, size - 16, 10, 10)
    if video:
        from PySide6.QtGui import QPolygon
        from PySide6.QtCore import QPoint

        cx, cy = size // 2, size // 2
        painter.setBrush(QColor("#9aa3af"))
        painter.setPen(QPen(QColor("#9aa3af")))
        painter.drawPolygon(
            QPolygon([QPoint(cx - 18, cy - 26), QPoint(cx + 30, cy), QPoint(cx - 18, cy + 26)])
        )
    painter.end()
    return image


def load_thumbnail(source: Path, size: int = 360) -> QImage:
    video = source.suffix.lower() == ".mp4"
    target = source
    if video:
        poster = video_poster(source)
        if poster is None:
            return placeholder_image(size, video=True)
        target = poster
    cached = _thumb_path(target)
    if cached.is_file():
        image = QImage(str(cached))
        if not image.isNull():
            return image

    reader = QImageReader(str(target))
    reader.setAutoTransform(True)
    original = reader.size()
    if original.isValid() and original.width() > 0 and original.height() > 0:
        scale = min(size / original.width(), size / original.height(), 1.0)
        reader.setScaledSize(
            QSize(max(1, int(original.width() * scale)), max(1, int(original.height() * scale)))
        )
    image = reader.read()
    if image.isNull():
        return placeholder_image(size, video=video)

    if image.hasAlphaChannel():
        canvas = QImage(image.size(), QImage.Format_RGB32)
        canvas.fill(QColor("#ffffff"))
        painter = QPainter(canvas)
        painter.drawImage(0, 0, image)
        painter.end()
        image = canvas
    THUMB_DIR.mkdir(parents=True, exist_ok=True)
    image.save(str(cached), "JPEG", 86)
    return image


class ThumbSignals(QObject):
    done = Signal(str, QImage)


class ThumbTask(QRunnable):
    def __init__(self, key: str, source: Path, signals: ThumbSignals):
        super().__init__()
        self.key = key
        self.source = source
        self.signals = signals

    def run(self) -> None:
        try:
            image = load_thumbnail(self.source)
        except Exception:
            image = placeholder_image()
        self.signals.done.emit(self.key, image)


# ---------------------------------------------------------------- XP 图库与无限随机


def work_identity(work: Work) -> str:
    """作品稳定标识：优先作品 ID，其次相对路径（收藏库副本保持相同 rel）。"""
    if work.work_id:
        return "id:%s" % work.work_id
    return "rel:%s" % work.rel


def load_xp_keys(path: Path | None = None) -> set[str]:
    target = Path(path) if path else XP_FILE
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return set()
    if not isinstance(data, dict) or int(data.get("version") or 0) != XP_VERSION:
        return set()
    values = data.get("works")
    if not isinstance(values, list):
        return set()
    return {str(item) for item in values if str(item).strip()}


def save_xp_keys(keys: set[str], path: Path | None = None) -> None:
    target = Path(path) if path else XP_FILE
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "version": XP_VERSION,
            "works": sorted(str(item) for item in keys if str(item).strip()),
        }
        tmp = target.with_name(target.name + ".tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, target)
    except OSError:
        pass


class InfiniteRandomSession:
    """随机播放队列：每轮把所有作品无重复地随机播放一遍后再进入下一轮。"""

    def __init__(
        self,
        works: list[Work],
        state_file: Path | None = None,
        rng=None,
        persist: bool = True,
        label: str = "无限随机播放",
    ):
        self.state_file = Path(state_file) if state_file else INFINITE_RANDOM_FILE
        self.persist = bool(persist)
        self.label = str(label or "无限随机播放")
        self._works: dict[str, Work] = {}
        for work in works:
            if not work.media:
                continue
            # 随机播放按文件夹路径区分作品：同一作品 ID 可能存在多个日期文件夹。
            key = work.key
            if key in self._works:
                continue
            self._works[key] = work
        self._rng = rng or random.SystemRandom()
        self.remaining: list[str] = []
        self.current_key = ""
        self.round = 0
        self._history: list[str] = []
        self._forward: list[str] = []
        if self.persist:
            self._load()
        self._reconcile()

    def has_works(self) -> bool:
        return bool(self._works)

    @staticmethod
    def _available(work: Work | None) -> bool:
        if work is None or not work.media:
            return False
        try:
            return work.folder.exists()
        except OSError:
            return False

    def _forget(self, key: str) -> None:
        """把指定作品从会话所有队列中移除（不负责选择新的当前作品）。"""
        if not key:
            return
        self._works.pop(key, None)
        if key in self.remaining:
            self.remaining = [item for item in self.remaining if item != key]
        if key in self._history:
            self._history = [item for item in self._history if item != key]
        if key in self._forward:
            self._forward = [item for item in self._forward if item != key]

    def _take_next_available(self) -> bool:
        """从待播放队列取出下一张仍存在的作品，自动跳过已删除项。"""
        while self.remaining:
            key = self.remaining.pop(0)
            work = self._works.get(key)
            if work is not None and self._available(work):
                self.current_key = key
                return True
            self._forget(key)
        return False

    def _skip_missing_current(self) -> bool:
        """当前作品已删除时清空 current_key，返回是否发生了跳过。"""
        if not self.current_key:
            return False
        work = self._works.get(self.current_key)
        if work is not None and self._available(work):
            return False
        self._forget(self.current_key)
        self.current_key = ""
        return True

    def current_work(self) -> Work | None:
        if not self._works:
            return None
        if self.current_key and not self._skip_missing_current():
            work = self._works.get(self.current_key)
            if work is not None:
                return work
        # 当前作品缺失或为空：自动跳到下一张有效作品
        if not self.current_key:
            if not self._take_next_available():
                self._begin_round("")
            self.save()
        work = self._works.get(self.current_key)
        if work is not None and self._available(work):
            return work
        return None

    def remove_keys(self, keys: set[str] | list[str]) -> bool:
        """移除已删除的作品；若删除的是当前作品则自动跳到下一张有效牌。"""
        keys = {str(key) for key in keys if str(key)}
        if not keys:
            return self.has_works()
        changed = any(
            key in self._works
            or key in self.remaining
            or key in self._history
            or key in self._forward
            or key == self.current_key
            for key in keys
        )
        if not changed:
            return self.has_works()
        for key in keys:
            self._forget(key)
        if self.current_key in keys or self.current_key not in self._works:
            self.current_key = ""
        if not self._works:
            self.current_key = ""
            self.remaining = []
            self._history = []
            self._forward = []
            self.save()
            return False
        if self.current_key:
            current = self._works.get(self.current_key)
            if current is None or not self._available(current):
                self._forget(self.current_key)
                self.current_key = ""
        if not self.current_key:
            if not self._take_next_available():
                self._begin_round("")
        self.save()
        return self.has_works()

    def prune_missing(self) -> bool:
        missing = [
            key for key, work in list(self._works.items())
            if not self._available(work)
        ]
        if missing:
            return self.remove_keys(missing)
        return self.has_works()

    def remaining_count(self) -> int:
        return len(self.remaining)

    def _shuffle(self, keys: list[str]) -> list[str]:
        values = list(keys)
        if len(values) > 1:
            self._rng.shuffle(values)
        return values

    def _load(self) -> None:
        if not self.persist:
            return
        try:
            data = json.loads(self.state_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        if not isinstance(data, dict):
            return
        if int(data.get("version") or 0) != INFINITE_RANDOM_VERSION:
            return
        try:
            self.round = max(0, int(data.get("round") or 0))
        except (TypeError, ValueError):
            self.round = 0
        current = data.get("current")
        self.current_key = str(current) if isinstance(current, str) and current in self._works else ""
        raw_remaining = data.get("remaining")
        if isinstance(raw_remaining, list):
            seen: set[str] = set()
            remaining: list[str] = []
            for item in raw_remaining:
                key = str(item)
                if key in self._works and key != self.current_key and key not in seen:
                    seen.add(key)
                    remaining.append(key)
            self.remaining = remaining
        self._history = self._load_key_list(data.get("history"))
        self._forward = self._load_key_list(data.get("forward"))

    def _load_key_list(self, value) -> list[str]:
        if not isinstance(value, list):
            return []
        keys = [str(item) for item in value if str(item) in self._works]
        return keys[-500:]

    def _push_history(self, key: str) -> None:
        if not key:
            return
        self._history.append(key)
        if len(self._history) > 500:
            del self._history[:-500]

    def _reconcile(self) -> None:
        if not self._works:
            self.current_key = ""
            self.remaining = []
            self._history = []
            self._forward = []
            return
        if self.current_key and self.current_key not in self._works:
            self.current_key = ""
        if self.current_key:
            self._skip_missing_current()
        if not self.current_key:
            if not self._take_next_available():
                self._begin_round("")
        self.save()

    def _begin_round(self, previous: str) -> None:
        keys = list(self._works)
        if not keys:
            self.current_key = ""
            self.remaining = []
            return
        order = self._shuffle(keys)
        if len(order) > 1 and order and order[0] == previous:
            swap_index = self._rng.randrange(1, len(order))
            order[0], order[swap_index] = order[swap_index], order[0]
        self.current_key = ""
        self.remaining = order
        if self._take_next_available():
            self.round = max(1, self.round + 1)
        else:
            self.current_key = ""
            self.remaining = []

    def next_work(self) -> Work | None:
        if not self._works:
            return None
        # 当前作品已被删除时，先自动跳到下一张有效作品，不再额外前进
        if self._skip_missing_current() or not self.current_key:
            if not self.current_key:
                if not self._take_next_available():
                    self._begin_round("")
            self.save()
            return self.current_work()
        # 回看历史后前进：优先沿原路返回，不消耗本轮未播放队列。
        while self._forward:
            key = self._forward.pop()
            work = self._works.get(key)
            if work is not None and self._available(work):
                self._push_history(self.current_key)
                self.current_key = key
                self.save()
                return work
            self._forget(key)
        self._push_history(self.current_key)
        if self._take_next_available():
            self.save()
            return self.current_work()
        self._begin_round(self.current_key)
        self.save()
        return self.current_work()

    def previous_work(self) -> Work | None:
        if not self._works:
            return None
        # 当前作品已被删除时，先自动跳到下一张有效作品
        if self._skip_missing_current() or not self.current_key:
            if not self.current_key:
                if not self._take_next_available():
                    self._begin_round("")
            self.save()
            return self.current_work()
        target_key = ""
        while self._history:
            key = self._history.pop()
            work = self._works.get(key)
            if work is not None and self._available(work):
                target_key = key
                break
            self._forget(key)
        if not target_key:
            self.save()
            return None
        if self.current_key:
            self._forward.append(self.current_key)
            if len(self._forward) > 500:
                del self._forward[:-500]
        self.current_key = target_key
        self.save()
        return self.current_work()

    def save(self) -> None:
        if not self.persist:
            return
        try:
            self.state_file.parent.mkdir(parents=True, exist_ok=True)
            payload = {
                "version": INFINITE_RANDOM_VERSION,
                "round": int(self.round),
                "current": self.current_key,
                "remaining": list(self.remaining),
                "history": list(self._history),
                "forward": list(self._forward),
            }
            tmp = self.state_file.with_name(self.state_file.name + ".tmp")
            tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            os.replace(tmp, self.state_file)
        except OSError:
            pass
