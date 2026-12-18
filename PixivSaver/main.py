"""Pixiv 作者作品下载器：云盘式 PySide6 界面。"""

from __future__ import annotations

import json
import os
import queue
import re
import shutil
import sys
import threading
import time
import traceback
import webbrowser
from dataclasses import dataclass, field
from pathlib import Path

from PySide6.QtCore import QEvent, QPoint, QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices, QFont, QPainter, QPalette, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QAbstractItemView,
    QAbstractSpinBox,
    QButtonGroup,
    QCheckBox,
    QDialog,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSpinBox,
    QSplitter,
    QStackedWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from downloader import (
    TaskCancelled,
    TaskRunner,
    clear_author_caches,
    extract_user_id,
    read_author_lines,
)
from pixiv_api import ByteCounter, PixivClient, PixivError, PixivRateLimitError

FONT = "Microsoft YaHei UI"
APP_NAME = "PixivSaver"
APP_VERSION = "1.0.1"
CONFIG_DIR = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / APP_NAME
CONFIG_FILE = CONFIG_DIR / "config.json"
TASKS_FILE = CONFIG_DIR / "tasks.json"
AUTHORS_FILE = CONFIG_DIR / "authors.json"
AUTHORS_VERSION = 1

DEFAULT_CONFIG = {
    "root_dir": str(Path.home() / "Pixiv"),
    "cookie": "",
    "proxy": "",
    "include_r18": True,
    "use_scan_cache": True,
    "work_workers": 2,
    "page_workers": 3,
    "skip_tag_confirm": False,
}

ACTIVE_STATUSES = {
    "排队中",
    "读取作品列表",
    "扫描作品",
    "等待选择 Tag",
    "下载中",
    "已暂停",
    "停止中",
}
TERMINAL_STATUSES = {"已完成", "失败", "已停止", "已取消"}

STYLE = """
QMainWindow, QWidget#Root { background: #f2f4f7; }
QDialog { background: #f2f4f7; }
QFrame#Sidebar { background: #ffffff; border-right: 1px solid #e7ebf1; }
QLabel { color: #1f2329; }
QLabel#Brand { color: #1f2329; font-size: 15pt; font-weight: 700; }
QLabel#Muted { color: #6b7280; }
QLabel#SectionTitle { color: #1f2329; font-size: 17pt; font-weight: 700; }
QLabel#SectionSub { color: #6b7280; font-size: 9pt; }
QPushButton {
    background: #ffffff; border: 1px solid #dde1e6; border-radius: 6px;
    padding: 6px 14px; color: #1f2329;
}
QPushButton:hover { background: #f6f8fa; }
QPushButton:pressed { background: #ffffff; }
QPushButton:disabled { color: #9aa2ad; background: #f6f7f9; }
QPushButton#Primary { background: #2f6bff; color: #ffffff; border: none; }
QPushButton#Primary:hover { background: #2a60e6; }
QPushButton#Nav {
    text-align: left; border: none; background: transparent; color: #3a4048;
    padding: 9px 14px; border-radius: 7px; font-size: 10pt;
}
QPushButton#Nav:hover { background: #f2f5fa; }
QPushButton#Nav:checked { background: #e8efff; color: #2f6bff; font-weight: 600; }
QToolButton#RowAction {
    background: transparent; border: none; color: #5b6472;
    padding: 3px 7px; border-radius: 5px; font-size: 8pt;
}
QToolButton#RowAction:hover { background: #eef2f8; color: #2f6bff; }
QFrame#TaskRow { background: #ffffff; border: 1px solid #e6eaf0; border-radius: 10px; }
QFrame#TaskRow:hover { background: #fbfcfe; border-color: #d5dde8; }
QFrame#TaskRow[selected="true"] { border: 1px solid #2f6bff; background: #f7f9ff; }
QFrame#Card { background: #ffffff; border: 1px solid #e6eaf0; border-radius: 10px; }
QProgressBar { border: none; background: #eef1f5; border-radius: 3px; text-align: center; color: transparent; }
QProgressBar::chunk { background: #2f6bff; border-radius: 3px; }
QLineEdit, QPlainTextEdit, QSpinBox {
    background: #ffffff; color: #1f2329; border: 1px solid #dde1e6;
    border-radius: 6px; padding: 5px 8px;
}
QCheckBox { color: #1f2329; background: transparent; spacing: 8px; }
QCheckBox::indicator {
    width: 16px; height: 16px; background: #ffffff;
    border: 1px solid #98a2b3; border-radius: 4px;
}
QCheckBox::indicator:hover { border-color: #2f6bff; }
QCheckBox::indicator:checked { background: #2f6bff; border: 1px solid #2f6bff; }
QListWidget::indicator {
    width: 16px; height: 16px; background: #ffffff;
    border: 1px solid #98a2b3; border-radius: 4px;
}
QListWidget::indicator:checked { background: #2f6bff; border: 1px solid #2f6bff; }
QToolButton#StepButton {
    background: #ffffff; color: #1f2329;
    border: 1px solid #98a2b3; border-radius: 6px;
    font-size: 16px; font-weight: 700; padding: 0px;
}
QToolButton#StepButton:hover {
    background: #e8efff; border-color: #2f6bff; color: #2f6bff;
}
QToolButton#StepButton:pressed { background: #d7e3ff; border-color: #2f6bff; }
QPlainTextEdit#Log { background: #fbfcfd; border: 1px solid #edf0f4; font-family: Consolas; font-size: 9pt; }
QListWidget { background: #ffffff; border: 1px solid #e6eaf0; border-radius: 8px; }
QListWidget::item { color: #1f2329; padding: 4px 6px; border-radius: 4px; }
QListWidget::item:hover { background: #f2f5fa; color: #1f2329; }
QListWidget::item:selected { background: #e8efff; color: #1f2329; }
QTableWidget, QTreeWidget { color: #1f2329; }
QTableWidget::item, QTreeWidget::item { color: #1f2329; }
QHeaderView::section {
    background: #f7f9fc; color: #4b5563; border: none;
    border-bottom: 1px solid #e6eaf0; padding: 6px 8px; font-weight: 600;
}
QScrollArea { border: none; background: transparent; }
QScrollArea > QWidget > QWidget { background: transparent; }
QStackedWidget { background: transparent; }
QSplitter { background: transparent; }
QScrollBar:vertical { background: transparent; width: 10px; margin: 2px; }
QScrollBar::handle:vertical { background: #c7ced8; border-radius: 4px; min-height: 30px; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
QSplitter::handle { background: #e7ebf1; width: 6px; }
QStatusBar { background: #ffffff; border-top: 1px solid #e6eaf0; }
QStatusBar QLabel { color: #6b7280; font-size: 9pt; }
"""


# ---------------------------------------------------------------- 配置与任务模型


def load_config() -> dict:
    data = dict(DEFAULT_CONFIG)
    try:
        raw = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return data
    if not isinstance(raw, dict):
        return data
    for key, default in DEFAULT_CONFIG.items():
        value = raw.get(key, default)
        if isinstance(default, bool):
            data[key] = bool(value)
        elif isinstance(default, int):
            try:
                data[key] = int(value)
            except (TypeError, ValueError):
                data[key] = default
        else:
            data[key] = str(value or default)
    data["work_workers"] = max(1, min(3, int(data["work_workers"])))
    data["page_workers"] = max(1, min(4, int(data["page_workers"])))
    return data


def save_config(data: dict) -> None:
    try:
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        CONFIG_FILE.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    except OSError:
        pass


@dataclass
class DownloadTask:
    task_id: int
    raw_input: str
    author_id: str
    settings: dict
    author_name: str = ""
    status: str = "排队中"
    done: int = 0
    total: int = 0
    phase_text: str = ""
    stats: dict = field(default_factory=lambda: {
        "saved": 0, "images": 0, "skipped": 0, "tag_skipped": 0, "r18": 0, "failed": 0,
    })
    log_lines: list[str] = field(default_factory=list)
    failures: list[dict] = field(default_factory=list)
    stop_event: threading.Event = field(default_factory=threading.Event)
    pause_event: threading.Event = field(default_factory=threading.Event)
    tag_event: threading.Event = field(default_factory=threading.Event)
    selected_tags: set | None = None
    tags_cancelled: bool = False
    removed: bool = False
    paused: bool = False
    in_queue: bool = False
    author_dir: str = ""
    created_at: float = field(default_factory=time.time)
    started_at: float = 0.0
    last_active_status: str = ""
    speed: float = 0.0
    eta_text: str = ""
    base_bytes: int = 0
    last_bytes: int = 0
    byte_counter: ByteCounter = field(default_factory=ByteCounter)

    def __post_init__(self) -> None:
        self.pause_event.set()

    def downloaded_bytes(self) -> int:
        return self.base_bytes + self.byte_counter.value()


def _task_default_stats() -> dict:
    return {"saved": 0, "images": 0, "skipped": 0, "tag_skipped": 0, "r18": 0, "failed": 0}


