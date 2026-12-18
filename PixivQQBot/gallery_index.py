"""只读图库索引，为群每日翻牌提供作品与文件路径。"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

from config import GALLERY_INDEX

IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp"}


@dataclass
class MediaItem:
    name: str
    kind: str  # image / video

    def path_in(self, folder: Path) -> Path:
        return folder / self.name

    def to_dict(self) -> dict:
        return {"name": self.name, "kind": self.kind}

    @classmethod
    def from_dict(cls, data: dict) -> "MediaItem | None":
        if not isinstance(data, dict):
            return None
        name = str(data.get("name") or "").strip()
        if not name:
            return None
        kind = str(data.get("kind") or "image").strip().lower()
        return cls(name=name, kind="video" if kind == "video" else "image")


@dataclass
class Work:
    key: str
    folder: Path
    root: Path
    rel: str
    title: str
    author: str
    author_id: str
    date: str
    tags: list[str]
    work_id: str
    media: list[MediaItem] = field(default_factory=list)
    favorite: bool = False

    @property
    def link(self) -> str:
        return "https://www.pixiv.net/artworks/%s" % self.work_id if self.work_id else ""

    @property
    def author_link(self) -> str:
        return "https://www.pixiv.net/users/%s" % self.author_id if self.author_id else ""

    @property
    def image_count(self) -> int:
        return sum(1 for item in self.media if item.kind == "image")

    @property
    def has_video(self) -> bool:
        return any(item.kind == "video" for item in self.media)

    def to_dict(self) -> dict:
        return {
            "key": self.key,
            "folder": str(self.folder),
            "root": str(self.root),
            "rel": self.rel,
            "title": self.title,
            "author": self.author,
            "author_id": self.author_id,
            "date": self.date,
            "tags": list(self.tags),
            "work_id": self.work_id,
            "media": [item.to_dict() for item in self.media],
        }

    @classmethod
    def from_dict(cls, data: dict) -> "Work | None":
        if not isinstance(data, dict):
            return None
        folder = str(data.get("folder") or "").strip()
        if not folder:
            return None
        media: list[MediaItem] = []
        for item in data.get("media") or []:
            parsed = MediaItem.from_dict(item)
            if parsed and Path(parsed.name).suffix.lower() in IMAGE_SUFFIXES | {".mp4"}:
                media.append(parsed)
        if not media:
            return None
        tags = [str(tag) for tag in data.get("tags") or [] if str(tag).strip()]
        key = str(data.get("key") or "").strip()
        work_id = str(data.get("work_id") or "").strip()
        if not key:
            key = "id:%s" % work_id if work_id else "dir:%s" % folder.casefold()
        return cls(
            key=key,
            folder=Path(folder),
            root=Path(str(data.get("root") or "")),
            rel=str(data.get("rel") or ""),
            title=str(data.get("title") or "").strip(),
            author=str(data.get("author") or "").strip(),
            author_id=str(data.get("author_id") or "").strip(),
            date=str(data.get("date") or "").strip(),
            tags=tags,
            work_id=work_id,
            media=media,
        )

    def existing_media(self) -> list[tuple[Path, str]]:
        result: list[tuple[Path, str]] = []
        for item in self.media:
            path = item.path_in(self.folder)
            try:
                if path.is_file():
                    result.append((path, item.kind))
            except OSError:
                continue
        return result


def _normalized_rel(rel: str) -> str:
    return str(rel or "").replace("\\", "/").strip("/").casefold()


def normalize_blocked(tags) -> set[str]:
    return {str(tag).strip().casefold() for tag in tags or [] if str(tag).strip()}


def is_blocked(work: Work, blocked: set[str]) -> bool:
    if not blocked:
        return False
    return any(tag.casefold() in blocked for tag in work.tags)


class GalleryLibrary:
    """读取 PixivGallery 导出的 library_index.json，按文件时间缓存。"""

    def __init__(self, index_path: Path = GALLERY_INDEX):
        self.index_path = Path(index_path)
        self._works: list[Work] = []
        self._stamp: tuple[float, int] | None = None
        self._saved_at = ""

    @property
    def saved_at(self) -> str:
        return self._saved_at

    def load(self, force: bool = False) -> list[Work]:
        try:
            stat = self.index_path.stat()
        except OSError as exc:
            raise FileNotFoundError("未找到图库索引：%s" % self.index_path) from exc
        stamp = (stat.st_mtime, stat.st_size)
        if not force and self._stamp == stamp and self._works:
            return self._works
        try:
            data = json.loads(self.index_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise ValueError("图库索引读取失败：%s" % exc) from exc
        if not isinstance(data, dict) or not isinstance(data.get("works"), list):
            raise ValueError("图库索引格式不正确，请在图库中重新扫描")
        favorites_raw = data.get("favorites") if isinstance(data.get("favorites"), dict) else {}
        favorites = {_normalized_rel(rel) for rel in favorites_raw}
        works: list[Work] = []
        for item in data["works"]:
            work = self._parse_work(item, favorites)
            if work is not None:
                works.append(work)
        self._works = works
        self._stamp = stamp
        self._saved_at = str(data.get("saved_at") or "")
        return self._works

    @staticmethod
    def _parse_work(item, favorites: set[str]) -> Work | None:
        if not isinstance(item, dict):
            return None
        folder_text = str(item.get("folder") or "").strip()
        if not folder_text:
            return None
        media: list[MediaItem] = []
        for entry in item.get("media") or []:
            parsed = MediaItem.from_dict(entry)
            if parsed and Path(parsed.name).suffix.lower() in IMAGE_SUFFIXES | {".mp4"}:
                media.append(parsed)
        if not media:
            return None
        work_id = str(item.get("work_id") or "").strip()
        rel = str(item.get("rel") or "")
        key = "id:%s" % work_id if work_id else "dir:%s" % folder_text.casefold()
        tags = [str(tag) for tag in item.get("tags") or [] if str(tag).strip()]
        return Work(
            key=key,
            folder=Path(folder_text),
            root=Path(str(item.get("root") or "")),
            rel=rel,
            title=str(item.get("title") or folder_text).strip(),
            author=str(item.get("author") or "").strip(),
            author_id=str(item.get("author_id") or "").strip(),
            date=str(item.get("date") or "").strip(),
            tags=tags,
            work_id=work_id,
            media=media,
            favorite=_normalized_rel(rel) in favorites,
        )


def candidates(
    works: list[Work],
    blocked_tags=None,
    exclude_favorites: bool = True,
) -> list[Work]:
    blocked = normalize_blocked(blocked_tags)
    result: list[Work] = []
    for work in works:
        if not work.media:
            continue
        if exclude_favorites and work.favorite:
            continue
        if is_blocked(work, blocked):
            continue
        result.append(work)
    return result
