"""作品元数据扫描、标签筛选与下载任务。"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
import zipfile
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from pixiv_api import PixivClient, PixivError, PixivRateLimitError

INVALID_CHARS = re.compile(r'[\\/:*?"<>|\x00-\x1f]')
RESERVED_NAMES = (
    {"CON", "PRN", "AUX", "NUL"}
    | {"COM%d" % index for index in range(1, 10)}
    | {"LPT%d" % index for index in range(1, 10)}
)
MARKER_NAME = ".pixiv.json"
IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png", ".gif", ".webp"}
CACHE_VERSION = 1
CACHE_DIR = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / "PixivSaver" / "cache"
WORK_DOWNLOAD_ATTEMPTS = 3


class TaskCancelled(Exception):
    """任务被用户停止或取消。"""


def extract_user_id(text: str) -> str:
    """从主页链接或纯数字中取出作者 ID。"""
    text = (text or "").strip()
    match = re.search(r"/users/(\d+)", text) or re.search(r"(\d+)", text)
    if not match:
        raise ValueError("作者 ID 应为数字，或作者主页链接")
    return match.group(1)


def read_author_lines(path: str | Path) -> list[str]:
    """读取作者列表 TXT，兼容 UTF-8 / GBK，忽略空行和注释。"""
    file_path = Path(path)
    text = None
    for encoding in ("utf-8-sig", "utf-8", "gbk"):
        try:
            text = file_path.read_text(encoding=encoding)
            break
        except UnicodeDecodeError:
            continue
        except OSError:
            return []
    if text is None:
        try:
            text = file_path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            return []
    lines: list[str] = []
    for raw in text.splitlines():
        line = raw.strip().lstrip("\ufeff").strip()
        if not line or line.startswith(("#", "//", ";")):
            continue
        lines.append(line)
    return lines


def safe_name(text: str, limit: int = 70) -> str:
    name = INVALID_CHARS.sub("_", text or "").replace("\ufeff", "")
    name = re.sub(r"\s+", " ", name).strip(" .")
    if len(name) > limit:
        name = name[:limit].rstrip(" .")
    if not name:
        name = "无标题"
    if name.upper() in RESERVED_NAMES or name.split(".")[0].upper() in RESERVED_NAMES:
        name = "_" + name
    return name


def read_marker(folder: Path) -> dict:
    try:
        data = json.loads((folder / MARKER_NAME).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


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


def image_suffix(url: str) -> str:
    suffix = Path(urllib.parse.urlparse(url).path).suffix.lower()
    return suffix if suffix in IMAGE_SUFFIXES else ".jpg"


def ugoira_to_mp4(zip_path: Path, out_path: Path, frames: list[dict], ffmpeg: str) -> None:
    """按 ugoira 原始帧间隔把帧序列合成 MP4。"""
    delays_ms: dict[str, int] = {}
    for frame in frames:
        try:
            delays_ms[Path(str(frame.get("file", ""))).name] = max(0, int(frame.get("delay", 60)))
        except (TypeError, ValueError):
            continue
    with tempfile.TemporaryDirectory(prefix="pixiv_ugoira_") as tmp:
        tmpdir = Path(tmp)
        with zipfile.ZipFile(zip_path) as archive:
            archive.extractall(tmpdir)
        images = sorted((path for path in tmpdir.rglob("*") if path.is_file()), key=lambda path: path.name)
        if not images:
            raise PixivError("动图压缩包为空")

        values = [delays_ms.get(image.name, 60) for image in images]
        frame_rate = 100
        for candidate in (10, 20, 25, 40, 50, 100):
            if all(value * candidate % 1000 == 0 for value in values):
                frame_rate = candidate
                break
        lines: list[str] = []
        for image, delay in zip(images, values):
            relative = image.relative_to(tmpdir).as_posix()
            repeats = max(1, round(delay * frame_rate / 1000))
            lines.extend(["file '%s'" % relative] * repeats)
        (tmpdir / "list.txt").write_text("\n".join(lines), encoding="utf-8")

        output = tmpdir / "out.mp4"
        args = [
            ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
            "-f", "concat", "-safe", "0", "-r", str(frame_rate), "-i", "list.txt",
            "-vf", "scale=trunc(iw/2)*2:trunc(ih/2)*2",
            "-pix_fmt", "yuv420p", "-an", "-r", str(frame_rate), str(output),
        ]
        creation = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
        result = subprocess.run(
            args, cwd=tmpdir, capture_output=True, text=True, encoding="utf-8", errors="replace",
            creationflags=creation,
        )
        if result.returncode != 0 or not output.is_file():
            raise PixivError("ffmpeg 合成失败：%s" % (result.stderr.strip()[-300:] or "未知错误"))
        out_path.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(output), str(out_path))


def _detail_tags(detail: dict) -> list[str]:
    tags = detail.get("tags")
    if isinstance(tags, dict):
        tags = tags.get("tags") or []
    result: list[str] = []
    for item in tags or []:
        value = item.get("tag") if isinstance(item, dict) else item
        if value:
            result.append(str(value))
    return result


# ---------------------------------------------------------------- 元数据缓存


def author_cache_path(author_id: str) -> Path:
    return CACHE_DIR / ("author_%s.json" % author_id)


def read_author_cache(author_id: str) -> dict:
    path = author_cache_path(author_id)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict) or int(data.get("version") or 0) != CACHE_VERSION:
        return {}
    works = data.get("works")
    if not isinstance(works, dict):
        return {}
    return data


def clear_author_caches() -> int:
    """删除全部作者的扫描缓存，返回删除的文件数。"""
    if not CACHE_DIR.is_dir():
        return 0
    removed = 0
    for path in CACHE_DIR.glob("author_*.json"):
        try:
            path.unlink()
            removed += 1
        except OSError:
            continue
    return removed


def _cache_entry(detail: dict, work_id: str) -> dict:
    return {
        "id": str(work_id),
        "title": str(detail.get("title") or ""),
        "createDate": str(detail.get("createDate") or ""),
        "illustType": int(detail.get("illustType") or 0),
        "xRestrict": int(detail.get("xRestrict") or 0),
        "pageCount": max(1, int(detail.get("pageCount") or 1)),
        "tags": _detail_tags(detail),
        "urls": {"original": str((detail.get("urls") or {}).get("original") or "")},
        "userName": str(detail.get("userName") or ""),
    }


def write_author_cache(author_id: str, author_name: str, works: dict[str, dict]) -> None:
    try:
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        payload = {
            "version": CACHE_VERSION,
            "author_id": str(author_id),
            "author_name": str(author_name or ""),
            "scanned_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            "works": works,
        }
        path = author_cache_path(author_id)
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, path)
    except OSError:
        pass


class TaskRunner:
    """单个作者的完整流程：读列表 → 读全部详情/标签 → 选标签 → 下载。"""

    def __init__(
        self,
        client: PixivClient,
        author_id: str,
        root_dir: str | Path,
        include_r18: bool,
        tag_selector,
        on_log,
        on_progress,
        on_stats,
        on_author,
        stop_event: threading.Event,
        page_workers: int = 3,
        work_workers: int = 2,
        use_cache: bool = True,
        force_full: bool = False,
        pause_event: threading.Event | None = None,
        on_author_dir=None,
        on_failure=None,
    ):
        self.client = client
        self.author_id = str(author_id)
        self.root_dir = Path(root_dir)
        self.include_r18 = include_r18
        self.tag_selector = tag_selector
        self.on_log = on_log
        self.on_progress = on_progress
        self.on_stats = on_stats
        self.on_author = on_author
        self.stop_event = stop_event
        self.pause_event = pause_event
        self.on_author_dir = on_author_dir
        self.on_failure = on_failure
        self.page_workers = max(1, int(page_workers))
        self.work_workers = max(1, int(work_workers))
        self.use_cache = bool(use_cache)
        self.force_full = bool(force_full)
        self.stats = {
            "saved": 0,
            "images": 0,
            "skipped": 0,
            "tag_skipped": 0,
            "r18": 0,
            "failed": 0,
        }
        self._stats_lock = threading.Lock()
        self._progress_lock = threading.Lock()
        self._completed = 0
        self.disabled_tags: set[str] = set()
        self.author_dir = self.root_dir
        self._ffmpeg = find_ffmpeg()
        self._download_gate = threading.Semaphore(self.page_workers * self.work_workers)

    # ---------- 回调 ----------

    def log(self, message: str) -> None:
        self.on_log(message)

    def progress(self, done: int, total: int, text: str) -> None:
        self.on_progress(done, total, text)

    def emit_stats(self) -> None:
        with self._stats_lock:
            snapshot = dict(self.stats)
        self.on_stats(snapshot)

    def bump(self, key: str, amount: int = 1) -> None:
        with self._stats_lock:
            self.stats[key] = self.stats.get(key, 0) + amount
            snapshot = dict(self.stats)
        self.on_stats(snapshot)

    def tick(self, index: int, total: int, title: str = "") -> None:
        text = "下载作品 %d/%d" % (index, total)
        if title:
            text += "：《%s》" % title
        self.progress(index, total, text)

    def advance_progress(self, total: int, title: str = "") -> None:
        with self._progress_lock:
            self._completed += 1
            done = self._completed
        self.tick(done, total, title)

    def check_stop(self) -> None:
        if self.stop_event.is_set():
            raise TaskCancelled()
        while self.pause_event is not None and not self.pause_event.is_set():
            if self.stop_event.is_set():
                raise TaskCancelled()
            time.sleep(0.15)

    def _wait_retry(self, seconds: float) -> None:
        """可被停止/暂停打断的重试等待。"""
        deadline = time.monotonic() + max(0.0, float(seconds))
        while time.monotonic() < deadline:
            self.check_stop()
            time.sleep(0.1)

    def _report_failure(self, work_id: str, title: str, error) -> None:
        if self.on_failure is None:
            return
        try:
            self.on_failure(str(work_id or ""), str(title or ""), str(error or ""))
        except Exception:
            pass

    # ---------- 主流程 ----------

    @staticmethod
    def _detail_complete(detail: dict) -> bool:
        return (
            isinstance(detail, dict)
            and "title" in detail
            and "createDate" in detail
            and "tags" in detail
            and "pageCount" in detail
            and "illustType" in detail
        )

    def _normalize_detail(self, detail: dict, work_id: str) -> dict:
        normalized = dict(detail)
        normalized["id"] = str(work_id)
        normalized["title"] = str(detail.get("title") or "无标题")
        normalized["createDate"] = str(detail.get("createDate") or "")
        normalized["illustType"] = int(detail.get("illustType") or 0)
        normalized["xRestrict"] = int(detail.get("xRestrict") or 0)
        normalized["pageCount"] = max(1, int(detail.get("pageCount") or 1))
        urls = detail.get("urls")
        normalized["urls"] = dict(urls) if isinstance(urls, dict) else {}
        normalized["tags"] = _detail_tags(detail)
        return normalized

    def _fetch_details(self, work_ids: list[str], cached_count: int, total_ids: int):
        """优先批量读取详情，缺失或不完整的作品再逐个补齐。"""
        fetched: dict[str, dict] = {}
        metadata_failed = 0
        pending_ids: list[str] = []
        batch_size = 40
        for start in range(0, len(work_ids), batch_size):
            self.check_stop()
            chunk = work_ids[start:start + batch_size]
            try:
                body = self.client.user_illusts_batch(self.author_id, chunk, batch_size)
            except PixivRateLimitError:
                raise
            except PixivError as exc:
                self.log("批量读取失败，改为逐个读取：%s" % exc)
                pending_ids = work_ids[start:]
                break
            for work_id in chunk:
                detail = body.get(work_id)
                if detail and self._detail_complete(detail):
                    fetched[work_id] = self._normalize_detail(detail, work_id)
                else:
                    pending_ids.append(work_id)
            done = cached_count + min(start + len(chunk), len(work_ids))
            if total_ids:
                self.progress(done, total_ids, "读取作品信息 %d/%d" % (done, total_ids))
        for index, work_id in enumerate(pending_ids, 1):
            self.check_stop()
            try:
                detail = self.client.illust_detail(work_id)
            except PixivRateLimitError:
                raise
            except PixivError as exc:
                metadata_failed += 1
                self.log("作品 %s 信息读取失败，已跳过：%s" % (work_id, exc))
                self._report_failure(work_id, "", exc)
                continue
            if detail:
                fetched[work_id] = self._normalize_detail(detail, work_id)
            if index % 3 == 0 or index == len(pending_ids):
                done = min(total_ids, cached_count + len(fetched))
                if total_ids:
                    self.progress(done, total_ids, "读取作品信息 %d/%d" % (done, total_ids))
        return fetched, metadata_failed

    def run(self) -> None:
        self.log("正在读取作者 %s 的作品列表…" % self.author_id)
        work_ids = self.client.user_work_ids(self.author_id)
        if not work_ids:
            raise PixivError("该作者没有公开的插画或漫画作品")

        total_ids = len(work_ids)
        cache = (
            read_author_cache(self.author_id)
            if self.use_cache and not self.force_full
            else {}
        )
        id_set = set(work_ids)
        cached_works: dict[str, dict] = {}
        if cache:
            cached_works = {
                work_id: entry
                for work_id, entry in (cache.get("works") or {}).items()
                if work_id in id_set and isinstance(entry, dict)
            }
            if cached_works:
                self.log("本地缓存命中 %d 个作品，跳过重复扫描。" % len(cached_works))
        missing = [work_id for work_id in work_ids if work_id not in cached_works]
        details_map: dict[str, dict] = dict(cached_works)
        metadata_failed = 0
        if missing:
            self.log("需要读取 %d 个作品信息…" % len(missing))
            fetched, metadata_failed = self._fetch_details(
                missing, len(cached_works), total_ids
            )
            details_map.update(fetched)

        details: list[tuple[str, dict]] = [
            (work_id, self._normalize_detail(details_map[work_id], work_id))
            for work_id in work_ids
            if work_id in details_map
        ]
        if not details:
            raise PixivError("所有作品信息都读取失败，请检查 Cookie 或稍后重试")

        author_name = str(
            next(
                (detail.get("userName") for _, detail in details if detail.get("userName")),
                "",
            )
            or (cache.get("author_name") if cache else "")
            or self.author_id
        )
        if self.use_cache:
            cache_entries = {
                work_id: _cache_entry(detail, work_id) for work_id, detail in details
            }
            write_author_cache(self.author_id, author_name, cache_entries)

        with self._stats_lock:
            self.stats["failed"] = metadata_failed
            snapshot = dict(self.stats)
        self.on_stats(snapshot)
        self.on_author(author_name)
        total = len(details)
        self.log("作者：%s（ID %s），共 %d 个作品。" % (author_name, self.author_id, total))
        if metadata_failed:
            self.log("有 %d 个作品信息读取失败，本次不会下载它们。" % metadata_failed)

        tag_counter: Counter = Counter()
        for _, detail in details:
            for tag in _detail_tags(detail):
                tag_counter[tag] += 1

        if tag_counter:
            ordered = dict(sorted(tag_counter.items(), key=lambda item: (-item[1], item[0])))
            self.log("共发现 %d 个 tag，等待选择…" % len(ordered))
            selected = self.tag_selector(author_name, ordered, total)
            if selected is None:
                raise TaskCancelled()
            self.disabled_tags = set(tag_counter) - set(selected)
            self.log("已禁用 %d 个 tag。" % len(self.disabled_tags))
        else:
            self.log("该作者的作品没有 tag，将下载全部作品。")

        self.author_dir = self._resolve_author_dir(author_name)
        self.author_dir.mkdir(parents=True, exist_ok=True)
        if self.on_author_dir is not None:
            self.on_author_dir(str(self.author_dir))
        self.log("保存位置：%s" % self.author_dir)
        if self._ffmpeg is None:
            self.log("警告：未找到 ffmpeg，动图作品将无法合成 MP4。")

        self.progress(0, total, "准备下载")
        self.emit_stats()
        jobs: list[tuple[str, dict, Path, str]] = []
        used_folders: set[str] = set()
        for work_id, detail in details:
            self.check_stop()
            title = str(detail.get("title") or "无标题")
            if int(detail.get("xRestrict") or 0) >= 1 and not self.include_r18:
                self.bump("r18")
                self.log("跳过（R-18）：《%s》（ID %s）" % (title, work_id))
                self.advance_progress(total, title)
                continue
            tags = _detail_tags(detail)
            if self.disabled_tags and self.disabled_tags.intersection(tags):
                self.bump("tag_skipped")
                self.log("跳过（Tag 禁用）：《%s》（ID %s）" % (title, work_id))
                self.advance_progress(total, title)
                continue

            date = str(detail.get("createDate") or "")[:10] or time.strftime("%Y-%m-%d")
            folder = self._work_folder(title, date, work_id)
            key = os.path.normcase(os.path.abspath(folder))
            if key in used_folders:
                folder = folder.with_name("%s-%s" % (folder.name, work_id))
                key = os.path.normcase(os.path.abspath(folder))
            used_folders.add(key)
            if folder.exists() and str(read_marker(folder).get("id") or "") == work_id:
                self.bump("skipped")
                self.log("跳过（已存在）：《%s》（ID %s）" % (title, work_id))
                self.advance_progress(total, title)
                continue
            jobs.append((work_id, detail, folder, title))

        if jobs:
            with ThreadPoolExecutor(max_workers=self.work_workers) as pool:
                futures = {
                    pool.submit(self._download_work, work_id, detail, folder, title): (
                        work_id,
                        title,
                    )
                    for work_id, detail, folder, title in jobs
                }
                try:
                    for future in as_completed(futures):
                        work_id, title = futures[future]
                        self.check_stop()
                        try:
                            pages = future.result()
                        except TaskCancelled:
                            raise
                        except PixivRateLimitError:
                            self.stop_event.set()
                            for pending in futures:
                                pending.cancel()
                            raise
                        except (PixivError, OSError) as exc:
                            self.bump("failed")
                            self.log("《%s》下载失败（已自动重试）：%s" % (title, exc))
                            self._report_failure(work_id, title, exc)
                        else:
                            self.bump("saved")
                            self.bump("images", pages)
                            self.log("《%s》%d 张" % (title, pages))
                        self.advance_progress(total, title)
                except TaskCancelled:
                    if not self.stop_event.is_set():
                        self.stop_event.set()
                    raise

        with self._stats_lock:
            stats = dict(self.stats)
        self.log(
            "任务结束：保存 %d 个作品、%d 张图片；已存在跳过 %d 个，tag 跳过 %d 个，"
            "R-18 跳过 %d 个，失败 %d 个%s。"
            % (
                stats["saved"], stats["images"], stats["skipped"],
                stats["tag_skipped"], stats["r18"], stats["failed"],
                "（可在任务详情查看下载失败列表）" if stats["failed"] else "",
            )
        )

    def _download_work(self, work_id: str, detail: dict, folder: Path, title: str) -> int:
        last_error: Exception | None = None
        for attempt in range(1, WORK_DOWNLOAD_ATTEMPTS + 1):
            self.check_stop()
            try:
                return self._download_work_once(work_id, detail, folder, title)
            except PixivRateLimitError:
                raise
            except (PixivError, OSError) as exc:
                last_error = exc
                if isinstance(exc, PixivError) and not exc.retryable:
                    break
                if attempt >= WORK_DOWNLOAD_ATTEMPTS:
                    break
                delay = min(15, 3 * attempt)
                self.log(
                    "《%s》下载失败，%d 秒后自动重试（%d/%d）：%s"
                    % (title, delay, attempt, WORK_DOWNLOAD_ATTEMPTS - 1, exc)
                )
                self._wait_retry(delay)
        raise last_error or PixivError("下载失败")

    def _download_work_once(
        self, work_id: str, detail: dict, folder: Path, title: str
    ) -> int:
        self.check_stop()
        if int(detail.get("illustType") or 0) == 2:
            self._save_ugoira(folder, work_id)
            pages = 1
        else:
            detail = self._ensure_download_urls(detail, work_id)
            pages = self._save_pages(folder, detail, work_id)
        self.check_stop()
        self._write_marker(folder, work_id, detail, pages)
        return pages

    def _ensure_download_urls(self, detail: dict, work_id: str) -> dict:
        page_count = max(1, int(detail.get("pageCount") or 1))
        original = str((detail.get("urls") or {}).get("original") or "")
        if page_count == 1 and not original:
            pages = self.client.illust_pages(work_id)
            if pages:
                original = str((pages[0].get("urls") or {}).get("original") or "")
                if original:
                    updated = dict(detail)
                    updated["urls"] = dict(detail.get("urls") or {})
                    updated["urls"]["original"] = original
                    return updated
        return detail

    # ---------- 目录与文件 ----------

    def _resolve_author_dir(self, author_name: str) -> Path:
        if self.root_dir.name.endswith("-%s" % self.author_id):
            return self.root_dir
        return self.root_dir / ("%s-%s" % (safe_name(author_name, 60), self.author_id))

    def _work_folder(self, title: str, date: str, work_id: str) -> Path:
        name = "%s-%s" % (date, safe_name(title))
        candidate = self.author_dir / name
        if len(str(candidate)) > 235:
            overflow = len(str(candidate)) - 235
            name = "%s-%s" % (date, safe_name(title, max(12, 70 - overflow)))
            candidate = self.author_dir / name
        if candidate.exists():
            marker_id = str(read_marker(candidate).get("id") or "")
            if marker_id and marker_id != str(work_id):
                candidate = candidate.with_name("%s-%s" % (name, work_id))
        return candidate

    def _save_pages(self, folder: Path, detail: dict, work_id: str) -> int:
        page_count = max(1, int(detail.get("pageCount") or 1))
        original = str((detail.get("urls") or {}).get("original") or "")
        if page_count == 1 and original:
            urls = [original]
        else:
            urls = [
                str((page.get("urls") or {}).get("original") or "")
                for page in self.client.illust_pages(work_id)
            ]
        urls = [url for url in urls if url]
        if not urls:
            raise PixivError("没有取到原图地址")

        folder.mkdir(parents=True, exist_ok=True)
        pending: list[tuple[str, Path]] = []
        for index, url in enumerate(urls):
            dest = folder / ("P%d%s" % (index, image_suffix(url)))
            if dest.exists() and dest.stat().st_size > 0:
                continue
            pending.append((url, dest))
        if not pending:
            return len(urls)

        errors: list[Exception] = []
        with ThreadPoolExecutor(max_workers=self.page_workers) as pool:
            futures = [pool.submit(self._download, url, dest) for url, dest in pending]
            for future in as_completed(futures):
                try:
                    future.result()
                except Exception as exc:
                    errors.append(exc)
        self.check_stop()
        if errors:
            retryable = all(
                not isinstance(exc, PixivError) or exc.retryable for exc in errors
            )
            raise PixivError("部分图片下载失败：%s" % errors[0], retryable=retryable)
        return len(urls)

    def _save_ugoira(self, folder: Path, work_id: str) -> None:
        folder.mkdir(parents=True, exist_ok=True)
        output = folder / "ugoira.mp4"
        if output.exists() and output.stat().st_size > 0:
            return
        if self._ffmpeg is None:
            raise PixivError("未找到 ffmpeg，无法合成动图 MP4", retryable=False)
        meta = self.client.ugoira_meta(work_id)
        zip_url = str(meta.get("originalSrc") or meta.get("src") or "")
        if not zip_url:
            raise PixivError("未取到动图下载地址")
        with tempfile.TemporaryDirectory(prefix="pixiv_zip_") as tmp:
            zip_path = Path(tmp) / "ugoira.zip"
            self._download(zip_url, zip_path)
            self.check_stop()
            ugoira_to_mp4(zip_path, output, meta.get("frames") or [], self._ffmpeg)

    def _download(self, url: str, dest: Path) -> int:
        with self._download_gate:
            return self.client.download(url, dest, self.stop_event)

    def _write_marker(self, folder: Path, work_id: str, detail: dict, pages: int) -> None:
        tags = _detail_tags(detail)
        marker = {
            "id": work_id,
            "title": detail.get("title") or "",
            "date": str(detail.get("createDate") or "")[:10],
            "url": "https://www.pixiv.net/artworks/%s" % work_id,
            "type": int(detail.get("illustType") or 0),
            "pages": pages,
            "tags": tags,
            "saved_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        }
        (folder / MARKER_NAME).write_text(
            json.dumps(marker, ensure_ascii=False, indent=2), encoding="utf-8"
        )