def load_tasks(config: dict) -> list[DownloadTask]:
    try:
        raw = json.loads(TASKS_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    if not isinstance(raw, list):
        return []
    tasks: list[DownloadTask] = []
    for entry in raw:
        if not isinstance(entry, dict):
            continue
        try:
            task_id = int(entry.get("id") or 0)
            author_id = str(entry.get("author_id") or "")
        except (TypeError, ValueError):
            continue
        if not task_id or not author_id:
            continue
        settings = dict(entry.get("settings") or {})
        settings["cookie"] = config.get("cookie", "")
        settings["proxy"] = config.get("proxy", "")
        if not settings.get("root_dir"):
            settings["root_dir"] = config.get("root_dir", "")
        settings.setdefault("include_r18", config.get("include_r18", True))
        settings.setdefault("use_cache", config.get("use_scan_cache", True))
        settings.setdefault("work_workers", config.get("work_workers", 2))
        settings.setdefault("page_workers", config.get("page_workers", 3))
        settings.setdefault("skip_tag_confirm", config.get("skip_tag_confirm", False))
        status = str(entry.get("status") or "已暂停")
        paused = False
        if status in ACTIVE_STATUSES or status == "停止中":
            status = "已暂停"
            paused = True
        task = DownloadTask(
            task_id=task_id,
            raw_input=str(entry.get("raw_input") or ""),
            author_id=author_id,
            settings=settings,
            author_name=str(entry.get("author_name") or ""),
            status=status,
            done=int(entry.get("done") or 0),
            total=int(entry.get("total") or 0),
            phase_text=str(entry.get("phase_text") or ""),
            stats={**_task_default_stats(), **(entry.get("stats") or {})},
            log_lines=[str(line) for line in (entry.get("log_lines") or [])][-400:],
            failures=[
                failure
                for failure in (entry.get("failures") or [])
                if isinstance(failure, dict)
            ][-500:],
            paused=paused,
            author_dir=str(entry.get("author_dir") or ""),
            created_at=float(entry.get("created_at") or time.time()),
            base_bytes=int(entry.get("bytes_done") or 0),
        )
        if paused:
            task.pause_event.clear()
        task.last_bytes = task.base_bytes
        tasks.append(task)
    return tasks


def save_tasks(tasks: list[DownloadTask]) -> None:
    payload = []
    for task in tasks:
        if task.removed:
            continue
        settings = dict(task.settings)
        settings.pop("cookie", None)
        settings.pop("proxy", None)
        status = task.status
        if status in ACTIVE_STATUSES or status == "停止中":
            status = "已暂停"
        payload.append({
            "id": task.task_id,
            "raw_input": task.raw_input,
            "author_id": task.author_id,
            "author_name": task.author_name,
            "settings": settings,
            "status": status,
            "done": task.done,
            "total": task.total,
            "phase_text": task.phase_text,
            "stats": dict(task.stats),
            "log_lines": task.log_lines[-400:],
            "failures": task.failures[-500:],
            "author_dir": task.author_dir,
            "created_at": task.created_at,
            "bytes_done": task.downloaded_bytes(),
        })
    try:
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        TASKS_FILE.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    except OSError:
        pass


# ---------------------------------------------------------------- 追更作者记录


def load_author_records() -> dict[str, dict]:
    try:
        data = json.loads(AUTHORS_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict) or not isinstance(data.get("authors"), dict):
        return {}
    records: dict[str, dict] = {}
    for author_id, entry in data["authors"].items():
        text = str(author_id or "").strip()
        if not text or not isinstance(entry, dict):
            continue
        records[text] = {
            "name": str(entry.get("name") or ""),
            "date": str(entry.get("date") or ""),
        }
    return records


def save_author_records(records: dict[str, dict]) -> None:
    try:
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        payload = {"version": AUTHORS_VERSION, "authors": records}
        tmp = AUTHORS_FILE.with_name(AUTHORS_FILE.name + ".tmp")
        tmp.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        os.replace(tmp, AUTHORS_FILE)
    except OSError:
        pass


# ---------------------------------------------------------------- 输入解析


def expand_author_inputs(lines: list[str]) -> list[str]:
    expanded: list[str] = []
    for line in lines:
        text = line.strip().strip('"').strip("'")
        if not text:
            continue
        if text.lower().endswith(".txt"):
            path = Path(text)
            if not path.is_file():
                continue
            expanded.extend(read_author_lines(path))
            continue
        expanded.append(text)
    result: list[str] = []
    for line in expanded:
        line = line.strip()
        if not line or line.startswith(("#", "//", ";")):
            continue
        # 「作者名 | 主页链接」这类行优先按链接解析，忽略名称部分
        url_ids = re.findall(r"pixiv\.net/users/(\d+)", line, flags=re.IGNORECASE)
        if url_ids:
            result.extend(url_ids)
            continue
        for token in re.split(r"[,\s，;；]+", line):
            token = token.strip().strip('"').strip("'")
            if token:
                result.append(token)
    return result


# ---------------------------------------------------------------- 任务线程


class TaskManager:
    """单线程串行处理作者任务，支持暂停、继续与停止。"""

    def __init__(self, ui_queue: queue.Queue):
        self.ui_queue = ui_queue
        self.queue: queue.Queue = queue.Queue()
        self.closing = False
        self.thread = threading.Thread(target=self._loop, daemon=True)
        self.thread.start()

    def add(self, task: DownloadTask) -> None:
        self.queue.put(task)

    def stop_all(self) -> None:
        self.closing = True
        self.queue.put(None)

    def _post(self, kind: str, *args) -> None:
        self.ui_queue.put((kind, args))

    def _loop(self) -> None:
        while not self.closing:
            task = self.queue.get()
            if task is None:
                break
            if task.removed or task.stop_event.is_set():
                self._post("done", task.task_id)
                continue
            while task.paused and not task.removed and not self.closing:
                time.sleep(0.2)
            if task.removed or task.stop_event.is_set():
                self._post("done", task.task_id)
                continue
            self._run(task)

    def _run(self, task: DownloadTask) -> None:
        settings = task.settings
        task.started_at = task.started_at or time.time()
        self._post("status", task.task_id, "读取作品列表")
        if not settings.get("cookie"):
            self._post("log", task.task_id, "未填写 Cookie：只能下载公开可见作品，R-18 会失败。")
        try:
            client = PixivClient(
                settings.get("cookie", ""),
                proxy=settings.get("proxy", ""),
                on_notice=lambda message: self._post("log", task.task_id, message),
                stop_event=task.stop_event,
                pause_event=task.pause_event,
                byte_counter=task.byte_counter,
            )
            runner = TaskRunner(
                client,
                task.author_id,
                settings["root_dir"],
                settings.get("include_r18", True),
                tag_selector=lambda author, tags, total: self._wait_tags(task, author, tags, total),
                on_log=lambda message: self._post("log", task.task_id, message),
                on_progress=lambda done, total, text: self._post("progress", task.task_id, done, total, text),
                on_stats=lambda stats: self._post("stats", task.task_id, dict(stats)),
                on_author=lambda name: self._post("author", task.task_id, name),
                stop_event=task.stop_event,
                pause_event=task.pause_event,
                page_workers=int(settings.get("page_workers", 3)),
                work_workers=int(settings.get("work_workers", 2)),
                use_cache=bool(settings.get("use_cache", True)),
                force_full=bool(settings.get("force_full", False)),
                on_author_dir=lambda path: self._post("author_dir", task.task_id, path),
                on_failure=lambda work_id, title, reason: self._post(
                    "failure", task.task_id, work_id, title, reason
                ),
            )
            runner.run()
            status = "已完成"
            self._post("record_author", task.task_id)
        except TaskCancelled:
            status = "已取消" if task.tags_cancelled else "已停止"
        except PixivRateLimitError as exc:
            status = "失败"
            self._post("log", task.task_id, str(exc))
        except PixivError as exc:
            status = "失败"
            self._post("log", task.task_id, "任务失败：%s" % exc)
        except Exception as exc:
            status = "失败"
            self._post("log", task.task_id, "任务异常：%s: %s" % (exc.__class__.__name__, exc))
            traceback.print_exc()
        finally:
            if not task.removed:
                self._post("status", task.task_id, status)
            self._post("done", task.task_id)

    def _wait_tags(self, task: DownloadTask, author: str, tags: dict, total: int):
        if task.settings.get("skip_tag_confirm"):
            self._post("log", task.task_id, "已跳过 Tag 确认，直接下载全部作品。")
            return set(tags)
        task.selected_tags = None
        task.tags_cancelled = False
        task.tag_event.clear()
        self._post("status", task.task_id, "等待选择 Tag")
        self._post("tags_ready", task.task_id, author, dict(tags), total)
        while not task.tag_event.wait(0.25):
            if self.closing or task.removed or task.stop_event.is_set():
                return None
        if task.tags_cancelled:
            return None
        return task.selected_tags


# ---------------------------------------------------------------- 工具函数


def format_size(value: float) -> str:
    value = max(0.0, float(value))
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if value < 1024 or unit == "TB":
            return ("%.1f %s" % (value, unit)) if unit != "B" else ("%d B" % int(value))
        value /= 1024.0
    return "%.1f TB" % value


def format_duration(seconds: float) -> str:
    if seconds <= 0:
        return "计算中"
    seconds = int(seconds)
    if seconds < 60:
        return "%d 秒" % seconds
    if seconds < 3600:
        return "%d 分钟" % (seconds // 60)
    return "%d 小时 %d 分" % (seconds // 3600, (seconds % 3600) // 60)


def status_color(status: str) -> tuple[str, str]:
    if status == "已完成":
        return "#e7f7ee", "#18a058"
    if status == "失败":
        return "#fdecec", "#d94b4b"
    if status in ("已停止", "已取消"):
        return "#f1f3f6", "#6b7280"
    if status == "已暂停":
        return "#fff4e5", "#b26a00"
    if status == "排队中":
        return "#f1f3f6", "#6b7280"
    return "#e8efff", "#2f6bff"


def progress_style(status: str) -> str:
    color = "#2f6bff"
    if status == "已完成":
        color = "#18a058"
    elif status == "失败":
        color = "#d94b4b"
    elif status == "已暂停":
        color = "#d9a441"
    elif status in ("已停止", "已取消"):
        color = "#9aa2ad"
    return (
        "QProgressBar { background:#eef1f5; border:none; border-radius:3px; }"
        "QProgressBar::chunk { background:%s; border-radius:3px; }" % color
    )


# ---------------------------------------------------------------- 任务行


class TaskRow(QFrame):
    clicked = Signal(int)
    pause_requested = Signal(int)
    retry_requested = Signal(int)
    folder_requested = Signal(int)
    remove_requested = Signal(int)

    def __init__(self, task: DownloadTask, parent=None):
        super().__init__(parent)
        self.task_id = task.task_id
        self.setObjectName("TaskRow")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setProperty("selected", "false")
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

        root = QVBoxLayout(self)
        root.setContentsMargins(14, 10, 14, 10)
        root.setSpacing(6)

        top = QHBoxLayout()
        top.setSpacing(10)
        self.avatar = QLabel("P")
        self.avatar.setFixedSize(36, 36)
        self.avatar.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.avatar.setStyleSheet(
            "background:#e8efff; color:#2f6bff; border-radius:8px;"
            " font-weight:700; font-size:12pt;"
        )
        self.avatar.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        top.addWidget(self.avatar)

        name_box = QVBoxLayout()
        name_box.setSpacing(1)
        self.name_label = QLabel("")
        self.name_label.setStyleSheet("font-weight:600; font-size:10.5pt;")
        self.name_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        name_box.addWidget(self.name_label)
        self.sub_label = QLabel("")
        self.sub_label.setObjectName("Muted")
        self.sub_label.setStyleSheet("color:#6b7280; font-size:8pt;")
        self.sub_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        name_box.addWidget(self.sub_label)
        top.addLayout(name_box)
        top.addStretch(1)

        self.badge = QLabel("")
        self.badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.badge.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        top.addWidget(self.badge)

        self.pause_btn = self._action_button("暂停")
        self.pause_btn.clicked.connect(lambda: self.pause_requested.emit(self.task_id))
        self.retry_btn = self._action_button("重试")
        self.retry_btn.clicked.connect(lambda: self.retry_requested.emit(self.task_id))
        self.folder_btn = self._action_button("目录")
        self.folder_btn.clicked.connect(lambda: self.folder_requested.emit(self.task_id))
        self.remove_btn = self._action_button("移除")
        self.remove_btn.clicked.connect(lambda: self.remove_requested.emit(self.task_id))
        for button in (self.pause_btn, self.retry_btn, self.folder_btn, self.remove_btn):
            top.addWidget(button)
        root.addLayout(top)

        progress_row = QHBoxLayout()
        progress_row.setSpacing(8)
        self.progress = QProgressBar()
        self.progress.setRange(0, 1000)
        self.progress.setValue(0)
        self.progress.setTextVisible(False)
        self.progress.setFixedHeight(6)
        self.progress.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        progress_row.addWidget(self.progress, 1)
        self.percent_label = QLabel("0%")
        self.percent_label.setObjectName("Muted")
        self.percent_label.setFixedWidth(44)
        self.percent_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.percent_label.setStyleSheet("color:#6b7280; font-size:8pt;")
        self.percent_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        progress_row.addWidget(self.percent_label)
        root.addLayout(progress_row)

        bottom = QHBoxLayout()
        bottom.setSpacing(8)
        self.stats_label = QLabel("")
        self.stats_label.setStyleSheet("color:#6b7280; font-size:8pt;")
        self.stats_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        bottom.addWidget(self.stats_label, 1)
        self.speed_label = QLabel("")
        self.speed_label.setStyleSheet("color:#6b7280; font-size:8pt;")
        self.speed_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.speed_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        bottom.addWidget(self.speed_label)
        root.addLayout(bottom)

        self.update_from_task(task)

    @staticmethod
    def _action_button(text: str) -> QToolButton:
        button = QToolButton()
        button.setObjectName("RowAction")
        button.setText(text)
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
        return button

    def set_selected(self, selected: bool) -> None:
        value = "true" if selected else "false"
        if str(self.property("selected")) == value:
            return
        self.setProperty("selected", value)
        self.style().unpolish(self)
        self.style().polish(self)
        self.update()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit(self.task_id)
            event.accept()
            return
        super().mousePressEvent(event)

    def update_from_task(self, task: DownloadTask) -> None:
        name = task.author_name or ("作者 %s" % task.author_id)
        self.name_label.setText(name)
        self.sub_label.setText("ID %s · %s" % (task.author_id, task.phase_text or task.status))
        self.avatar.setText((name[:1] or "P").upper())

        text, color = status_color(task.status)
        self.badge.setText(task.status)
        self.badge.setStyleSheet(
            "background:%s; color:%s; border-radius:9px; padding:2px 9px;"
            " font-size:8pt; font-weight:600;" % (color, text)
        )

        if task.total > 0:
            percent = max(0, min(100, int(task.done * 100 / task.total)))
            self.progress.setRange(0, 1000)
            self.progress.setValue(int(percent * 10))
            self.percent_label.setText("%d%%" % percent)
        elif task.status in ("读取作品列表", "扫描作品", "等待选择 Tag"):
            self.progress.setRange(0, 0)
            self.percent_label.setText("--")
        else:
            self.progress.setRange(0, 1000)
            self.progress.setValue(0)
            self.percent_label.setText("0%")
        self.progress.setStyleSheet(progress_style(task.status))

        stats = task.stats
        skipped = stats.get("skipped", 0) + stats.get("tag_skipped", 0) + stats.get("r18", 0)
        self.stats_label.setText(
            "作品 %d/%d · 图片 %d · 跳过 %d · 失败 %d"
            % (task.done, task.total, stats.get("images", 0), skipped, stats.get("failed", 0))
        )
        if task.paused:
            self.speed_label.setText("已暂停")
        elif task.status == "下载中":
            eta = (" · 剩余 %s" % task.eta_text) if task.eta_text else ""
            self.speed_label.setText("%s/s%s" % (format_size(task.speed), eta))
        elif task.status in ("读取作品列表", "扫描作品"):
            self.speed_label.setText("扫描作品信息…")
        elif task.status == "已完成":
            self.speed_label.setText("已完成")
        elif task.status in ("失败", "已停止", "已取消"):
            self.speed_label.setText(task.status)
        else:
            self.speed_label.setText("排队中")

        self.pause_btn.setVisible(task.status in ACTIVE_STATUSES and task.status not in TERMINAL_STATUSES)
        self.pause_btn.setText("继续" if task.paused else "暂停")
        self.retry_btn.setVisible(task.status in ("失败", "已停止", "已取消"))
        self.folder_btn.setVisible(bool(task.author_dir or task.settings.get("root_dir")))
        self.setToolTip(
            "%s\nID %s\n状态：%s\n保存位置：%s"
            % (name, task.author_id, task.status, task.author_dir or task.settings.get("root_dir", ""))
        )


# ---------------------------------------------------------------- Tag 选择窗口


class TagDialog(QDialog):
    """下载前的 Tag 选择窗口，默认全选。"""

    def __init__(self, parent, author_name: str, tag_counts: dict, total_works: int):
        super().__init__(parent)
        self.setWindowTitle("选择要下载的 Tag")
        self.resize(720, 640)
        self.selected: set | None = None
        self.tag_counts = dict(tag_counts)
        self._items: list[QListWidgetItem] = []

        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 14)
        layout.setSpacing(10)

        title = QLabel("%s　共 %d 个作品、%d 个 Tag" % (author_name, total_works, len(tag_counts)))
        title.setStyleSheet("font-size:12pt; font-weight:700;")
        layout.addWidget(title)
        hint = QLabel("默认全部启用。取消勾选的 Tag 一旦出现在作品上，该作品整个跳过；没有 Tag 的作品始终下载。")
        hint.setObjectName("Muted")
        hint.setWordWrap(True)
        layout.addWidget(hint)

        search_row = QHBoxLayout()
        self.search = QLineEdit()
        self.search.setPlaceholderText("搜索 Tag…")
        self.search.textChanged.connect(self._filter)
        search_row.addWidget(self.search, 1)
        for text, handler in (
            ("全选", lambda: self._set_visible(Qt.CheckState.Checked)),
            ("全不选", lambda: self._set_visible(Qt.CheckState.Unchecked)),
            ("反选", self._invert_visible),
        ):
            button = QPushButton(text)
            button.clicked.connect(handler)
            search_row.addWidget(button)
        layout.addLayout(search_row)

        self.list = QListWidget()
        for tag, count in sorted(tag_counts.items(), key=lambda item: (-item[1], item[0])):
            item = QListWidgetItem("%s   (%d)" % (tag, count))
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Checked)
            item.setData(Qt.ItemDataRole.UserRole, tag)
            self.list.addItem(item)
            self._items.append(item)
        self.list.itemChanged.connect(self._update_count)
        layout.addWidget(self.list, 1)

        bottom = QHBoxLayout()
        self.count_label = QLabel("")
        self.count_label.setObjectName("Muted")
        bottom.addWidget(self.count_label, 1)
        ok_btn = QPushButton("确定并开始下载")
        ok_btn.setObjectName("Primary")
        ok_btn.clicked.connect(self.accept)
        cancel_btn = QPushButton("取消任务")
        cancel_btn.clicked.connect(self.reject)
        bottom.addWidget(cancel_btn)
        bottom.addWidget(ok_btn)
        layout.addLayout(bottom)

        self._update_count()

    def _filter(self, text: str) -> None:
        query = text.strip().lower()
        for item in self._items:
            tag = str(item.data(Qt.ItemDataRole.UserRole) or "").lower()
            item.setHidden(bool(query) and query not in tag)

    def _visible_items(self):
        return [item for item in self._items if not item.isHidden()]

    def _set_visible(self, state) -> None:
        for item in self._visible_items():
            item.setCheckState(state)

    def _invert_visible(self) -> None:
        for item in self._visible_items():
            item.setCheckState(
                Qt.CheckState.Unchecked
                if item.checkState() == Qt.CheckState.Checked
                else Qt.CheckState.Checked
            )

    def _update_count(self) -> None:
        selected = sum(1 for item in self._items if item.checkState() == Qt.CheckState.Checked)
        self.count_label.setText("已选 %d / %d 个 Tag" % (selected, len(self._items)))

    def accept(self) -> None:
        self.selected = {
            str(item.data(Qt.ItemDataRole.UserRole))
            for item in self._items
            if item.checkState() == Qt.CheckState.Checked
        }
        super().accept()


# ---------------------------------------------------------------- 下载失败列表


class FailureListDialog(QDialog):
    """自动重试后仍然失败的作品列表。"""

    def __init__(self, task: DownloadTask, parent=None):
        super().__init__(parent)
        self.setWindowTitle("下载失败列表")
        self.resize(760, 540)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 14)
        layout.setSpacing(10)

        title = QLabel(task.author_name or ("作者 %s" % task.author_id))
        title.setStyleSheet("font-size:12pt; font-weight:700;")
        layout.addWidget(title)
        hint = QLabel(
            "以下 %d 个作品在自动重试后仍未下载成功，重新执行任务时会再次尝试。"
            % len(task.failures)
        )
        hint.setObjectName("Muted")
        hint.setWordWrap(True)
        layout.addWidget(hint)

        self.view = QPlainTextEdit()
        self.view.setObjectName("Log")
        self.view.setReadOnly(True)
        self.view.setPlainText(
            "\n".join(self._format(failure) for failure in task.failures)
        )
        layout.addWidget(self.view, 1)

        bottom = QHBoxLayout()
        copy_btn = QPushButton("复制列表")
        copy_btn.clicked.connect(self._copy)
        close_btn = QPushButton("关闭")
        close_btn.clicked.connect(self.accept)
        bottom.addStretch(1)
        bottom.addWidget(copy_btn)
        bottom.addWidget(close_btn)
        layout.addLayout(bottom)

    @staticmethod
    def _format(failure: dict) -> str:
        work_id = str(failure.get("id") or "")
        title = str(failure.get("title") or "")
        reason = str(failure.get("reason") or "")
        label = ("《%s》" % title) if title else "作品"
        return "%s（ID %s）：%s" % (label, work_id or "未知", reason or "未知错误")

    def _copy(self) -> None:
        QApplication.clipboard().setText(self.view.toPlainText())


# ---------------------------------------------------------------- 新建任务窗口


class AddTaskDialog(QDialog):
    def __init__(self, parent, config: dict):
        super().__init__(parent)
        self.setWindowTitle("新建下载任务")
        self.resize(640, 520)
        self.entries: list[tuple[str, str]] = []
        self.force_full = False
        self.skip_tag_confirm = bool(config.get("skip_tag_confirm", False))
        self.config = config

        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 14)
        layout.setSpacing(10)

        title = QLabel("新建下载任务")
        title.setStyleSheet("font-size:14pt; font-weight:700;")
        layout.addWidget(title)
        hint = QLabel("每行一个作者 ID / 主页链接，也可以粘贴 TXT 文件路径；支持逗号分隔。")
        hint.setObjectName("Muted")
        hint.setWordWrap(True)
        layout.addWidget(hint)

        self.input = QPlainTextEdit()
        self.input.setPlaceholderText("例如：\n12345678\nhttps://www.pixiv.net/users/12345678")
        self.input.setMinimumHeight(150)
        layout.addWidget(self.input, 1)

        tools = QHBoxLayout()
        import_btn = QPushButton("导入 TXT")
        import_btn.clicked.connect(self._import_txt)
        clear_btn = QPushButton("清空")
        clear_btn.clicked.connect(self.input.clear)
        tools.addWidget(import_btn)
        tools.addWidget(clear_btn)
        tools.addStretch(1)
        layout.addLayout(tools)

        options = QHBoxLayout()
        self.force_check = QCheckBox("本次忽略扫描缓存")
        self.skip_check = QCheckBox("跳过 Tag 确认")
        self.skip_check.setChecked(self.skip_tag_confirm)
        options.addWidget(self.force_check)
        options.addWidget(self.skip_check)
        options.addStretch(1)
        layout.addLayout(options)

        root = config.get("root_dir", "")
        self.root_label = QLabel("保存到：%s" % (root or "未设置，请先在设置中选择"))
        self.root_label.setObjectName("Muted")
        self.root_label.setWordWrap(True)
        layout.addWidget(self.root_label)

        bottom = QHBoxLayout()
        bottom.addStretch(1)
        cancel_btn = QPushButton("取消")
        cancel_btn.clicked.connect(self.reject)
        add_btn = QPushButton("添加任务")
        add_btn.setObjectName("Primary")
        add_btn.clicked.connect(self._accept)
        bottom.addWidget(cancel_btn)
        bottom.addWidget(add_btn)
        layout.addLayout(bottom)

    def _import_txt(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "选择作者列表 TXT", "", "文本文件 (*.txt);;所有文件 (*.*)"
        )
        if not path:
            return
        lines = read_author_lines(path)
        if not lines:
            QMessageBox.warning(self, "TXT 为空", "没有读取到作者 ID 或链接。")
            return
        current = self.input.toPlainText().strip()
        merged = (current + "\n" if current else "") + "\n".join(lines)
        self.input.setPlainText(merged.strip())

    def _accept(self) -> None:
        lines = [
            line.strip()
            for line in self.input.toPlainText().splitlines()
            if line.strip()
        ]
        if not lines:
            QMessageBox.warning(self, "没有输入", "请粘贴至少一位作者的 ID 或主页链接。")
            return
        tokens = expand_author_inputs(lines)
        if not tokens:
            QMessageBox.warning(self, "没有有效作者", "没有识别到作者 ID / 主页链接。")
            return
        entries: list[tuple[str, str]] = []
        errors = 0
        for token in tokens:
            try:
                entries.append((token, extract_user_id(token)))
            except ValueError:
                errors += 1
        if not entries:
            QMessageBox.warning(self, "没有有效作者", "输入中没有可识别的作者 ID / 主页链接。")
            return
        self.entries = entries
        self.force_full = self.force_check.isChecked()
        self.skip_tag_confirm = self.skip_check.isChecked()
        if errors:
            QMessageBox.information(
                self, "部分内容已忽略", "有 %d 行无法识别为作者，已跳过。" % errors
            )
        super().accept()


# ---------------------------------------------------------------- 设置窗口


class StepSpin(QWidget):
    """数字输入 + 正方形 −/+ 按钮，与查看器选项保持一致。"""

    def __init__(self, value: int, minimum: int, maximum: int, parent=None):
        super().__init__(parent)
        self.spin = QSpinBox()
        self.spin.setRange(minimum, maximum)
        self.spin.setValue(value)
        self.spin.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.NoButtons)
        self.spin.setFixedSize(64, 30)
        self.spin.setAlignment(Qt.AlignmentFlag.AlignCenter)
        minus = QToolButton()
        minus.setObjectName("StepButton")
        minus.setText("−")
        minus.setFixedSize(30, 30)
        minus.setCursor(Qt.CursorShape.PointingHandCursor)
        minus.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        plus = QToolButton()
        plus.setObjectName("StepButton")
        plus.setText("+")
        plus.setFixedSize(30, 30)
        plus.setCursor(Qt.CursorShape.PointingHandCursor)
        plus.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        minus.clicked.connect(lambda: self.spin.setValue(self.spin.value() - 1))
        plus.clicked.connect(lambda: self.spin.setValue(self.spin.value() + 1))
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(4)
        row.addWidget(self.spin)
        row.addWidget(minus)
        row.addWidget(plus)

    def value(self) -> int:
        return self.spin.value()


class SettingsDialog(QDialog):
    def __init__(self, parent, config: dict):
        super().__init__(parent)
        self.setWindowTitle("设置")
        self.resize(720, 540)
        self.config = dict(config)
        self.saved = False

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 16, 20, 14)
        layout.setSpacing(10)
        title = QLabel("下载设置")
        title.setStyleSheet("font-size:16pt; font-weight:700;")
        layout.addWidget(title)
        subtitle = QLabel("保存位置、登录信息与下载策略")
        subtitle.setObjectName("Muted")
        layout.addWidget(subtitle)

        card = QFrame()
        card.setObjectName("Card")
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(18, 16, 18, 14)
        card_layout.setSpacing(12)

        form = QGridLayout()
        form.setHorizontalSpacing(12)
        form.setVerticalSpacing(12)
        form.setColumnStretch(1, 1)

        row = 0
        form.addWidget(QLabel("保存目录"), row, 0)
        self.root_edit = QLineEdit(str(config.get("root_dir") or ""))
        form.addWidget(self.root_edit, row, 1)
        browse_btn = QPushButton("浏览…")
        browse_btn.clicked.connect(self._browse)
        form.addWidget(browse_btn, row, 2)
        row += 1

        form.addWidget(QLabel("Cookie"), row, 0, Qt.AlignmentFlag.AlignTop)
        self.cookie_edit = QPlainTextEdit(str(config.get("cookie") or ""))
        self.cookie_edit.setFixedHeight(80)
        self.cookie_edit.setPlaceholderText("登录 Pixiv 后复制 Cookie；不填只能下载公开作品")
        form.addWidget(self.cookie_edit, row, 1)
        cookie_help = QPushButton("如何获取")
        cookie_help.clicked.connect(self._cookie_help)
        form.addWidget(cookie_help, row, 2, Qt.AlignmentFlag.AlignTop)
        row += 1

        form.addWidget(QLabel("代理地址"), row, 0)
        self.proxy_edit = QLineEdit(str(config.get("proxy") or ""))
        self.proxy_edit.setPlaceholderText("例如 http://127.0.0.1:7890 或 socks5://127.0.0.1:7890")
        form.addWidget(self.proxy_edit, row, 1, 1, 2)
        row += 1

        self.r18_check = QCheckBox("包含 R-18 作品（需登录）")
        self.r18_check.setChecked(bool(config.get("include_r18", True)))
        form.addWidget(self.r18_check, row, 1, 1, 2)
        row += 1

        cache_row = QHBoxLayout()
        self.cache_check = QCheckBox("使用本地扫描缓存（只扫描新作品）")
        self.cache_check.setChecked(bool(config.get("use_scan_cache", True)))
        cache_row.addWidget(self.cache_check)
        clear_btn = QPushButton("清除缓存")
        clear_btn.clicked.connect(self._clear_cache)
        cache_row.addWidget(clear_btn)
        cache_row.addStretch(1)
        form.addWidget(QLabel("扫描缓存"), row, 0)
        form.addLayout(cache_row, row, 1, 1, 2)
        row += 1

        workers = QHBoxLayout()
        workers.setSpacing(8)
        self.work_spin = StepSpin(int(config.get("work_workers", 2)), 1, 3)
        self.page_spin = StepSpin(int(config.get("page_workers", 3)), 1, 4)
        workers.addWidget(QLabel("作品"))
        workers.addWidget(self.work_spin)
        workers.addSpacing(10)
        workers.addWidget(QLabel("× 每个作品图片"))
        workers.addWidget(self.page_spin)
        workers.addWidget(QLabel("（默认 2×3，过高容易限流）"))
        workers.addStretch(1)
        form.addWidget(QLabel("并行下载"), row, 0)
        form.addLayout(workers, row, 1, 1, 2)
        row += 1

        self.skip_check = QCheckBox("默认跳过 Tag 确认（下载全部作品）")
        self.skip_check.setChecked(bool(config.get("skip_tag_confirm", False)))
        form.addWidget(self.skip_check, row, 1, 1, 2)
        card_layout.addLayout(form)
        card_layout.addStretch(1)
        note = QLabel("设置会应用到之后新建的任务；已在队列中的任务保持添加时的设置。")
        note.setObjectName("Muted")
        note.setStyleSheet("color:#6b7280; font-size:8pt;")
        note.setWordWrap(True)
        card_layout.addWidget(note)
        layout.addWidget(card, 1)

        bottom = QHBoxLayout()
        bottom.addStretch(1)
        cancel_btn = QPushButton("取消")
        cancel_btn.clicked.connect(self.reject)
        save_btn = QPushButton("保存设置")
        save_btn.setObjectName("Primary")
        save_btn.clicked.connect(self._save)
        bottom.addWidget(cancel_btn)
        bottom.addWidget(save_btn)
        layout.addLayout(bottom)

    def _browse(self) -> None:
        path = QFileDialog.getExistingDirectory(self, "选择保存目录", self.root_edit.text())
        if path:
            self.root_edit.setText(path)

    def _clear_cache(self) -> None:
        if QMessageBox.question(
            self, "清除扫描缓存",
            "将删除所有作者的本地扫描缓存，下次下载会重新扫描。确定继续吗？",
        ) != QMessageBox.StandardButton.Yes:
            return
        removed = clear_author_caches()
        QMessageBox.information(self, "清除完成", "已清除 %d 个作者的扫描缓存。" % removed)

    def _cookie_help(self) -> None:
        QMessageBox.information(
            self,
            "如何获取 Cookie",
            "1. 用浏览器登录 Pixiv。\n"
            "2. 按 F12 打开开发者工具，切换到「网络 / Network」。\n"
            "3. 刷新页面，点任意 pixiv.net 请求，在请求头里找到 Cookie。\n"
            "4. 复制整段 Cookie 粘贴到这里。\n\n"
            "Cookie 只保存在本机配置中，不会上传。",
        )

    def _save(self) -> None:
        root = self.root_edit.text().strip()
        if not root:
            QMessageBox.warning(self, "保存目录为空", "请选择保存目录。")
            return
        self.config.update({
            "root_dir": root,
            "cookie": self.cookie_edit.toPlainText().strip(),
            "proxy": self.proxy_edit.text().strip(),
            "include_r18": self.r18_check.isChecked(),
            "use_scan_cache": self.cache_check.isChecked(),
            "work_workers": self.work_spin.value(),
            "page_workers": self.page_spin.value(),
            "skip_tag_confirm": self.skip_check.isChecked(),
        })
        save_config(self.config)
        self.saved = True
        super().accept()


# ---------------------------------------------------------------- 主窗口


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Pixiv 下载器 v%s" % APP_VERSION)
        self.resize(1280, 820)
        self.setMinimumSize(1080, 700)
        self.setStyleSheet(STYLE)

        self.config = load_config()
        self.author_records = load_author_records()
        self.ui_queue: queue.Queue = queue.Queue()
        self.manager = TaskManager(self.ui_queue)
        self.tasks: dict[int, DownloadTask] = {}
        self.rows: dict[int, TaskRow] = {}
        self.selected_id = 0
        self.nav_filter = "all"
        self._closing = False
        self._loading = True
        self._last_tick = time.monotonic()
        self._save_timer = QTimer(self)
        self._save_timer.setSingleShot(True)
        self._save_timer.setInterval(1200)
        self._save_timer.timeout.connect(self._save_tasks)

        self._build_ui()
        self._restore_tasks()
        self._loading = False

        self.poll_timer = QTimer(self)
        self.poll_timer.timeout.connect(self._pump)
        self.poll_timer.start(100)
        self.speed_timer = QTimer(self)
        self.speed_timer.timeout.connect(self._tick_speed)
        self.speed_timer.start(1000)
        self.disk_timer = QTimer(self)
        self.disk_timer.timeout.connect(self._update_disk)
        self.disk_timer.start(15000)
        self._update_disk()
        self._refresh_counts()
        self._apply_filter()
        self._refresh_follow_page()

    # ---------- UI 构建 ----------

    def _build_ui(self) -> None:
        root = QWidget()
        root.setObjectName("Root")
        self.setCentralWidget(root)
        outer = QHBoxLayout(root)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        sidebar = QFrame()
        sidebar.setObjectName("Sidebar")
        sidebar.setFixedWidth(200)
        side = QVBoxLayout(sidebar)
        side.setContentsMargins(14, 18, 14, 14)
        side.setSpacing(6)
        brand = QLabel("Pixiv 下载器")
        brand.setObjectName("Brand")
        side.addWidget(brand)
        sub = QLabel("作者作品批量下载")
        sub.setObjectName("Muted")
        side.addWidget(sub)
        side.addSpacing(18)

        self.nav_group = QButtonGroup(self)
        self.nav_group.setExclusive(True)
        self.nav_buttons: dict[str, QPushButton] = {}
        for key, text in (
            ("all", "全部任务"),
            ("active", "正在下载"),
            ("done", "已完成"),
            ("failed", "失败/已停止"),
        ):
            button = QPushButton(text)
            button.setObjectName("Nav")
            button.setCheckable(True)
            button.clicked.connect(lambda checked=False, value=key: self._set_filter(value))
            self.nav_group.addButton(button)
            side.addWidget(button)
            self.nav_buttons[key] = button
        self.nav_buttons["all"].setChecked(True)
        self.follow_btn = QPushButton("追更作者")
        self.follow_btn.setObjectName("Nav")
        self.follow_btn.setCheckable(True)
        self.follow_btn.clicked.connect(self._show_follow_page)
        self.nav_group.addButton(self.follow_btn)
        side.addWidget(self.follow_btn)
        side.addStretch(1)
        settings_btn = QPushButton("设置")
        settings_btn.setObjectName("Nav")
        settings_btn.clicked.connect(self._open_settings)
        side.addWidget(settings_btn)
        version = QLabel("v%s · 单作者串行" % APP_VERSION)
        version.setObjectName("Muted")
        version.setStyleSheet("color:#9aa2ad; font-size:8pt;")
        side.addWidget(version)
        outer.addWidget(sidebar)

        self.content_stack = QStackedWidget()
        content = QWidget()
        main = QVBoxLayout(content)
        main.setContentsMargins(20, 16, 20, 12)
        main.setSpacing(10)
        self.content_stack.addWidget(content)
        outer.addWidget(self.content_stack, 1)

        top = QHBoxLayout()
        title_box = QVBoxLayout()
        title_box.setSpacing(2)
        self.section_title = QLabel("全部任务")
        self.section_title.setObjectName("SectionTitle")
        title_box.addWidget(self.section_title)
        self.section_sub = QLabel("")
        self.section_sub.setObjectName("SectionSub")
        title_box.addWidget(self.section_sub)
        top.addLayout(title_box)
        top.addStretch(1)
        self.quick_edit = QLineEdit()
        self.quick_edit.setPlaceholderText("作者 ID / 主页链接，回车添加")
        self.quick_edit.setFixedWidth(240)
        self.quick_edit.returnPressed.connect(self._quick_add)
        top.addWidget(self.quick_edit)
        quick_add_btn = QPushButton("添加")
        quick_add_btn.clicked.connect(self._quick_add)
        top.addWidget(quick_add_btn)
        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("搜索作者 / ID…")
        self.search_edit.setFixedWidth(190)
        self.search_edit.textChanged.connect(self._apply_filter)
        top.addWidget(self.search_edit)
        add_btn = QPushButton("新建任务")
        add_btn.setObjectName("Primary")
        add_btn.clicked.connect(self._open_add_dialog)
        top.addWidget(add_btn)
        main.addLayout(top)

        toolbar = QHBoxLayout()
        toolbar.setSpacing(8)
        for text, handler in (
            ("全部开始", self._start_all),
            ("全部暂停", self._pause_all),
            ("清空已结束", self._clear_finished),
            ("打开下载目录", self._open_root_dir),
        ):
            button = QPushButton(text)
            button.clicked.connect(handler)
            toolbar.addWidget(button)
        toolbar.addStretch(1)
        self.queue_label = QLabel("队列空闲")
        self.queue_label.setObjectName("Muted")
        toolbar.addWidget(self.queue_label)
        main.addLayout(toolbar)

        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.setChildrenCollapsible(False)
        self.list_stack = QStackedWidget()
        empty_page = QWidget()
        empty_layout = QVBoxLayout(empty_page)
        empty_layout.addStretch(1)
        empty_title = QLabel("还没有下载任务")
        empty_title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        empty_title.setStyleSheet("font-size:14pt; font-weight:600; color:#6b7280;")
        empty_layout.addWidget(empty_title)
        empty_hint = QLabel("在右上角输入作者 ID / 主页链接后回车添加，或点击「新建任务」导入 TXT")
        empty_hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        empty_hint.setObjectName("Muted")
        empty_layout.addWidget(empty_hint)
        empty_layout.addStretch(1)
        self.list_stack.addWidget(empty_page)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.list_widget = QWidget()
        self.list_layout = QVBoxLayout(self.list_widget)
        self.list_layout.setContentsMargins(0, 0, 4, 0)
        self.list_layout.setSpacing(9)
        self.list_layout.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.scroll.setWidget(self.list_widget)
        self.list_stack.addWidget(self.scroll)
        splitter.addWidget(self.list_stack)

        detail_card = QFrame()
        detail_card.setObjectName("Card")
        detail_card.setMinimumWidth(360)
        detail_card.setMaximumWidth(440)
        detail = QVBoxLayout(detail_card)
        detail.setContentsMargins(16, 14, 16, 14)
        detail.setSpacing(9)
        self.detail_stack = QStackedWidget()

        empty_detail = QWidget()
        empty_detail_layout = QVBoxLayout(empty_detail)
        empty_detail_layout.addStretch(1)
        empty_detail_label = QLabel("选择一个任务查看详情")
        empty_detail_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        empty_detail_label.setObjectName("Muted")
        empty_detail_layout.addWidget(empty_detail_label)
        empty_detail_layout.addStretch(1)
        self.detail_stack.addWidget(empty_detail)

        detail_page = QWidget()
        page = QVBoxLayout(detail_page)
        page.setContentsMargins(0, 0, 0, 0)
        page.setSpacing(8)
        self.detail_name = QLabel("")
        self.detail_name.setStyleSheet("font-size:13pt; font-weight:700;")
        self.detail_name.setWordWrap(True)
        page.addWidget(self.detail_name)
        self.detail_badge = QLabel("")
        page.addWidget(self.detail_badge, 0, Qt.AlignmentFlag.AlignLeft)
        self.detail_progress = QProgressBar()
        self.detail_progress.setRange(0, 1000)
        self.detail_progress.setTextVisible(False)
        self.detail_progress.setFixedHeight(7)
        page.addWidget(self.detail_progress)
        self.detail_stats = QLabel("")
        self.detail_stats.setObjectName("Muted")
        self.detail_stats.setWordWrap(True)
        page.addWidget(self.detail_stats)
        self.detail_failures_btn = QPushButton("下载失败列表")
        self.detail_failures_btn.clicked.connect(self._show_failures)
        self.detail_failures_btn.hide()
        page.addWidget(self.detail_failures_btn, 0, Qt.AlignmentFlag.AlignLeft)
        self.detail_phase = QLabel("")
        self.detail_phase.setObjectName("Muted")
        self.detail_phase.setWordWrap(True)
        page.addWidget(self.detail_phase)
        self.detail_speed = QLabel("")
        self.detail_speed.setObjectName("Muted")
        page.addWidget(self.detail_speed)
        self.detail_dir = QLabel("")
        self.detail_dir.setObjectName("Muted")
        self.detail_dir.setWordWrap(True)
        page.addWidget(self.detail_dir)

        actions = QHBoxLayout()
        self.detail_pause_btn = QPushButton("暂停")
        self.detail_pause_btn.clicked.connect(self._toggle_pause_selected)
        self.detail_stop_btn = QPushButton("停止")
        self.detail_stop_btn.clicked.connect(self._stop_selected)
        self.detail_retry_btn = QPushButton("重试")
        self.detail_retry_btn.clicked.connect(self._retry_selected)
        self.detail_folder_btn = QPushButton("打开目录")
        self.detail_folder_btn.clicked.connect(self._open_selected_dir)
        self.detail_remove_btn = QPushButton("移除")
        self.detail_remove_btn.clicked.connect(self._remove_selected)
        for button in (
            self.detail_pause_btn, self.detail_stop_btn, self.detail_retry_btn,
            self.detail_folder_btn, self.detail_remove_btn,
        ):
            actions.addWidget(button)
        actions.addStretch(1)
        page.addLayout(actions)

        log_title = QLabel("任务日志")
        log_title.setStyleSheet("font-weight:600;")
        page.addWidget(log_title)
        self.log_view = QPlainTextEdit()
        self.log_view.setObjectName("Log")
        self.log_view.setReadOnly(True)
        self.log_view.setMaximumBlockCount(800)
        page.addWidget(self.log_view, 1)
        self.detail_stack.addWidget(detail_page)
        detail.addWidget(self.detail_stack, 1)
        splitter.addWidget(detail_card)
        splitter.setSizes([850, 380])
        main.addWidget(splitter, 1)

        self.content_stack.addWidget(self._build_follow_page())

        status = self.statusBar()
        self.speed_status = QLabel("总速度：0 B/s")
        self.disk_status = QLabel("")
        status.addWidget(self.speed_status)
        status.addPermanentWidget(self.disk_status)

    # ---------- 任务恢复 ----------

    def _restore_tasks(self) -> None:
        restored = load_tasks(self.config)
        restored.sort(key=lambda task: task.task_id)
        for task in restored:
            self.tasks[task.task_id] = task
            self._add_row(task)
        changed = False
        # 仅首次（记录文件还不存在）把历史已完成任务补录进追更列表，
        # 之后用户手动移除的作者不会在重启时被重新加回来。
        if not AUTHORS_FILE.exists():
            for task in restored:
                if task.status == "已完成" and task.author_id not in self.author_records:
                    self._record_author(task, refresh=False)
                    changed = True
        if changed:
            save_author_records(self.author_records)
        if restored:
            self._select_task(restored[-1].task_id)
        self._update_empty_state()

    # ---------- 追更作者 ----------

    def _build_follow_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(20, 16, 20, 12)
        layout.setSpacing(10)

        header = QHBoxLayout()
        title_box = QVBoxLayout()
        title_box.setSpacing(2)
        title = QLabel("追更作者")
        title.setObjectName("SectionTitle")
        title_box.addWidget(title)
        self.follow_sub = QLabel("")
        self.follow_sub.setObjectName("SectionSub")
        title_box.addWidget(self.follow_sub)
        header.addLayout(title_box)
        header.addStretch(1)
        import_btn = QPushButton("导入作者文件")
        import_btn.clicked.connect(self._import_authors_file)
        self.follow_all_btn = QPushButton("一键追更")
        self.follow_all_btn.setObjectName("Primary")
        self.follow_all_btn.clicked.connect(self._follow_all)
        header.addWidget(import_btn)
        header.addWidget(self.follow_all_btn)
        layout.addLayout(header)

        hint = QLabel(
            "作者任务完成一次后会自动记录到这里。追更会重新扫描作者的全部作品，"
            "已下载的自动跳过，只补新作品；追更任务默认不弹 Tag 选择，下载全部 Tag。"
        )
        hint.setObjectName("Muted")
        hint.setWordWrap(True)
        layout.addWidget(hint)

        self.follow_stack = QStackedWidget()
        empty = QWidget()
        empty_layout = QVBoxLayout(empty)
        empty_layout.addStretch(1)
        empty_title = QLabel("还没有记录作者")
        empty_title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        empty_title.setStyleSheet("font-size:14pt; font-weight:600; color:#6b7280;")
        empty_layout.addWidget(empty_title)
        empty_hint = QLabel("完成任意作者任务后会自动出现在这里，也可以用「导入作者文件」批量添加")
        empty_hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        empty_hint.setObjectName("Muted")
        empty_layout.addWidget(empty_hint)
        empty_layout.addStretch(1)
        self.follow_stack.addWidget(empty)

        self.follow_list = QListWidget()
        self.follow_list.setSelectionMode(
            QAbstractItemView.SelectionMode.ExtendedSelection
        )
        self.follow_stack.addWidget(self.follow_list)
        layout.addWidget(self.follow_stack, 1)

        bottom = QHBoxLayout()
        self.follow_remove_btn = QPushButton("移除选中")
        self.follow_remove_btn.clicked.connect(self._remove_follow_authors)
        bottom.addWidget(self.follow_remove_btn)
        bottom.addStretch(1)
        layout.addLayout(bottom)
        return page

    def _show_follow_page(self) -> None:
        self.follow_btn.setChecked(True)
        self.content_stack.setCurrentIndex(1)
        self._refresh_follow_page()

    def _show_tasks_page(self) -> None:
        self.content_stack.setCurrentIndex(0)
        self.nav_buttons["all"].setChecked(True)
        self._set_filter("all")

    def _refresh_follow_page(self) -> None:
        self.follow_list.clear()
        for author_id, entry in sorted(
            self.author_records.items(),
            key=lambda item: (
                str(item[1].get("name") or "").casefold(),
                item[0],
            ),
        ):
            name = str(entry.get("name") or ("作者 %s" % author_id))
            date = str(entry.get("date") or "")
            text = "%s（ID %s）" % (name, author_id)
            if date:
                text += "    最近完成：%s" % date
            item = QListWidgetItem(text)
            item.setData(Qt.ItemDataRole.UserRole, author_id)
            self.follow_list.addItem(item)
        has = bool(self.author_records)
        self.follow_stack.setCurrentIndex(1 if has else 0)
        self.follow_sub.setText("共 %d 位作者" % len(self.author_records))
        self.follow_all_btn.setEnabled(has)
        self.follow_remove_btn.setEnabled(has)

    def _record_author(self, task: DownloadTask, refresh: bool = True) -> None:
        entry = self.author_records.setdefault(task.author_id, {})
        entry["name"] = task.author_name or entry.get("name") or (
            "作者 %s" % task.author_id
        )
        entry["date"] = time.strftime("%Y-%m-%d %H:%M")
        if refresh:
            self._refresh_follow_page()
            self._refresh_counts()
            save_author_records(self.author_records)

    def _save_authors(self) -> None:
        save_author_records(self.author_records)

    def _follow_all(self) -> None:
        if not self.author_records:
            return
        if not self.config.get("root_dir"):
            QMessageBox.warning(self, "未设置保存目录", "请先在设置中选择保存目录。")
            self._open_settings()
            return
        entries = [
            ("https://www.pixiv.net/users/%s" % author_id, author_id)
            for author_id in self.author_records
        ]
        self._show_tasks_page()
        added, duplicates = self._add_tasks(entries, skip_tag_confirm=True)
        message = "已添加 %d 个追更任务。" % added
        if duplicates:
            message += " 跳过 %d 个正在进行的作者。" % duplicates
        self.statusBar().showMessage(message, 5000)

    def _import_authors_file(self) -> None:
        if not self.config.get("root_dir"):
            QMessageBox.warning(self, "未设置保存目录", "请先在设置中选择保存目录。")
            self._open_settings()
            return
        path, _ = QFileDialog.getOpenFileName(
            self, "导入作者列表", "", "文本文件 (*.txt);;所有文件 (*.*)"
        )
        if not path:
            return
        tokens = expand_author_inputs(read_author_lines(path))
        entries: list[tuple[str, str]] = []
        errors = 0
        for token in tokens:
            try:
                entries.append((token, extract_user_id(token)))
            except ValueError:
                errors += 1
        if not entries:
            QMessageBox.warning(
                self, "没有有效作者", "文件中没有识别到作者 ID 或主页链接。"
            )
            return
        self._show_tasks_page()
        added, duplicates = self._add_tasks(entries)
        self._report_added(added, duplicates, errors)

    def _remove_follow_authors(self) -> None:
        author_ids = [
            str(item.data(Qt.ItemDataRole.UserRole))
            for item in self.follow_list.selectedItems()
        ]
        if not author_ids:
            return
        for author_id in author_ids:
            self.author_records.pop(author_id, None)
        self._save_authors()
        self._refresh_follow_page()
        self._refresh_counts()

    # ---------- 任务添加 ----------

    def _open_add_dialog(self) -> None:
        if not self.config.get("root_dir"):
            QMessageBox.warning(self, "未设置保存目录", "请先在设置中选择保存目录。")
            self._open_settings()
            return
        dialog = AddTaskDialog(self, self.config)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        entries = dialog.entries
        if not entries:
            return
        added, duplicates = self._add_tasks(
            entries, dialog.force_full, dialog.skip_tag_confirm
        )
        self._report_added(added, duplicates)

    def _quick_add(self) -> None:
        """右上角输入框：输入作者 ID / 主页链接后回车直接建任务。"""
        text = self.quick_edit.text().strip()
        if not text:
            return
        if not self.config.get("root_dir"):
            QMessageBox.warning(self, "未设置保存目录", "请先在设置中选择保存目录。")
            self._open_settings()
            return
        tokens = expand_author_inputs([text])
        entries: list[tuple[str, str]] = []
        errors = 0
        for token in tokens:
            try:
                entries.append((token, extract_user_id(token)))
            except ValueError:
                errors += 1
        if not entries:
            self.statusBar().showMessage("没有识别到作者 ID 或主页链接。", 4000)
            return
        self.quick_edit.clear()
        added, duplicates = self._add_tasks(entries)
        self._report_added(added, duplicates, errors)

    def _report_added(self, added: int, duplicates: int, errors: int = 0) -> None:
        message = "已添加 %d 个任务。" % added
        if duplicates:
            message += " 跳过 %d 个已在队列中的作者。" % duplicates
        if errors:
            message += " 另有 %d 条输入无法识别。" % errors
        self.statusBar().showMessage(message, 4000)

    def _add_tasks(
        self,
        entries: list[tuple[str, str]],
        force_full: bool = False,
        skip_tag_confirm: bool | None = None,
    ) -> tuple[int, int]:
        if skip_tag_confirm is None:
            skip_tag = bool(self.config.get("skip_tag_confirm", False))
        else:
            skip_tag = bool(skip_tag_confirm)
        added = 0
        duplicates = 0
        for raw, author_id in entries:
            existing = next(
                (
                    task for task in self.tasks.values()
                    if task.author_id == author_id
                    and task.status in ACTIVE_STATUSES
                    and not task.removed
                ),
                None,
            )
            if existing is not None:
                duplicates += 1
                continue
            settings = {
                "root_dir": self.config.get("root_dir", ""),
                "cookie": self.config.get("cookie", ""),
                "proxy": self.config.get("proxy", ""),
                "include_r18": bool(self.config.get("include_r18", True)),
                "use_cache": bool(self.config.get("use_scan_cache", True)),
                "force_full": bool(force_full),
                "skip_tag_confirm": skip_tag,
                "work_workers": int(self.config.get("work_workers", 2)),
                "page_workers": int(self.config.get("page_workers", 3)),
            }
            task_id = max(self.tasks, default=0) + 1
            task = DownloadTask(
                task_id=task_id,
                raw_input=raw,
                author_id=author_id,
                settings=settings,
                in_queue=True,
            )
            self.tasks[task_id] = task
            self._add_row(task)
            self.manager.add(task)
            self._append_log(task, "任务已添加，等待开始。")
            added += 1
        self._refresh_counts()
        self._apply_filter()
        self._save_tasks()
        if added:
            latest = max(self.tasks)
            self._select_task(latest)
            row = self.rows.get(latest)
            if row is not None:
                self.scroll.ensureWidgetVisible(row)
        return added, duplicates

    # ---------- 行管理 ----------

    def _add_row(self, task: DownloadTask) -> None:
        row = TaskRow(task)
        row.clicked.connect(self._select_task)
        row.pause_requested.connect(self._toggle_pause)
        row.retry_requested.connect(self._retry_task)
        row.folder_requested.connect(self._open_task_dir)
        row.remove_requested.connect(self._remove_task)
        self.rows[task.task_id] = row
        self.list_layout.addWidget(row)
        self._update_empty_state()

    def _update_empty_state(self) -> None:
        visible = any(not row.isHidden() for row in self.rows.values())
        page = self.list_stack.widget(0)
        labels = page.findChildren(QLabel)
        if self.rows:
            self.list_stack.setCurrentIndex(1 if visible else 0)
            if len(labels) >= 2:
                labels[0].setText("当前筛选没有任务")
                labels[1].setText("切换左侧分类或清空搜索条件看看")
        else:
            self.list_stack.setCurrentIndex(0)
            if len(labels) >= 2:
                labels[0].setText("还没有下载任务")
                labels[1].setText("在右上角输入作者 ID / 主页链接后回车添加，或点击「新建任务」导入 TXT")

    # ---------- 筛选与计数 ----------

    def _set_filter(self, value: str) -> None:
        self.content_stack.setCurrentIndex(0)
        self.nav_filter = value
        titles = {
            "all": "全部任务",
            "active": "正在下载",
            "done": "已完成",
            "failed": "失败/已停止",
        }
        self.section_title.setText(titles.get(value, "全部任务"))
        self._apply_filter()

    def _task_matches(self, task: DownloadTask) -> bool:
        if self.nav_filter == "active" and task.status not in ACTIVE_STATUSES:
            return False
        if self.nav_filter == "done" and task.status != "已完成":
            return False
        if self.nav_filter == "failed" and task.status not in ("失败", "已停止", "已取消"):
            return False
        query = self.search_edit.text().strip().lower()
        if query:
            haystack = "%s %s %s" % (task.author_name, task.author_id, task.status)
            if query not in haystack.lower():
                return False
        return True

    def _apply_filter(self) -> None:
        visible = 0
        for task in self.tasks.values():
            row = self.rows.get(task.task_id)
            if row is None:
                continue
            show = self._task_matches(task)
            row.setVisible(show)
            if show:
                visible += 1
        self.section_sub.setText("共 %d 个任务" % visible)
        self._update_empty_state()
        selected = self.tasks.get(self.selected_id)
        if selected is not None and not self._task_matches(selected):
            self._clear_selection()

    def _refresh_counts(self) -> None:
        counts = {"all": 0, "active": 0, "done": 0, "failed": 0}
        for task in self.tasks.values():
            if task.removed:
                continue
            counts["all"] += 1
            if task.status in ACTIVE_STATUSES:
                counts["active"] += 1
            elif task.status == "已完成":
                counts["done"] += 1
            elif task.status in ("失败", "已停止", "已取消"):
                counts["failed"] += 1
        labels = {
            "all": "全部任务",
            "active": "正在下载",
            "done": "已完成",
            "failed": "失败/已停止",
        }
        for key, button in self.nav_buttons.items():
            button.setText("%s   %d" % (labels[key], counts[key]))
        self.follow_btn.setText("追更作者   %d" % len(self.author_records))
        active = counts["active"]
        self.queue_label.setText("队列空闲" if active == 0 else "%d 个进行中" % active)

    # ---------- 选择与详情 ----------

    def _select_task(self, task_id: int) -> None:
        task = self.tasks.get(task_id)
        if task is None:
            return
        self.selected_id = task_id
        for key, row in self.rows.items():
            row.set_selected(key == task_id)
        self.detail_stack.setCurrentIndex(1)
        self._update_detail(task)
        self.log_view.setPlainText("\n".join(task.log_lines[-400:]))
        self.log_view.verticalScrollBar().setValue(self.log_view.verticalScrollBar().maximum())

    def _clear_selection(self) -> None:
        self.selected_id = 0
        for row in self.rows.values():
            row.set_selected(False)
        self.detail_stack.setCurrentIndex(0)

    def _update_detail(self, task: DownloadTask) -> None:
        if self.selected_id != task.task_id:
            return
        self.detail_name.setText(task.author_name or ("作者 %s" % task.author_id))
        text, color = status_color(task.status)
        self.detail_badge.setText(task.status)
        self.detail_badge.setStyleSheet(
            "background:%s; color:%s; border-radius:9px; padding:2px 10px;"
            " font-size:8pt; font-weight:600;" % (color, text)
        )
        if task.total > 0:
            self.detail_progress.setRange(0, 1000)
            self.detail_progress.setValue(int(1000 * task.done / task.total))
        elif task.status in ("读取作品列表", "扫描作品", "等待选择 Tag"):
            self.detail_progress.setRange(0, 0)
        else:
            self.detail_progress.setRange(0, 1000)
            self.detail_progress.setValue(0)
        stats = task.stats
        skipped = stats.get("skipped", 0) + stats.get("tag_skipped", 0) + stats.get("r18", 0)
        self.detail_stats.setText(
            "作品 %d/%d · 图片 %d · 跳过 %d · 失败 %d"
            % (task.done, task.total, stats.get("images", 0), skipped, stats.get("failed", 0))
        )
        failed_count = len(task.failures)
        self.detail_failures_btn.setText("下载失败列表（%d）" % failed_count)
        self.detail_failures_btn.setVisible(failed_count > 0)
        self.detail_phase.setText(task.phase_text or task.status)
        if task.paused:
            speed_text = "已暂停"
        elif task.status == "下载中":
            speed_text = "%s/s · %s" % (
                format_size(task.speed),
                ("剩余 %s" % task.eta_text) if task.eta_text else "计算剩余时间…",
            )
        else:
            speed_text = "总下载 %s" % format_size(task.downloaded_bytes())
        self.detail_speed.setText(speed_text)
        self.detail_dir.setText("保存位置：%s" % (task.author_dir or task.settings.get("root_dir", "")))
        self.detail_progress.setStyleSheet(progress_style(task.status))
        active = task.status in ACTIVE_STATUSES and task.status not in TERMINAL_STATUSES
        self.detail_pause_btn.setEnabled(active)
        self.detail_pause_btn.setText("继续" if task.paused else "暂停")
        self.detail_stop_btn.setEnabled(active)
        self.detail_retry_btn.setEnabled(task.status in ("失败", "已停止", "已取消"))
        self.detail_folder_btn.setEnabled(bool(task.author_dir or task.settings.get("root_dir")))

    def _show_failures(self) -> None:
        task = self.tasks.get(self.selected_id)
        if not task or not task.failures:
            return
        FailureListDialog(task, self).exec()

    # ---------- 任务操作 ----------

    def _toggle_pause(self, task_id: int) -> None:
        task = self.tasks.get(task_id)
        if not task or task.removed:
            return
        if task.status in TERMINAL_STATUSES:
            return
        if task.paused:
            self._resume_task(task)
        else:
            self._pause_task(task)

    def _stop_task(self, task_id: int) -> None:
        task = self.tasks.get(task_id)
        if not task or task.removed or task.status in TERMINAL_STATUSES:
            return
        task.paused = False
        task.pause_event.set()
        if not task.in_queue:
            task.status = "已停止"
            self._append_log(task, "任务已停止。")
            self._touch(task, refresh_counts=True)
            return
        task.stop_event.set()
        task.status = "停止中"
        self._append_log(task, "已请求停止，等待当前下载结束…")
        self._touch(task, refresh_counts=True)

    def _stop_selected(self) -> None:
        if self.selected_id:
            self._stop_task(self.selected_id)

    def _pause_task(self, task: DownloadTask) -> None:
        if task.status in TERMINAL_STATUSES:
            return
        task.last_active_status = task.status if task.status != "已暂停" else task.last_active_status
        task.paused = True
        task.pause_event.clear()
        task.status = "已暂停"
        self._append_log(task, "任务已暂停。")
        self._touch(task)

    def _resume_task(self, task: DownloadTask) -> None:
        if task.paused:
            task.paused = False
            task.pause_event.set()
            if not task.in_queue:
                task.status = "排队中"
                task.in_queue = True
                self.manager.add(task)
            else:
                task.status = task.last_active_status or "下载中"
            self._append_log(task, "任务继续。")
            self._touch(task)
            return
        if not task.in_queue and task.status in ("已暂停", "排队中"):
            task.paused = False
            task.pause_event.set()
            task.status = "排队中"
            task.in_queue = True
            self.manager.add(task)
            self._append_log(task, "任务已重新加入队列。")
            self._touch(task)

    def _start_all(self) -> None:
        for task in self.tasks.values():
            if task.removed:
                continue
            if task.paused:
                self._resume_task(task)
            elif task.status == "排队中" and not task.in_queue:
                task.in_queue = True
                self.manager.add(task)
                self._touch(task)

    def _pause_all(self) -> None:
        for task in self.tasks.values():
            if task.removed or task.status in TERMINAL_STATUSES:
                continue
            if not task.paused:
                self._pause_task(task)

    def _retry_task(self, task_id: int) -> None:
        task = self.tasks.get(task_id)
        if not task or task.removed:
            return
        if task.status not in ("失败", "已停止", "已取消"):
            return
        if QMessageBox.question(
            self, "重试任务", "重新开始下载作者 %s 吗？" % (task.author_name or task.author_id)
        ) != QMessageBox.StandardButton.Yes:
            return
        task.stop_event = threading.Event()
        task.pause_event = threading.Event()
        task.pause_event.set()
        task.tag_event = threading.Event()
        task.removed = False
        task.paused = False
        task.tags_cancelled = False
        task.selected_tags = None
        task.status = "排队中"
        task.done = 0
        task.total = 0
        task.phase_text = ""
        task.stats = _task_default_stats()
        task.byte_counter = ByteCounter()
        task.base_bytes = 0
        task.last_bytes = 0
        task.speed = 0
        task.eta_text = ""
        task.started_at = 0
        task.in_queue = True
        task.log_lines.clear()
        task.failures.clear()
        if self.selected_id == task.task_id:
            self.log_view.clear()
        self._append_log(task, "重新开始任务。")
        self.manager.add(task)
        self._touch(task)

    def _open_task_dir(self, task_id: int) -> None:
        task = self.tasks.get(task_id)
        if not task:
            return
        path = task.author_dir or task.settings.get("root_dir", "")
        if path and Path(path).is_dir():
            QDesktopServices.openUrl(QUrl.fromLocalFile(path))
        else:
            QMessageBox.information(self, "目录不存在", "保存目录还没有创建，等任务开始后再试。")

    def _open_selected_dir(self) -> None:
        if self.selected_id:
            self._open_task_dir(self.selected_id)

    def _remove_task(self, task_id: int) -> None:
        task = self.tasks.get(task_id)
        if not task or task.removed:
            return
        if task.status in ACTIVE_STATUSES:
            if QMessageBox.question(
                self, "移除任务", "任务正在运行，停止并移除它吗？"
            ) != QMessageBox.StandardButton.Yes:
                return
        task.removed = True
        task.stop_event.set()
        task.pause_event.set()
        row = self.rows.pop(task_id, None)
        if row is not None:
            self.list_layout.removeWidget(row)
            row.deleteLater()
        self.tasks.pop(task_id, None)
        if self.selected_id == task_id:
            self._clear_selection()
        self._refresh_counts()
        self._apply_filter()
        self._update_empty_state()
        self._save_tasks()

    def _remove_selected(self) -> None:
        if self.selected_id:
            self._remove_task(self.selected_id)

    def _clear_finished(self) -> None:
        for task_id, task in list(self.tasks.items()):
            if task.status in TERMINAL_STATUSES and not task.removed:
                row = self.rows.pop(task_id, None)
                if row is not None:
                    self.list_layout.removeWidget(row)
                    row.deleteLater()
                self.tasks.pop(task_id, None)
        if self.selected_id not in self.tasks:
            self._clear_selection()
        self._refresh_counts()
        self._apply_filter()
        self._update_empty_state()
        self._save_tasks()

    def _toggle_pause_selected(self) -> None:
        if self.selected_id:
            self._toggle_pause(self.selected_id)

    def _retry_selected(self) -> None:
        if self.selected_id:
            self._retry_task(self.selected_id)

    def _open_root_dir(self) -> None:
        path = self.config.get("root_dir", "")
        if path and Path(path).is_dir():
            QDesktopServices.openUrl(QUrl.fromLocalFile(path))
        else:
            QMessageBox.information(self, "目录不存在", "请先在设置中选择保存目录。")

    def _open_settings(self) -> None:
        dialog = SettingsDialog(self, self.config)
        if dialog.exec() == QDialog.DialogCode.Accepted and dialog.saved:
            self.config = dialog.config
            self._update_disk()
            self.statusBar().showMessage("设置已保存。", 3000)

    # ---------- 标签窗口 ----------

    def _open_tag_dialog(self, task_id: int, author: str, tags: dict, total: int) -> None:
        task = self.tasks.get(task_id)
        if not task or task.removed:
            return
        if not tags:
            task.selected_tags = set()
            task.tag_event.set()
            return
        dialog = TagDialog(self, author, tags, total)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            task.selected_tags = dialog.selected or set()
            task.tags_cancelled = False
        else:
            task.selected_tags = None
            task.tags_cancelled = True
        task.tag_event.set()

    # ---------- 队列事件 ----------

    def _pump(self) -> None:
        try:
            for _ in range(200):
                kind, args = self.ui_queue.get_nowait()
                self._handle_event(kind, args)
        except queue.Empty:
            pass

    def _handle_event(self, kind: str, args: tuple) -> None:
        if kind == "log":
            task = self.tasks.get(args[0])
            if task and not task.removed:
                self._append_log(task, str(args[1]))
        elif kind == "status":
            task = self.tasks.get(args[0])
            if task and not task.removed:
                if not task.paused:
                    task.status = str(args[1])
                    if task.status in ("下载中", "扫描作品"):
                        task.last_active_status = task.status
                    if task.status in TERMINAL_STATUSES:
                        task.in_queue = False
                self._touch(task, refresh_counts=True)
        elif kind == "progress":
            task = self.tasks.get(args[0])
            if task and not task.removed:
                task.done, task.total, task.phase_text = int(args[1]), int(args[2]), str(args[3])
                if not task.paused:
                    if task.phase_text.startswith("读取作品信息"):
                        task.status = "扫描作品"
                    elif task.phase_text.startswith("下载作品") or task.phase_text.startswith("准备下载"):
                        task.status = "下载中"
                self._touch(task)
        elif kind == "stats":
            task = self.tasks.get(args[0])
            if task and not task.removed:
                task.stats = dict(args[1])
                self._touch(task)
        elif kind == "author":
            task = self.tasks.get(args[0])
            if task and not task.removed:
                task.author_name = str(args[1])
                self._touch(task)
        elif kind == "author_dir":
            task = self.tasks.get(args[0])
            if task and not task.removed:
                task.author_dir = str(args[1])
                self._touch(task)
        elif kind == "failure":
            task = self.tasks.get(args[0])
            if task and not task.removed:
                self._append_failure(task, args[1], args[2], args[3])
        elif kind == "record_author":
            task = self.tasks.get(args[0])
            if task and not task.removed:
                self._record_author(task)
        elif kind == "tags_ready":
            self._open_tag_dialog(*args)
        elif kind == "done":
            task = self.tasks.get(args[0])
            if task and not task.removed:
                task.in_queue = False
                if task.status not in TERMINAL_STATUSES and not task.paused:
                    task.status = "已停止"
                self._touch(task, refresh_counts=True)
            self._refresh_counts()

    def _append_log(self, task: DownloadTask, message: str) -> None:
        line = "[%s] %s" % (time.strftime("%H:%M:%S"), message)
        task.log_lines.append(line)
        if len(task.log_lines) > 500:
            del task.log_lines[:-500]
        if self.selected_id == task.task_id:
            self.log_view.appendPlainText(line)
            self.log_view.verticalScrollBar().setValue(self.log_view.verticalScrollBar().maximum())
        self._schedule_save()

    def _append_failure(self, task: DownloadTask, work_id, title, reason) -> None:
        task.failures.append({
            "id": str(work_id or ""),
            "title": str(title or ""),
            "reason": str(reason or ""),
        })
        if len(task.failures) > 500:
            del task.failures[:-500]
        self._touch(task)

    def _touch(self, task: DownloadTask, refresh_counts: bool = False) -> None:
        row = self.rows.get(task.task_id)
        if row is not None:
            row.update_from_task(task)
        self._update_detail(task)
        if refresh_counts:
            self._refresh_counts()
            self._apply_filter()
        self._schedule_save()

    # ---------- 速度 / 磁盘 ----------

    def _tick_speed(self) -> None:
        now = time.monotonic()
        elapsed = max(0.2, now - self._last_tick)
        self._last_tick = now
        total_speed = 0.0
        for task in self.tasks.values():
            current = task.downloaded_bytes()
            delta = max(0, current - task.last_bytes)
            task.last_bytes = current
            if task.status == "下载中" and not task.paused:
                task.speed = delta / elapsed
            else:
                task.speed = 0.0
            total_speed += task.speed
            if task.total > 0 and task.done < task.total and task.started_at and not task.paused:
                active_elapsed = max(1.0, time.time() - task.started_at)
                rate = task.done / active_elapsed
                if rate > 0:
                    task.eta_text = format_duration((task.total - task.done) / rate)
                else:
                    task.eta_text = "计算中"
            elif task.status == "下载中":
                task.eta_text = "计算中"
            else:
                task.eta_text = ""
            row = self.rows.get(task.task_id)
            if row is not None:
                row.update_from_task(task)
            if self.selected_id == task.task_id:
                self._update_detail(task)
        self.speed_status.setText("总速度：%s/s" % format_size(total_speed))

    def _update_disk(self) -> None:
        path = self.config.get("root_dir", "")
        try:
            usage = shutil.disk_usage(path if Path(path).exists() else Path.home())
            self.disk_status.setText("磁盘剩余：%s" % format_size(usage.free))
        except OSError:
            self.disk_status.setText("")

    # ---------- 持久化 ----------

    def _schedule_save(self) -> None:
        if not self._loading and not self._closing:
            self._save_timer.start()

    def _save_tasks(self) -> None:
        save_tasks(list(self.tasks.values()))

    # ---------- 关闭 ----------

    def closeEvent(self, event) -> None:
        active = [
            task for task in self.tasks.values()
            if not task.removed and task.in_queue and task.status not in TERMINAL_STATUSES
        ]
        if active:
            answer = QMessageBox.question(
                self,
                "退出下载器",
                "还有 %d 个任务正在进行。\n退出后会保存为「已暂停」，下次启动可以继续。确定退出吗？"
                % len(active),
            )
            if answer != QMessageBox.StandardButton.Yes:
                event.ignore()
                return
        self._save_timer.stop()
        self._save_tasks()
        self._closing = True
        for task in self.tasks.values():
            task.stop_event.set()
            task.pause_event.set()
        self.manager.stop_all()
        self.manager.thread.join(timeout=1.2)
        event.accept()


def main() -> None:
    app = QApplication(sys.argv)
    app.setApplicationName("Pixiv 下载器")
    app.setApplicationVersion(APP_VERSION)
    app.setStyle("Fusion")
    palette = QPalette()
    palette.setColor(QPalette.Window, QColor("#f2f4f7"))
    palette.setColor(QPalette.WindowText, QColor("#1f2329"))
    palette.setColor(QPalette.Base, QColor("#ffffff"))
    palette.setColor(QPalette.AlternateBase, QColor("#fafbfc"))
    palette.setColor(QPalette.Text, QColor("#1f2329"))
    palette.setColor(QPalette.Button, QColor("#ffffff"))
    palette.setColor(QPalette.ButtonText, QColor("#1f2329"))
    palette.setColor(QPalette.ToolTipBase, QColor("#ffffff"))
    palette.setColor(QPalette.ToolTipText, QColor("#1f2329"))
    palette.setColor(QPalette.Highlight, QColor("#2f6bff"))
    palette.setColor(QPalette.HighlightedText, QColor("#ffffff"))
    app.setPalette(palette)
    app.setFont(QFont(FONT, 9))
    window = MainWindow()
    window.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
