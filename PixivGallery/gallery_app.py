"""Pixiv 图库：分类浏览、收藏库与设置界面。"""

from __future__ import annotations

import calendar
import faulthandler
import html as html_module
import json
import os
import random
import re
import struct
import sys
import time
import traceback
import zlib
from pathlib import Path

from PySide6.QtCore import (
    QEvent,
    QMimeData,
    QObject,
    QPoint,
    QPointF,
    QRect,
    QRectF,
    QSize,
    Qt,
    QThread,
    QTimer,
    QUrl,
    Signal,
    qInstallMessageHandler,
)
from PySide6.QtGui import (
    QColor,
    QCursor,
    QFont,
    QFontMetrics,
    QImage,
    QImageReader,
    QKeySequence,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QTextDocument,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFrame,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QListView,
    QMainWindow,
    QMenu,
    QMessageBox,
    QProgressDialog,
    QPushButton,
    QScrollArea,
    QSplitter,
    QStackedWidget,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QTabBar,
    QTableWidget,
    QTableWidgetItem,
    QTextEdit,
    QPlainTextEdit,
    QVBoxLayout,
    QWidget,
    QWidgetAction,
)
from PySide6.QtCore import QRunnable, QThreadPool

from gallery_model import (
    ACTION_DEFS,
    ACTION_LABELS,
    CONFIG_DIR,
    Config,
    DEFAULT_SHORTCUTS,
    INFINITE_RANDOM_FILE,
    InfiniteRandomSession,
    Media,
    ThumbSignals,
    ThumbTask,
    Work,
    apply_favorite_state,
    copy_image_to_favorites,
    copy_work_to_favorites,
    friendly_bindings,
    friendly_token,
    index_favorites,
    index_works,
    load_library_index,
    load_xp_keys,
    remove_favorite_image,
    remove_favorite_work,
    save_library_index,
    save_xp_keys,
    scan_favorites_index,
    scan_library,
    scan_library_incremental,
    load_thumbnail,
    send_to_recycle_bin,
    video_poster,
    work_identity,
)
from gallery_viewer import ImageViewer
import search_utils
from tag_flow import TagEntry, TagFlowList
from tag_taxonomy import (
    apply_overrides,
    build_tag_sections,
    export_tags_csv,
    import_tags_csv,
    infer_tag_sources,
    is_r18_work_tags,
    load_overrides,
    load_sections_cache,
    save_sections_cache,
    save_overrides,
    translation_for,
)

FONT = "Microsoft YaHei UI"
WORK_ROLE = int(Qt.ItemDataRole.UserRole) + 1
THUMB_ROLE = int(Qt.ItemDataRole.UserRole) + 2
FAV_ROLE = int(Qt.ItemDataRole.UserRole) + 3

DAILY_VERSION = 1
DAILY_FILE = CONFIG_DIR / "daily_random.json"
TAG_OVERRIDES_FILE = CONFIG_DIR / "tag_overrides.json"
TAG_SECTIONS_CACHE = CONFIG_DIR / "tag_sections_cache.pkl"
DAILY_CARD_COUNT = 10
DAILY_PICK_LIMIT = 5
DAILY_CATEGORIES = (("normal", "非R18"), ("r18", "R18"))
DAILY_CATEGORY_LABELS = dict(DAILY_CATEGORIES)
INFO_CARD_MAX_WORKS = 20
APP_VERSION = "1.12.0"

_CRASH_LOG_HANDLE = None
_QT_MESSAGE_HANDLER = None


def _install_crash_log() -> None:
    """记录未处理异常与 Qt 致命信息，便于排查闪退。"""
    global _CRASH_LOG_HANDLE, _QT_MESSAGE_HANDLER
    try:
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        _CRASH_LOG_HANDLE = open(
            CONFIG_DIR / "error.log", "a", encoding="utf-8", buffering=1
        )
        faulthandler.enable(_CRASH_LOG_HANDLE, all_threads=True)

        def excepthook(exc_type, exc, tb):
            try:
                _CRASH_LOG_HANDLE.write(
                    "\n[%s] 未处理异常：\n" % time.strftime("%Y-%m-%d %H:%M:%S")
                )
                traceback.print_exception(exc_type, exc, tb, file=_CRASH_LOG_HANDLE)
                _CRASH_LOG_HANDLE.flush()
            except Exception:
                pass
            sys.__excepthook__(exc_type, exc, tb)

        sys.excepthook = excepthook

        def message_handler(mode, context, message):
            try:
                _CRASH_LOG_HANDLE.write("[Qt] %s\n" % message)
                _CRASH_LOG_HANDLE.flush()
            except Exception:
                pass

        _QT_MESSAGE_HANDLER = message_handler
        qInstallMessageHandler(message_handler)
        _CRASH_LOG_HANDLE.write(
            "\n[%s] PixivGallery 启动\n" % time.strftime("%Y-%m-%d %H:%M:%S")
        )
    except Exception:
        pass


def daily_key(work: Work) -> str:
    return work.work_id or work.key


def load_daily_state() -> dict:
    try:
        data = json.loads(DAILY_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"version": DAILY_VERSION, "opened": {}, "days": {}, "last_auto_open": ""}
    if not isinstance(data, dict) or int(data.get("version") or 0) != DAILY_VERSION:
        return {"version": DAILY_VERSION, "opened": {}, "days": {}, "last_auto_open": ""}
    if not isinstance(data.get("opened"), dict):
        data["opened"] = {}
    if not isinstance(data.get("days"), dict):
        data["days"] = {}
    if not isinstance(data.get("last_auto_open"), str):
        data["last_auto_open"] = ""
    return data


def save_daily_state(state: dict) -> None:
    try:
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        payload = dict(state)
        payload["version"] = DAILY_VERSION
        tmp = DAILY_FILE.with_name(DAILY_FILE.name + ".tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, DAILY_FILE)
    except OSError:
        pass


def _daily_candidates(
    works: list[Work],
    state: dict,
    favorites_index: dict[str, set[str]] | None = None,
) -> list[Work]:
    opened = set(state.get("opened") or {})
    favorites = favorites_index or {}
    seen: set[str] = set()
    candidates: list[Work] = []
    for work in works:
        key = daily_key(work)
        if not key or key in seen or not work.media:
            continue
        seen.add(key)
        if key in opened or work.favorite or work.rel in favorites:
            continue
        candidates.append(work)
    return candidates


def _normalize_daily_category(cat) -> dict:
    if not isinstance(cat, dict):
        return {"cards": [], "flipped": []}
    cards_raw = cat.get("cards")
    cards: list[str] = []
    for key in (cards_raw if isinstance(cards_raw, list) else []):
        if isinstance(key, str) and key and key not in cards:
            cards.append(key)
    flipped_raw = cat.get("flipped")
    flipped: list[str] = []
    for key in (flipped_raw if isinstance(flipped_raw, list) else []):
        if isinstance(key, str) and key and key not in flipped:
            flipped.append(key)
    return {"cards": cards, "flipped": flipped}


def _work_in_daily_category(work: Work, category: str) -> bool:
    r18 = is_r18_work_tags(work.tags)
    return r18 if category == "r18" else not r18


def _fill_daily_category(
    cards: list[str],
    flipped: list[str],
    works: list[Work],
    state: dict,
    favorites_index: dict[str, set[str]] | None,
    category: str,
    exclude_keys: set[str],
) -> tuple[list[str], list[str]]:
    cards = list(cards[:DAILY_CARD_COUNT])
    flipped = [key for key in flipped if key in cards]
    if len(cards) >= DAILY_CARD_COUNT:
        return cards, flipped
    have = set(cards) | set(exclude_keys)
    pool = [
        work
        for work in _daily_candidates(works, state, favorites_index)
        if _work_in_daily_category(work, category)
        and daily_key(work) not in have
    ]
    random.shuffle(pool)
    checked = 0
    for work in pool:
        if len(cards) >= DAILY_CARD_COUNT or checked >= 400:
            break
        checked += 1
        if not work.folder.exists():
            continue
        key = daily_key(work)
        if not key or key in have:
            continue
        cards.append(key)
        have.add(key)
    return cards, flipped


def ensure_daily_day(
    works: list[Work],
    state: dict,
    today: str,
    favorites_index: dict[str, set[str]] | None = None,
) -> dict:
    """获取或生成当天非 R18 / R18 两套各 10 张牌（仅本地使用，不与机器人互通）。"""
    works_by_key: dict[str, Work] = {}
    for work in works:
        key = daily_key(work)
        if key:
            works_by_key.setdefault(key, work)

    raw = state["days"].get(today)
    legacy_cards: list[str] = []
    legacy_flipped: list[str] = []
    category_raw: dict = {}
    if isinstance(raw, dict):
        if isinstance(raw.get("categories"), dict):
            category_raw = raw["categories"]
        elif isinstance(raw.get("cards"), list):
            # 兼容旧版扁平牌面（含 15 张共享牌或更早的 10 张本地牌）
            cards_raw = raw.get("cards")
            for key in (cards_raw if isinstance(cards_raw, list) else []):
                if isinstance(key, str) and key:
                    legacy_cards.append(key)
            local_raw = raw.get("local_flipped")
            if isinstance(local_raw, list):
                local_keys = local_raw
            else:
                flipped_raw = raw.get("flipped")
                local_keys = flipped_raw if isinstance(flipped_raw, list) else []
            for key in local_keys:
                if isinstance(key, str) and key:
                    legacy_flipped.append(key)

    normalized = {
        category: _normalize_daily_category(category_raw.get(category))
        for category, _label in DAILY_CATEGORIES
    }

    # 旧版扁平牌按分类拆分到两套牌中，再补足到各 10 张
    if legacy_cards:
        for key in legacy_cards:
            work = works_by_key.get(key)
            if work is None:
                continue
            category = "r18" if is_r18_work_tags(work.tags) else "normal"
            bucket = normalized[category]["cards"]
            if key not in bucket:
                bucket.append(key)
        flipped_set = set(legacy_flipped)
        for category, _label in DAILY_CATEGORIES:
            bucket = normalized[category]
            bucket["flipped"] = [
                key for key in bucket["cards"] if key in flipped_set
            ]

    exclude_keys: set[str] = set()
    for category, _label in DAILY_CATEGORIES:
        bucket = normalized[category]
        valid_cards: list[str] = []
        for key in bucket["cards"]:
            work = works_by_key.get(key)
            if work is None:
                continue
            if not _work_in_daily_category(work, category):
                continue
            if key not in valid_cards:
                valid_cards.append(key)
        bucket["cards"] = valid_cards
        exclude_keys.update(valid_cards)

    for category, _label in DAILY_CATEGORIES:
        bucket = normalized[category]
        cards, flipped = _fill_daily_category(
            bucket["cards"],
            bucket["flipped"],
            works,
            state,
            favorites_index,
            category,
            exclude_keys - set(bucket["cards"]),
        )
        bucket["cards"] = cards
        bucket["flipped"] = flipped
        exclude_keys.update(cards)

    day = {
        "categories": {
            category: normalized[category] for category, _label in DAILY_CATEGORIES
        }
    }
    state["days"][today] = day
    return day


def _day_flipped_keys(day) -> list[str]:
    if not isinstance(day, dict):
        return []
    keys: list[str] = []
    categories = day.get("categories")
    if isinstance(categories, dict):
        for category, _label in DAILY_CATEGORIES:
            cat = categories.get(category)
            if not isinstance(cat, dict):
                continue
            for key in (cat.get("flipped") or []):
                if isinstance(key, str) and key and key not in keys:
                    keys.append(key)
    else:
        for key in (day.get("flipped") or []):
            if isinstance(key, str) and key and key not in keys:
                keys.append(key)
    return keys


STYLE = """
QMainWindow, QWidget#Root, QDialog { background: #f2f4f7; }
QFrame#TopBar, QFrame#Sidebar, QFrame#Panel { background: #ffffff; }
QLabel { color: #1f2329; }
QLabel#Muted { color: #6b7280; }
QLabel#SectionTitle { color: #1f2329; font-weight: bold; }
QPushButton {
    background: #ffffff; border: 1px solid #dde1e6; border-radius: 6px;
    padding: 6px 14px; color: #1f2329;
}
QPushButton:hover { background: #f6f8fa; }
QPushButton:pressed { background: #ffffff; }
QPushButton:disabled { color: #9aa2ad; background: #f6f7f9; }
QPushButton#Segment {
    border: none; background: #eef0f4; color: #3a4048;
    border-radius: 7px; padding: 7px 20px; font-weight: 600;
}
QPushButton#Segment:hover { background: #e6e9ef; }
QPushButton#Segment:checked { background: #2f6bff; color: #ffffff; }
QPushButton#Segment:checked:hover { background: #2f6bff; }
QPushButton#Segment:checked:pressed { background: #2f6bff; }
QPushButton#Segment:pressed { background: #eef0f4; }
QPushButton#Primary { background: #2f6bff; color: #ffffff; border: none; }
QPushButton#Primary:hover { background: #2f6bff; }
QPushButton#Primary:pressed { background: #2f6bff; }
QPushButton#Primary:disabled { background: #aebfe8; color: #ffffff; }
QListWidget, QTreeWidget, QTableWidget { border: none; background: #ffffff; color: #1f2329; alternate-background-color: #fafbfc; }
QListWidget::indicator {
    width: 16px; height: 16px;
    border: 1px solid #b9c2cf; border-radius: 3px;
    background: #ffffff;
}
QListWidget::indicator:checked {
    background: #2f6bff; border: 1px solid #2f6bff;
}
QListWidget::item { padding: 4px 6px; border-radius: 6px; color: #1f2329; }
QListWidget::item:selected { background: #e8efff; color: #1f2329; }
QListWidget::item:hover { background: #f2f5fa; }
QTreeWidget::item { padding: 3px 2px; border-radius: 5px; color: #1f2329; }
QTreeWidget::item:selected { background: #e8efff; color: #1f2329; }
QTabBar { background: #ffffff; }
QTabBar::tab {
    background: transparent; color: #6b7280; padding: 7px 10px;
    border: none; border-bottom: 2px solid transparent;
}
QTabBar::tab:selected { color: #1f2329; border-bottom: 2px solid #2f6bff; font-weight: 600; }
QComboBox {
    background: #ffffff; border: 1px solid #dde1e6; border-radius: 6px;
    padding: 4px 8px; min-width: 130px; color: #1f2329;
}
QComboBox::drop-down { border: none; width: 20px; }
QComboBox QAbstractItemView {
    background: #ffffff; color: #1f2329; border: 1px solid #dde1e6;
    selection-background-color: #e8efff; selection-color: #1f2329;
}
QLineEdit { background: #ffffff; color: #1f2329; border: 1px solid #dde1e6; border-radius: 6px; padding: 6px 8px; }
QGroupBox { color: #1f2329; border: 1px solid #e2e6ec; border-radius: 8px; margin-top: 12px; padding-top: 8px; font-weight: 600; }
QGroupBox::title { subcontrol-origin: margin; left: 12px; padding: 0 4px; }
QTableWidget { gridline-color: #edf0f4; }
QTableWidget::item { color: #1f2329; padding: 4px 6px; }
QTableWidget::item:selected { background: #e8efff; color: #1f2329; }
QHeaderView::section {
    background: #f5f7fa; color: #3a4048; border: none;
    border-bottom: 1px solid #e2e6ec; padding: 6px;
}
QTableCornerButton::section { background: #f5f7fa; border: none; }
QScrollBar:vertical { background: transparent; width: 10px; margin: 2px; }
QScrollBar::handle:vertical { background: #c7ced8; border-radius: 4px; min-height: 30px; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background: transparent; }
QStatusBar { background: #ffffff; border-top: 1px solid #e2e6ec; }
QStatusBar QLabel { color: #6b7280; }
QSplitter::handle { background: #e2e6ec; height: 6px; }
QSplitter::handle:hover { background: #c7d2e3; }
QListWidget { outline: none; }
QMenu { background: #ffffff; border: 1px solid #dde1e6; padding: 4px; }
QMenu::item { padding: 6px 26px 6px 18px; color: #1f2329; }
QMenu::item:selected { background: #e8efff; color: #1f2329; }
QMenu::separator { height: 1px; background: #edf0f4; margin: 4px 8px; }
"""


# ---------------------------------------------------------------- 后台扫描


class ScanWorker(QThread):
    progress = Signal(int)
    done = Signal(list, dict)

    def __init__(
        self,
        roots: list[str],
        index_root: str = "",
        exclude_root: str = "",
        parent=None,
        incremental: bool = False,
        previous_entries: list[dict] | None = None,
        previous_favorites: dict[str, set[str]] | None = None,
    ):
        super().__init__(parent)
        self.roots = list(roots)
        self.index_root = index_root
        self.exclude_root = exclude_root
        self.incremental = bool(incremental)
        self.previous_entries = list(previous_entries or [])
        self.previous_favorites = previous_favorites

    def run(self) -> None:
        if self.incremental:
            works = scan_library_incremental(
                self.roots,
                self.previous_entries,
                favorites_root=self.exclude_root,
                progress=self.progress.emit,
                cancelled=self.isInterruptionRequested,
            )
        else:
            works = scan_library(
                self.roots,
                favorites_root=self.exclude_root,
                progress=self.progress.emit,
                cancelled=self.isInterruptionRequested,
            )
        if self.previous_favorites is not None:
            index = self.previous_favorites
        elif self.index_root:
            index = scan_favorites_index(self.index_root)
        else:
            index = {}
        self.done.emit(works, index)


class IndexWorker(QThread):
    """后台读取索引并转换成作品对象，避免启动时阻塞界面。"""

    done = Signal(object, list, dict)

    def __init__(self, parent=None):
        super().__init__(parent)

    def run(self) -> None:
        data = load_library_index()
        if not isinstance(data, dict):
            self.done.emit(None, [], {})
            return
        self.done.emit(data, index_works(data), index_favorites(data))


# ---------------------------------------------------------------- 缩略图


class ThumbnailManager(QObject):
    loaded = Signal(str, QImage)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.pool = QThreadPool(self)
        self.pool.setMaxThreadCount(4)
        self._pending: set[str] = set()
        self._signals = ThumbSignals(self)
        self._signals.done.connect(self._finished)

    def request(self, key: str, source: Path) -> None:
        if not key or key in self._pending:
            return
        self._pending.add(key)
        self.pool.start(ThumbTask(key, source, self._signals))

    def _finished(self, key: str, image: QImage) -> None:
        self._pending.discard(key)
        self.loaded.emit(key, image)


# ---------------------------------------------------------------- 输入焦点


class CaretCleaner(QObject):
    """点击非文本输入区域时让文本框失焦，避免插入符号持续闪烁。"""

    TEXT_TYPES = (QLineEdit, QTextEdit, QPlainTextEdit)

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Type.MouseButtonPress:
            focus = QApplication.focusWidget()
            if isinstance(focus, self.TEXT_TYPES):
                try:
                    point = event.globalPosition().toPoint()
                except AttributeError:
                    point = QCursor.pos()
                clicked = QApplication.widgetAt(point)
                if clicked is not None and clicked.window() is focus.window():
                    widget = clicked
                    while widget is not None and widget is not focus:
                        widget = widget.parentWidget()
                    if widget is None:
                        focus.clearFocus()
        return super().eventFilter(obj, event)


# ---------------------------------------------------------------- 作品网格


class CheckGrid(QListWidget):
    """自适应换行的多选网格；点击文字与点击勾选框等效。"""

    def __init__(self, parent=None, cell_width: int = 150, cell_height: int = 30):
        super().__init__(parent)
        self.setViewMode(QListView.ViewMode.IconMode)
        self.setFlow(QListView.Flow.LeftToRight)
        self.setWrapping(True)
        self.setResizeMode(QListView.ResizeMode.Adjust)
        self.setMovement(QListView.Movement.Static)
        self.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setUniformItemSizes(True)
        self.setGridSize(QSize(cell_width, cell_height))
        self.setSpacing(2)
        self.setWordWrap(False)
        self.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setStyleSheet(
            "QListWidget { background: #ffffff; border: none; }"
            "QListWidget::item { padding: 2px 4px; border-radius: 6px; color: #1f2329; }"
            "QListWidget::item:hover { background: #f2f5fa; }"
        )
        self.right_click_callback = None

    def viewportEvent(self, event):
        if event.type() == QEvent.Type.MouseButtonRelease and event.button() == Qt.MouseButton.RightButton:
            item = self.itemAt(event.position().toPoint())
            if item is not None and self.right_click_callback:
                self.right_click_callback(item)
                return True
        if event.type() == QEvent.Type.MouseButtonRelease and event.button() == Qt.MouseButton.LeftButton:
            point = event.position().toPoint()
            item = self.itemAt(point)
            if item is not None and item.flags() & Qt.ItemFlag.ItemIsUserCheckable:
                rect = self.visualItemRect(item)
                option = QStyleOptionViewItem()
                option.initFrom(self)
                option.rect = rect
                option.features |= QStyleOptionViewItem.ViewItemFeature.HasCheckIndicator
                option.checkState = item.checkState()
                indicator = self.style().subElementRect(
                    QStyle.SubElement.SE_ItemViewItemCheckIndicator, option, self
                )
                if not indicator.contains(point):
                    item.setCheckState(
                        Qt.CheckState.Unchecked
                        if item.checkState() == Qt.CheckState.Checked
                        else Qt.CheckState.Checked
                    )
                    return True
        return super().viewportEvent(event)


class WorkDelegate(QStyledItemDelegate):
    def sizeHint(self, option, index) -> QSize:
        return QSize(220, 278)

    def paint(self, painter: QPainter, option, index) -> None:
        work: Work = index.data(WORK_ROLE)
        image: QImage = index.data(THUMB_ROLE)
        favorite = bool(index.data(FAV_ROLE))
        if work is None:
            return
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        card = option.rect.adjusted(4, 4, -4, -4)
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        painter.setBrush(QColor("#ffffff"))
        painter.setPen(QPen(QColor("#2f6bff") if selected else QColor("#e2e6ec"), 2 if selected else 1))
        painter.drawRoundedRect(card, 10, 10)

        thumb = QRect(card.left() + 9, card.top() + 9, card.width() - 18, 172)
        path = QPainterPath()
        path.addRoundedRect(QRectF(thumb), 7, 7)
        painter.save()
        painter.setClipPath(path)
        painter.fillRect(thumb, QColor("#f1f3f6"))
        if image is not None and not image.isNull():
            scaled = image.scaled(
                thumb.size(), Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation
            )
            x = thumb.left() + (thumb.width() - scaled.width()) // 2
            y = thumb.top() + (thumb.height() - scaled.height()) // 2
            painter.drawImage(QPoint(x, y), scaled)
        else:
            painter.setPen(QColor("#a7aeb9"))
            painter.setFont(QFont(FONT, 9))
            painter.drawText(thumb, Qt.AlignmentFlag.AlignCenter, "加载中…")
        if work.has_video:
            badge = QRect(thumb.left() + 8, thumb.bottom() - 24, 54, 18)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(0, 0, 0, 150))
            painter.drawRoundedRect(badge, 4, 4)
            painter.setPen(QColor("#ffffff"))
            painter.setFont(QFont(FONT, 7))
            painter.drawText(badge, Qt.AlignmentFlag.AlignCenter, "▶ 动图")
        painter.restore()

        if favorite:
            painter.setFont(QFont("Segoe UI Symbol", 15))
            painter.setPen(QColor("#ff5d73"))
            painter.drawText(
                QRect(thumb.right() - 30, thumb.top() + 2, 26, 26),
                Qt.AlignmentFlag.AlignCenter,
                "♥",
            )

        title_font = QFont(FONT, 9)
        title_font.setBold(True)
        painter.setFont(title_font)
        painter.setPen(QColor("#1f2329"))
        title_rect = QRect(card.left() + 11, thumb.bottom() + 9, card.width() - 22, 20)
        metrics = QFontMetrics(title_font)
        title = metrics.elidedText(work.title, Qt.TextElideMode.ElideRight, title_rect.width())
        painter.drawText(title_rect, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, title)

        meta_font = QFont(FONT, 8)
        painter.setFont(meta_font)
        painter.setPen(QColor("#6b7280"))
        meta_rect = QRect(card.left() + 11, title_rect.bottom() + 2, card.width() - 22, 18)
        meta_metrics = QFontMetrics(meta_font)
        date = work.date or "未知日期"
        meta = "%s · %s · %d 张" % (work.author, date, work.count)
        painter.drawText(
            meta_rect,
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            meta_metrics.elidedText(meta, Qt.TextElideMode.ElideRight, meta_rect.width()),
        )
        painter.restore()


# ---------------------------------------------------------------- 快捷键设置


class KeyCaptureDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("按下新的快捷键")
        self.setModal(True)
        self.setFixedSize(400, 170)
        self.token = ""
        layout = QVBoxLayout(self)
        self.label = QLabel("请按下要绑定的按键，或滚动鼠标滚轮\n快捷键将立即生效")
        self.label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.label.setFont(QFont(FONT, 10))
        layout.addWidget(self.label)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key.Key_Escape:
            self.reject()
            return
        token = QKeySequence(event.keyCombination()).toString(QKeySequence.SequenceFormat.PortableText)
        if token:
            self.token = token
            self.label.setText("已绑定：%s" % friendly_token(token))
            QTimer.singleShot(180, self.accept)
        event.accept()

    def wheelEvent(self, event) -> None:
        delta = event.angleDelta().y()
        if delta == 0:
            return
        modifiers = event.modifiers()
        prefix = ""
        if modifiers & Qt.KeyboardModifier.ControlModifier:
            prefix += "Ctrl+"
        if modifiers & Qt.KeyboardModifier.ShiftModifier:
            prefix += "Shift+"
        if modifiers & Qt.KeyboardModifier.AltModifier:
            prefix += "Alt+"
        self.token = prefix + ("WheelUp" if delta > 0 else "WheelDown")
        self.label.setText("已绑定：%s" % friendly_token(self.token))
        QTimer.singleShot(180, self.accept)
        event.accept()


class BindingDialog(QDialog):
    def __init__(self, action: str, tokens: list[str], all_shortcuts: dict[str, list[str]], parent=None):
        super().__init__(parent)
        self.action = action
        self.tokens = list(tokens)
        self.all_shortcuts = all_shortcuts
        self.setWindowTitle("编辑快捷键 - %s" % ACTION_LABELS.get(action, action))
        self.setModal(True)
        self.resize(430, 380)
        layout = QVBoxLayout(self)
        tip = QLabel("可以为同一个功能绑定多个按键（包括方向键和滚轮）")
        tip.setObjectName("Muted")
        layout.addWidget(tip)
        self.list = QListWidget()
        layout.addWidget(self.list, 1)
        row = QHBoxLayout()
        for text, handler in (
            ("添加按键", self.add_binding),
            ("修改选中", self.edit_binding),
            ("删除选中", self.remove_binding),
            ("恢复默认", self.reset_binding),
        ):
            button = QPushButton(text)
            button.clicked.connect(handler)
            row.addWidget(button)
        layout.addLayout(row)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.refresh()

    def refresh(self) -> None:
        self.list.clear()
        for token in self.tokens:
            self.list.addItem(friendly_token(token))
        if self.tokens:
            self.list.setCurrentRow(0)

    def _conflict(self, token: str) -> str:
        for action, tokens in self.all_shortcuts.items():
            if action == self.action:
                continue
            if token in tokens:
                return ACTION_LABELS.get(action, action)
        return ""

    def _capture(self) -> str:
        dialog = KeyCaptureDialog(self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            token = dialog.token
            if not token or token in self.tokens:
                return ""
            conflict = self._conflict(token)
            if conflict:
                QMessageBox.warning(self, "快捷键冲突", "「%s」已经被「%s」使用。" % (friendly_token(token), conflict))
                return ""
            return token
        return ""

    def add_binding(self) -> None:
        token = self._capture()
        if token:
            self.tokens.append(token)
            self.refresh()

    def edit_binding(self) -> None:
        row = self.list.currentRow()
        token = self._capture()
        if token and row >= 0:
            self.tokens[row] = token
            self.refresh()

    def remove_binding(self) -> None:
        row = self.list.currentRow()
        if row >= 0:
            self.tokens.pop(row)
            self.refresh()

    def reset_binding(self) -> None:
        self.tokens = list(DEFAULT_SHORTCUTS.get(self.action, []))
        self.refresh()


# ---------------------------------------------------------------- 设置窗口


class PermanentTagDialog(QDialog):
    """手动维护永久禁用的 Tag。"""

    def __init__(self, tags: list[str], parent=None):
        super().__init__(parent)
        self.setWindowTitle("永久禁用 Tag")
        self.setModal(True)
        self.resize(480, 430)
        self.tags = sorted({str(tag).strip() for tag in tags if str(tag).strip()}, key=str.casefold)
        layout = QVBoxLayout(self)
        hint = QLabel(
            "这里添加的 Tag 不会出现在 Tag 选择中，包含这些 Tag 的作品也不会显示。\n"
            "关闭设置窗口前需要点「保存」才会生效。"
        )
        hint.setObjectName("Muted")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        self.list = QListWidget()
        layout.addWidget(self.list, 1)
        input_row = QHBoxLayout()
        self.input = QLineEdit()
        self.input.setPlaceholderText("输入 Tag，多个可用逗号分隔")
        self.input.returnPressed.connect(self.add_tags)
        add = QPushButton("添加")
        add.clicked.connect(self.add_tags)
        input_row.addWidget(self.input, 1)
        input_row.addWidget(add)
        layout.addLayout(input_row)
        bottom = QHBoxLayout()
        remove = QPushButton("删除选中")
        remove.clicked.connect(self.remove_selected)
        bottom.addWidget(remove)
        bottom.addStretch(1)
        close = QPushButton("关闭")
        close.clicked.connect(self.accept)
        bottom.addWidget(close)
        layout.addLayout(bottom)
        self.refresh()

    def refresh(self) -> None:
        self.list.clear()
        self.list.addItems(self.tags)

    def add_tags(self) -> None:
        parts = [part.strip() for part in re.split(r"[,，\n、]+", self.input.text()) if part.strip()]
        for tag in parts:
            if tag not in self.tags:
                self.tags.append(tag)
        self.tags.sort(key=str.casefold)
        self.input.clear()
        self.refresh()

    def remove_selected(self) -> None:
        for item in self.list.selectedItems():
            tag = item.text()
            if tag in self.tags:
                self.tags.remove(tag)
        self.refresh()


class SettingsDialog(QDialog):
    def __init__(self, config: Config, parent=None, start_tab: int = 0):
        super().__init__(parent)
        self.setWindowTitle("设置")
        self.resize(700, 620)
        self.roots = list(config.library_roots)
        self.favorites = config.favorites_root
        self.shortcuts = {key: list(value) for key, value in config.shortcuts.items()}
        self.blocked_tags = list(config.blocked_tags)
        self.background_refresh = bool(config.background_refresh)

        layout = QVBoxLayout(self)
        self.tabs = QTabBar()
        self.tabs.addTab("图库路径")
        self.tabs.addTab("快捷键")
        self.tabs.setCurrentIndex(start_tab)
        layout.addWidget(self.tabs)
        self.stack = QStackedWidget()
        layout.addWidget(self.stack, 1)
        self.stack.addWidget(self._build_paths_tab())
        self.stack.addWidget(self._build_shortcuts_tab())
        self.stack.setCurrentIndex(start_tab)
        self.tabs.currentChanged.connect(self.stack.setCurrentIndex)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("保存")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _build_paths_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 10, 0, 0)
        group = QGroupBox("图库路径（可添加多个）")
        group_layout = QHBoxLayout(group)
        self.roots_list = QListWidget()
        self.roots_list.addItems(self.roots)
        group_layout.addWidget(self.roots_list, 1)
        side = QVBoxLayout()
        add = QPushButton("添加文件夹")
        remove = QPushButton("移除选中")
        add.clicked.connect(self.add_root)
        remove.clicked.connect(self.remove_root)
        side.addWidget(add)
        side.addWidget(remove)
        side.addStretch(1)
        group_layout.addLayout(side)
        layout.addWidget(group, 1)

        fav_group = QGroupBox("收藏库路径")
        fav_layout = QHBoxLayout(fav_group)
        self.fav_edit = QLineEdit(self.favorites)
        self.fav_edit.setReadOnly(True)
        choose = QPushButton("选择…")
        clear = QPushButton("清除")
        choose.clicked.connect(self.choose_favorites)
        clear.clicked.connect(lambda: self.fav_edit.setText(""))
        fav_layout.addWidget(self.fav_edit, 1)
        fav_layout.addWidget(choose)
        fav_layout.addWidget(clear)
        layout.addWidget(fav_group)

        blocked_group = QGroupBox("永久禁用 Tag")
        blocked_layout = QHBoxLayout(blocked_group)
        self.blocked_label = QLabel("")
        self.blocked_label.setObjectName("Muted")
        self.blocked_label.setWordWrap(True)
        blocked_layout.addWidget(self.blocked_label, 1)
        manage = QPushButton("管理…")
        manage.clicked.connect(self.manage_blocked_tags)
        blocked_layout.addWidget(manage)
        layout.addWidget(blocked_group)
        self.update_blocked_label()

        self.background_check = QCheckBox(
            "启动时在后台检查图库更新（只对比文件夹时间，不读取图片）"
        )
        self.background_check.setChecked(self.background_refresh)
        self.background_check.toggled.connect(self._set_background_refresh)
        layout.addWidget(self.background_check)

        note = QLabel(
            "收藏时会按原目录结构复制到收藏库；收藏库不要与图库路径相同。\n"
            "快捷键在「快捷键」页修改，方向键和滚轮也可以自定义。"
        )
        note.setObjectName("Muted")
        note.setWordWrap(True)
        layout.addWidget(note)
        return page

    def update_blocked_label(self) -> None:
        if not self.blocked_tags:
            self.blocked_label.setText("未设置永久禁用 Tag")
            return
        preview = "、".join(self.blocked_tags[:8])
        if len(self.blocked_tags) > 8:
            preview += " …"
        self.blocked_label.setText("已禁用 %d 个：%s" % (len(self.blocked_tags), preview))

    def _set_background_refresh(self, checked: bool) -> None:
        self.background_refresh = bool(checked)

    def manage_blocked_tags(self) -> None:
        dialog = PermanentTagDialog(self.blocked_tags, self)
        dialog.exec()
        self.blocked_tags = list(dialog.tags)
        self.update_blocked_label()

    def _build_shortcuts_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 10, 0, 0)
        tip = QLabel("双击一行也可以编辑；每个功能可以绑定多个按键和滚轮方向。")
        tip.setObjectName("Muted")
        layout.addWidget(tip)
        self.table = QTableWidget(len(ACTION_DEFS), 3)
        self.table.setHorizontalHeaderLabels(["功能", "当前快捷键", "操作"])
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(34)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self.table.cellDoubleClicked.connect(lambda row, column: self.edit_shortcut(row))
        layout.addWidget(self.table, 1)
        reset_all = QPushButton("全部恢复默认")
        reset_all.clicked.connect(self.reset_all_shortcuts)
        layout.addWidget(reset_all, alignment=Qt.AlignmentFlag.AlignLeft)
        self.refresh_shortcuts()
        return page

    def refresh_shortcuts(self) -> None:
        self.table.setRowCount(len(ACTION_DEFS))
        for row, (action, label) in enumerate(ACTION_DEFS):
            item = QTableWidgetItem(label)
            self.table.setItem(row, 0, item)
            binding = QTableWidgetItem(friendly_bindings(self.shortcuts.get(action, [])))
            self.table.setItem(row, 1, binding)
            button = QPushButton("编辑")
            button.setFixedHeight(26)
            button.clicked.connect(lambda checked=False, current=action: self.edit_shortcut_action(current))
            self.table.setCellWidget(row, 2, button)

    def edit_shortcut(self, row: int) -> None:
        if 0 <= row < len(ACTION_DEFS):
            self.edit_shortcut_action(ACTION_DEFS[row][0])

    def edit_shortcut_action(self, action: str) -> None:
        dialog = BindingDialog(action, self.shortcuts.get(action, []), self.shortcuts, self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self.shortcuts[action] = dialog.tokens
            self.refresh_shortcuts()

    def reset_all_shortcuts(self) -> None:
        self.shortcuts = {key: list(value) for key, value in DEFAULT_SHORTCUTS.items()}
        self.refresh_shortcuts()

    def add_root(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "选择图库路径")
        if folder:
            folder = os.path.normpath(folder)
            if folder not in self.roots:
                self.roots.append(folder)
                self.roots_list.addItem(folder)

    def remove_root(self) -> None:
        row = self.roots_list.currentRow()
        if row >= 0:
            self.roots_list.takeItem(row)
            self.roots.pop(row)

    def choose_favorites(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "选择收藏库路径")
        if folder:
            self.fav_edit.setText(os.path.normpath(folder))

    def accept(self) -> None:
        favorites = self.fav_edit.text().strip()
        favorites = os.path.normpath(favorites) if favorites else ""
        lib_keys = {os.path.normcase(os.path.abspath(root)) for root in self.roots}
        if favorites:
            fav_key = os.path.normcase(os.path.abspath(favorites))
            if fav_key in lib_keys:
                QMessageBox.warning(self, "路径冲突", "收藏库不能与图库路径相同。")
                return
            for root in self.roots:
                root_key = os.path.normcase(os.path.abspath(root))
                if root_key.startswith(fav_key + os.sep):
                    QMessageBox.warning(self, "路径冲突", "图库路径不能放在收藏库里面。")
                    return
        self.favorites = favorites
        super().accept()


# ---------------------------------------------------------------- 主窗口


class WorkInfoDialog(QDialog):
    def __init__(self, work: Work, parent=None):
        super().__init__(parent)
        self.work = work
        self.setWindowTitle("作品信息")
        self.setModal(True)
        self.resize(660, 470)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(18, 18, 18, 18)
        layout.setSpacing(18)

        cover = QLabel()
        cover.setFixedSize(300, 300)
        cover.setAlignment(Qt.AlignmentFlag.AlignCenter)
        cover.setStyleSheet("background: #f1f3f6; border: 1px solid #e2e6ec; border-radius: 8px;")
        if work.media:
            image = load_thumbnail(work.media[0].path, 360)
            if not image.isNull():
                cover.setPixmap(
                    QPixmap.fromImage(image).scaled(
                        292, 292,
                        Qt.AspectRatioMode.KeepAspectRatio,
                        Qt.TransformationMode.SmoothTransformation,
                    )
                )
        layout.addWidget(cover, 0, Qt.AlignmentFlag.AlignTop)

        info = QVBoxLayout()
        info.setSpacing(8)
        title = QLabel(work.title)
        title.setFont(QFont(FONT, 14, QFont.Weight.Bold))
        title.setWordWrap(True)
        title.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        info.addWidget(title)

        author = work.author
        if work.author_id:
            author = "%s（ID %s）" % (author, work.author_id)
        fields = [
            ("作者", author),
            ("发布日期", work.date or "未知"),
            ("作品 ID", work.work_id or "未知"),
            ("Tag", "、".join(work.tags) if work.tags else "无"),
        ]
        for name, value in fields:
            row = QHBoxLayout()
            label = QLabel(name)
            label.setFixedWidth(70)
            label.setStyleSheet("color: #6b7280;")
            row.addWidget(label)
            value_label = QLabel(value)
            value_label.setWordWrap(True)
            value_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            row.addWidget(value_label, 1)
            info.addLayout(row)
        info.addStretch(1)
        hint = QLabel("右键窗口任意位置可复制作品信息")
        hint.setStyleSheet("color: #6b7280; font-size: 8pt;")
        info.addWidget(hint, alignment=Qt.AlignmentFlag.AlignRight)
        close_btn = QPushButton("关闭")
        close_btn.clicked.connect(self.accept)
        info.addWidget(close_btn, alignment=Qt.AlignmentFlag.AlignRight)
        layout.addLayout(info, 1)

        self.installEventFilter(self)
        for child in self.findChildren(QWidget):
            child.installEventFilter(self)

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Type.ContextMenu:
            self._show_copy_menu(event.globalPos())
            return True
        return super().eventFilter(watched, event)

    def _show_copy_menu(self, global_pos: QPoint) -> None:
        menu = QMenu(self)
        copy_action = menu.addAction("复制作品信息")
        chosen = menu.exec(global_pos)
        if chosen != copy_action:
            return
        parent = self.parent()
        if parent is not None and hasattr(parent, "_copy_work_info"):
            parent._copy_work_info([self.work], self.work)


class DailyCard(QFrame):
    """每日随机的一张牌：背面朝上，左键翻开；正面显示作品信息图。"""

    left_clicked = Signal(object, object)
    right_clicked = Signal(object, object)
    double_clicked = Signal(object)
    CARD_WIDTH = 250
    CARD_HEIGHT = 168

    def __init__(self, key: str, parent=None):
        super().__init__(parent)
        self.key = key
        self.work: Work | None = None
        self.face_up = False
        self.pending = False
        self.selected = False
        self.locked = False
        self._face: QPixmap | None = None
        self.setFixedSize(self.CARD_WIDTH, self.CARD_HEIGHT)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setMouseTracking(True)
        self.setToolTip("未翻开 · 左键翻开")

    def set_face(self, work: Work, pixmap: QPixmap) -> None:
        self.work = work
        self.face_up = True
        self._face = pixmap
        self.setToolTip(
            "%s\n%s\n双击查看作品 · 右键菜单 · Ctrl/Shift 多选" % (work.title, work.author)
        )
        self.update()

    def set_pending(self, pending: bool) -> None:
        self.pending = bool(pending)
        self.update()

    def set_selected(self, selected: bool) -> None:
        self.selected = bool(selected) and self.face_up
        self.update()

    def set_locked(self, locked: bool) -> None:
        self.locked = bool(locked)
        self.update()

    def enterEvent(self, event):
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.left_clicked.emit(self, event.modifiers())
            event.accept()
            return
        if event.button() == Qt.MouseButton.RightButton:
            self.right_clicked.emit(self, event.globalPosition().toPoint())
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.face_up:
            self.double_clicked.emit(self)
            event.accept()
            return
        super().mouseDoubleClickEvent(event)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(4, 4, self.width() - 8, self.height() - 8)
        if self.face_up:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor("#ffffff"))
            painter.drawRoundedRect(rect, 10, 10)
            if self._face is not None:
                x = rect.x() + (rect.width() - self._face.width()) / 2.0
                y = rect.y() + (rect.height() - self._face.height()) / 2.0
                painter.drawPixmap(QPointF(x, y), self._face)
            border = QColor("#e3b85a") if self.pending else QColor("#d7dee6")
            if self.selected:
                border = QColor("#2f6bff")
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(border, 3 if (self.pending or self.selected) else 1))
            painter.drawRoundedRect(rect, 10, 10)
        else:
            gradient = QLinearGradient(rect.topLeft(), rect.bottomRight())
            gradient.setColorAt(0.0, QColor("#24566f"))
            gradient.setColorAt(1.0, QColor("#102a3a"))
            path = QPainterPath()
            path.addRoundedRect(rect, 10, 10)
            painter.save()
            painter.setClipPath(path)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(gradient)
            painter.drawRect(rect)
            painter.setPen(QPen(QColor(255, 255, 255, 16), 1))
            offset = -self.height()
            while offset < self.width():
                painter.drawLine(
                    QPointF(offset, 0),
                    QPointF(offset + self.height(), self.height()),
                )
                offset += 18
            painter.restore()
            painter.setPen(QColor("#e3b85a"))
            painter.setFont(QFont("Segoe UI", 40, QFont.Weight.Bold))
            painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, "?")
            painter.setPen(QColor("#8fa9b5"))
            painter.setFont(QFont(FONT, 8))
            painter.drawText(
                QRectF(rect.x(), rect.bottom() - 24, rect.width(), 18),
                Qt.AlignmentFlag.AlignCenter,
                "每日随机",
            )
            border = QColor("#e3b85a") if self.pending else QColor("#3d6a7d")
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(border, 3 if self.pending else 1))
            painter.drawRoundedRect(rect, 10, 10)
            if self.locked:
                painter.setBrush(QColor(0, 0, 0, 90))
                painter.setPen(Qt.PenStyle.NoPen)
                painter.drawRoundedRect(rect, 10, 10)
        if self.pending or self.selected:
            accent = QColor("#2f6bff") if self.selected else QColor("#e3b85a")
            glyph = QColor("#ffffff") if self.selected else QColor("#17313d")
            center = QPointF(rect.right() - 16, rect.top() + 16)
            painter.setBrush(accent)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawEllipse(center, 10, 10)
            painter.setPen(QPen(glyph, 2))
            painter.drawLine(
                QPointF(center.x() - 4, center.y()),
                QPointF(center.x() - 1, center.y() + 3),
            )
            painter.drawLine(
                QPointF(center.x() - 1, center.y() + 3),
                QPointF(center.x() + 5, center.y() - 4),
            )
        if self.underMouse():
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(QColor(255, 255, 255, 50), 1))
            painter.drawRoundedRect(rect.adjusted(1, 1, -1, -1), 10, 10)


class DailyRandomDialog(QDialog):
    """每日随机作品：非 R18 与 R18 各 10 张牌，每类本地最多翻开 5 张。"""

    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.today = time.strftime("%Y-%m-%d")
        self.category = "normal"
        self.setWindowTitle("每日随机作品")
        self.setModal(False)
        self.resize(1380, 590)
        self.setMinimumSize(1150, 520)
        self.move(window.frameGeometry().center() - self.rect().center())
        self.setStyleSheet(
            "QDialog { background: #17313d; }"
            "QWidget#DailyBoard { background: transparent; }"
            "QLabel { color: #e8eef1; background: transparent; }"
            "QLabel#DailyTitle { color: #f4e7c3; font-size: 20px; font-weight: 700; }"
            "QLabel#DailyDate { color: #9fb4bd; font-size: 10pt; }"
            "QLabel#DailyCounter { color: #f4e7c3; font-size: 12pt; font-weight: 600; }"
            "QLabel#DailyHint { color: #a9bcc4; font-size: 9pt; }"
            "QLabel#DailyStatus { color: #e3b85a; font-size: 9pt; }"
            "QLabel#DailyEmpty { color: #a9bcc4; font-size: 12pt; }"
            "QPushButton { background: #244a5a; color: #eaf1f4;"
            " border: 1px solid #3a6273; border-radius: 8px; padding: 7px 18px; }"
            "QPushButton:hover { background: #2d5a6c; }"
            "QPushButton:disabled { color: #7d949e; background: #1e3b47;"
            " border-color: #2a4a57; }"
            "QPushButton#Category { background: #1f4353; color: #cfe0e7;"
            " border: 1px solid #3a6273; border-radius: 8px; padding: 6px 16px; }"
            "QPushButton#Category:hover { background: #2a5668; }"
            "QPushButton#Category:checked { background: #d9b25f; color: #1d2c33;"
            " border: 1px solid #e6c77e; font-weight: 700; }"
            "QPushButton#Gold { background: #d9b25f; color: #1d2c33;"
            " border: 1px solid #e6c77e; font-weight: 700; }"
            "QPushButton#Gold:hover { background: #e6c26f; }"
            "QPushButton#Gold:disabled { background: #5a5137; color: #9c9376;"
            " border-color: #6b6045; }"
        )

        self.state = load_daily_state()
        works = list(window.library_works or window.works or [])
        self.works_by_key: dict[str, Work] = {}
        for work in works:
            key = daily_key(work)
            if key:
                self.works_by_key.setdefault(key, work)
        self.pending: set[str] = set()
        self.selected_keys: set[str] = set()
        self._anchor: str | None = None
        self._select_anchor: str | None = None
        self._face_cache: dict[str, QPixmap] = {}
        self._cards: dict[str, DailyCard] = {}
        self.category_buttons: dict[str, QPushButton] = {}
        self._load_state()
        self._status_timer = QTimer(self)
        self._status_timer.setSingleShot(True)
        self._status_timer.timeout.connect(lambda: self.status_label.setText(""))

        self._build_ui()
        self._render_cards()

    def _load_state(self) -> None:
        state = load_daily_state()
        works = list(self.works_by_key.values())
        day = ensure_daily_day(works, state, self.today, self.window.favorites_index)
        self.state = state
        self.day = day
        self._apply_category_arrays()
        save_daily_state(self.state)

    def _current_category_state(self) -> dict:
        categories = self.day.setdefault("categories", {})
        cat = categories.get(self.category)
        if not isinstance(cat, dict):
            cat = {"cards": [], "flipped": []}
            categories[self.category] = cat
        return cat

    def _apply_category_arrays(self) -> None:
        cat = self._current_category_state()
        self.card_keys = [
            key for key in (cat.get("cards") or [])
            if key in self.works_by_key
        ][:DAILY_CARD_COUNT]
        self.flipped = [
            key for key in (cat.get("flipped") or []) if key in self.card_keys
        ]
        self.max_picks = min(DAILY_PICK_LIMIT, len(self.card_keys))
        self.pending = {
            key for key in self.pending if key in self.card_keys and key not in self.flipped
        }
        self.selected_keys = {
            key for key in self.selected_keys if key in self.flipped
        }

    def _switch_category(self, category: str) -> None:
        if category not in DAILY_CATEGORY_LABELS or category == self.category:
            return
        self.category = category
        self.pending.clear()
        self.selected_keys.clear()
        self._anchor = None
        self._select_anchor = None
        self._apply_category_arrays()
        for key, button in self.category_buttons.items():
            button.setChecked(key == self.category)
        self._set_status("")
        self._render_cards()

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 20, 24, 18)
        layout.setSpacing(14)

        header = QHBoxLayout()
        title = QLabel("每日随机作品")
        title.setObjectName("DailyTitle")
        header.addWidget(title)
        date_label = QLabel(self.today)
        date_label.setObjectName("DailyDate")
        header.addWidget(date_label)
        header.addSpacing(12)
        category_group = QButtonGroup(self)
        category_group.setExclusive(True)
        for category, label in DAILY_CATEGORIES:
            button = QPushButton(label)
            button.setObjectName("Category")
            button.setCheckable(True)
            button.setChecked(category == self.category)
            button.clicked.connect(
                lambda _checked=False, key=category: self._switch_category(key)
            )
            category_group.addButton(button)
            self.category_buttons[category] = button
            header.addWidget(button)
        header.addStretch(1)
        self.counter_label = QLabel("")
        self.counter_label.setObjectName("DailyCounter")
        header.addWidget(self.counter_label)
        layout.addLayout(header)

        self.hint_label = QLabel("")
        self.hint_label.setObjectName("DailyHint")
        self.hint_label.setWordWrap(True)
        layout.addWidget(self.hint_label)

        board = QWidget()
        board.setObjectName("DailyBoard")
        self._grid = QGridLayout(board)
        self._grid.setContentsMargins(0, 0, 0, 0)
        self._grid.setHorizontalSpacing(14)
        self._grid.setVerticalSpacing(14)
        self._grid.setAlignment(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop)
        layout.addWidget(board, 1)

        footer = QHBoxLayout()
        footer.setSpacing(10)
        self.status_label = QLabel("")
        self.status_label.setObjectName("DailyStatus")
        footer.addWidget(self.status_label, 1)
        self.flip_selected_btn = QPushButton("翻开选中")
        self.flip_selected_btn.setObjectName("Gold")
        self.flip_selected_btn.clicked.connect(self._flip_pending)
        self.view_btn = QPushButton("查看随机作品")
        self.view_btn.clicked.connect(self._view_daily_works)
        history_btn = QPushButton("历史记录")
        history_btn.clicked.connect(self.window.open_flip_history)
        close_btn = QPushButton("关闭")
        close_btn.clicked.connect(self.close)
        footer.addWidget(self.flip_selected_btn)
        footer.addWidget(self.view_btn)
        footer.addWidget(history_btn)
        footer.addWidget(close_btn)
        layout.addLayout(footer)

    def _face_pixmap(self, key: str) -> QPixmap:
        cached = self._face_cache.get(key)
        if cached is not None:
            return cached
        work = self.works_by_key.get(key)
        if work is None:
            return QPixmap()
        image = self.window._work_info_card([work], work)
        pixmap = QPixmap.fromImage(image).scaled(
            DailyCard.CARD_WIDTH - 14,
            DailyCard.CARD_HEIGHT - 14,
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        self._face_cache[key] = pixmap
        return pixmap

    def _render_cards(self) -> None:
        while self._grid.count():
            item = self._grid.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        self._cards.clear()

        if not self.card_keys:
            empty = QLabel("没有可抽取的作品\n可能都已经收藏或翻开过了")
            empty.setObjectName("DailyEmpty")
            empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self._grid.addWidget(empty, 0, 0, 1, 5)
            self._update_footer()
            return

        for index, key in enumerate(self.card_keys):
            work = self.works_by_key[key]
            card = DailyCard(key)
            if key in self.flipped:
                card.set_face(work, self._face_pixmap(key))
                card.set_selected(key in self.selected_keys)
            else:
                card.set_locked(len(self.flipped) >= self.max_picks)
                card.set_pending(key in self.pending)
            card.left_clicked.connect(self._on_card_left)
            card.right_clicked.connect(self._on_card_right)
            card.double_clicked.connect(self._on_card_double)
            self._grid.addWidget(card, index // 5, index % 5)
            self._cards[key] = card
        self._update_footer()

    def _update_footer(self) -> None:
        count = len(self.flipped)
        label = DAILY_CATEGORY_LABELS.get(self.category, self.category)
        self.counter_label.setText(
            "%s · 已翻开 %d / %d" % (label, count, self.max_picks)
        )
        if not self.card_keys:
            self.hint_label.setText("今天没有可抽取的作品。")
        elif count >= self.max_picks:
            self.hint_label.setText(
                "今天的 %d 张%s牌已选好。左键选中、Ctrl/Shift 多选后双击查看、"
                "右键使用菜单，或关闭界面。" % (count, label)
            )
        else:
            self.hint_label.setText(
                "左键翻开一张牌；按住 Ctrl/Shift 选择多张后点「翻开选中」。"
                "非R18 与 R18 各自每天 10 张牌、各最多翻 %d 张。"
                % self.max_picks
            )
        self.flip_selected_btn.setEnabled(bool(self.pending) and count < self.max_picks)
        self.view_btn.setEnabled(count > 0)

    def _refresh_pending(self) -> None:
        for key, card in self._cards.items():
            card.set_pending(bool(self.pending) and key in self.pending and not card.face_up)
        self.flip_selected_btn.setEnabled(
            bool(self.pending) and len(self.flipped) < self.max_picks
        )

    def _set_status(self, text: str) -> None:
        self.status_label.setText(text)
        self._status_timer.start(2600)

    def _pending_in_card_order(self) -> list[str]:
        return [key for key in self.card_keys if key in self.pending and key not in self.flipped]

    def _refresh_selected(self) -> None:
        self.selected_keys = {key for key in self.selected_keys if key in self.flipped}
        for key, card in self._cards.items():
            card.set_selected(card.face_up and key in self.selected_keys)

    def _select_face_up(self, card: DailyCard, modifiers) -> None:
        """正面牌：左键单选、Ctrl 切换、Shift 范围多选。"""
        ctrl = bool(modifiers & Qt.KeyboardModifier.ControlModifier)
        shift = bool(modifiers & Qt.KeyboardModifier.ShiftModifier)
        face_keys = [key for key in self.card_keys if key in self.flipped]
        if shift and self._select_anchor is not None:
            if self._select_anchor in face_keys and card.key in face_keys:
                start = face_keys.index(self._select_anchor)
                end = face_keys.index(card.key)
                lo, hi = sorted((start, end))
                self.selected_keys = set(face_keys[lo:hi + 1])
                self._refresh_selected()
                return
        if ctrl:
            if card.key in self.selected_keys:
                self.selected_keys.discard(card.key)
            else:
                self.selected_keys.add(card.key)
        else:
            self.selected_keys = {card.key}
        self._select_anchor = card.key
        self._refresh_selected()

    def _on_card_left(self, card: DailyCard, modifiers) -> None:
        if card.face_up:
            self._select_face_up(card, modifiers)
            return
        if len(self.flipped) >= self.max_picks:
            self._set_status("今天的 %d 张已经选满，明天再来吧。" % self.max_picks)
            return
        ctrl = bool(modifiers & Qt.KeyboardModifier.ControlModifier)
        shift = bool(modifiers & Qt.KeyboardModifier.ShiftModifier)
        if ctrl or shift:
            if shift and self._anchor is not None:
                open_keys = [key for key in self.card_keys if key not in self.flipped]
                if self._anchor in open_keys and card.key in open_keys:
                    start = open_keys.index(self._anchor)
                    end = open_keys.index(card.key)
                    lo, hi = sorted((start, end))
                    self.pending = set(open_keys[lo:hi + 1])
                    remaining = self.max_picks - len(self.flipped)
                    if len(self.pending) > remaining:
                        self.pending = set(
                            [key for key in self.card_keys if key in self.pending][:remaining]
                        )
                        self._set_status("最多只能再选 %d 张。" % remaining)
                    self._refresh_pending()
                    return
            if card.key in self.pending:
                self.pending.discard(card.key)
            else:
                remaining = self.max_picks - len(self.flipped)
                if len(self.pending) >= remaining:
                    self._set_status("最多只能再选 %d 张。" % remaining)
                    return
                self.pending.add(card.key)
            self._anchor = card.key
            self._refresh_pending()
            return
        self._flip_cards([card.key])

    def _flip_pending(self) -> None:
        keys = self._pending_in_card_order()
        if not keys:
            return
        self._flip_cards(keys)

    def _flip_cards(self, keys: list[str]) -> None:
        remaining = self.max_picks - len(self.flipped)
        requested = list(keys)
        skipped = [key for key in requested if key in self.flipped]
        keys = [
            key
            for key in requested
            if key in self.card_keys and key not in self.flipped
        ][:max(0, remaining)]
        if not keys:
            if skipped:
                self._set_status("这张牌已经翻过了。")
            else:
                self._set_status("没有可以翻开的牌。")
            self._render_cards()
            return
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            for key in keys:
                self._face_pixmap(key)
        finally:
            QApplication.restoreOverrideCursor()
        for key in keys:
            if key not in self.flipped:
                self.flipped.append(key)
            self.state["opened"].setdefault(key, self.today)
        self.pending.clear()
        self._anchor = None
        cat = self._current_category_state()
        cat["cards"] = list(self.card_keys)
        cat["flipped"] = list(self.flipped)
        self.day["categories"][self.category] = cat
        self.state["days"][self.today] = self.day
        save_daily_state(self.state)
        self._render_cards()

    def _daily_works(self) -> list[Work]:
        """按牌面从左到右、从上到下的顺序返回已翻开的作品，供连播使用。"""
        return [
            self.works_by_key[key]
            for key in self.card_keys
            if key in self.flipped and key in self.works_by_key
        ]

    def _on_card_right(self, card: DailyCard, global_pos) -> None:
        if not card.face_up or card.work is None:
            return
        if card.key not in self.selected_keys:
            self.selected_keys = {card.key}
            self._select_anchor = card.key
            self._refresh_selected()
        works = [
            self.works_by_key[key]
            for key in self.card_keys
            if key in self.selected_keys and key in self.works_by_key
        ]
        if not works:
            works = [card.work]
        self.window.show_work_context_menu(works, card.work, global_pos)
        missing = [
            key
            for key in self.selected_keys
            if key in self.works_by_key and not self.works_by_key[key].folder.exists()
        ]
        if missing:
            self._drop_cards(missing)

    def _drop_cards(self, keys: list[str]) -> None:
        keys = {key for key in keys if key}
        if not keys:
            return
        for key in keys:
            if key in self.flipped:
                self.flipped.remove(key)
            if key in self.card_keys:
                self.card_keys.remove(key)
            self.pending.discard(key)
            self.selected_keys.discard(key)
            self._face_cache.pop(key, None)
            self.state["opened"].setdefault(key, self.today)
        self._refill_cards()
        cat = self._current_category_state()
        cat["cards"] = list(self.card_keys)
        cat["flipped"] = list(self.flipped)
        self.day["categories"][self.category] = cat
        self.state["days"][self.today] = self.day
        save_daily_state(self.state)
        self.max_picks = min(DAILY_PICK_LIMIT, len(self.card_keys))
        self._render_cards()

    def _refill_cards(self) -> None:
        """删除作品导致牌变少时，用同类作品补足到 10 张。"""
        missing = DAILY_CARD_COUNT - len(self.card_keys)
        if missing <= 0:
            return
        favorite_index = self.window.favorites_index or {}
        opened = set(self.state.get("opened") or {})
        have = set(self.card_keys)
        candidates: list[str] = []
        for key, work in self.works_by_key.items():
            if key in have or key in opened:
                continue
            if not work.media or work.favorite or work.rel in favorite_index:
                continue
            if not _work_in_daily_category(work, self.category):
                continue
            if not work.folder.exists():
                continue
            candidates.append(key)
        random.shuffle(candidates)
        self.card_keys.extend(candidates[:missing])

    def _on_card_double(self, card: DailyCard) -> None:
        if not card.face_up or card.work is None:
            return
        works = self._daily_works()
        if not works:
            return
        index = works.index(card.work) if card.work in works else 0
        self.window.open_viewer_for(works, index)

    def _view_daily_works(self) -> None:
        works = self._daily_works()
        if works:
            self.window.open_viewer_for(works, 0)


WEEKDAYS = ("周一", "周二", "周三", "周四", "周五", "周六", "周日")


def _weekday_text(date_text: str) -> str:
    try:
        return WEEKDAYS[time.strptime(date_text, "%Y-%m-%d").tm_wday]
    except ValueError:
        return ""


class FlipHistoryCard(QFrame):
    """翻牌记录里的一张作品卡：缩略图 + 标题，双击查看。"""

    double_clicked = Signal(object)

    def __init__(self, work: Work, parent=None):
        super().__init__(parent)
        self.work = work
        self.setObjectName("HistoryCard")
        self.setFixedWidth(152)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip("%s\n%s\n双击查看" % (work.title, work.author))
        self.setStyleSheet(
            "QFrame#HistoryCard { background: #ffffff; border-radius: 8px; }"
        )
        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        layout.setSpacing(5)

        self.thumb = QLabel("…")
        self.thumb.setFixedSize(140, 140)
        self.thumb.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.thumb.setStyleSheet(
            "background: #f2f4f7; border-radius: 8px; color: #9aa2ad; font-size: 9pt;"
        )
        layout.addWidget(self.thumb)

        title = QLabel(
            QFontMetrics(QFont(FONT, 9)).elidedText(
                work.title, Qt.TextElideMode.ElideRight, 136
            )
        )
        title.setFixedWidth(140)
        title.setStyleSheet("color: #1f2329; font-size: 9pt;")
        layout.addWidget(title)

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.double_clicked.emit(self.work)
            event.accept()
            return
        super().mouseDoubleClickEvent(event)


class FlipHistoryDialog(QDialog):
    """按日期倒序排列的竖版翻牌纪年表。"""

    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.setWindowTitle("翻牌记录")
        self.setModal(False)
        self.resize(1100, 760)
        self.setMinimumSize(1080, 560)
        self._thumb_labels: dict[str, QLabel] = {}
        self.window.thumbs.loaded.connect(self._on_thumb_loaded)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 20, 24, 18)
        layout.setSpacing(12)

        header = QHBoxLayout()
        title_box = QVBoxLayout()
        title_box.setSpacing(2)
        title = QLabel("翻牌记录")
        title.setObjectName("SectionTitle")
        title_box.addWidget(title)
        self.sub_label = QLabel("")
        self.sub_label.setObjectName("Muted")
        title_box.addWidget(self.sub_label)
        header.addLayout(title_box)
        header.addStretch(1)
        close_btn = QPushButton("关闭")
        close_btn.clicked.connect(self.close)
        header.addWidget(close_btn)
        layout.addLayout(header)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.container = QWidget()
        self.entries = QVBoxLayout(self.container)
        self.entries.setContentsMargins(0, 2, 8, 0)
        self.entries.setSpacing(0)
        self.scroll.setWidget(self.container)
        layout.addWidget(self.scroll, 1)
        self.reload()

    def reload(self) -> None:
        while self.entries.count():
            item = self.entries.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        self._thumb_labels.clear()

        state = load_daily_state()
        works_by_key: dict[str, Work] = {}
        for work in list(self.window.library_works or self.window.works or []):
            works_by_key.setdefault(daily_key(work), work)

        rows: list[tuple[str, list[Work], int]] = []
        for date, day in sorted((state.get("days") or {}).items(), reverse=True):
            if not isinstance(day, dict):
                continue
            flipped = _day_flipped_keys(day)
            if not flipped:
                continue
            works = [works_by_key[key] for key in flipped if key in works_by_key]
            rows.append((date, works, len(flipped) - len(works)))

        total = sum(len(works) for _, works, _ in rows)
        if rows:
            self.sub_label.setText("共 %d 天 · 翻开 %d 张" % (len(rows), total))
        else:
            self.sub_label.setText("")

        if not rows:
            empty = QLabel("还没有翻牌记录\n每天在「每日随机」里翻开作品后，会在这里留下记录")
            empty.setObjectName("Muted")
            empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self.entries.addWidget(empty)
            self.entries.addStretch(1)
            return

        today = time.strftime("%Y-%m-%d")
        for date, works, missing in rows:
            self.entries.addWidget(self._build_entry(date, works, missing, today))
        self.entries.addStretch(1)

    def _build_entry(
        self, date: str, works: list[Work], missing: int, today: str
    ) -> QWidget:
        entry = QWidget()
        row = QHBoxLayout(entry)
        row.setContentsMargins(0, 0, 0, 12)
        row.setSpacing(12)

        rail = QWidget()
        rail.setFixedWidth(168)
        rail_layout = QHBoxLayout(rail)
        rail_layout.setContentsMargins(0, 0, 0, 0)
        rail_layout.setSpacing(8)

        info = QVBoxLayout()
        info.setContentsMargins(0, 0, 0, 0)
        info.setSpacing(2)
        date_text = date + (" · 今天" if date == today else "")
        date_label = QLabel(date_text)
        date_label.setStyleSheet(
            "font-weight: 700; font-size: 11pt; color: #1f2329;"
        )
        info.addWidget(date_label)
        meta_parts = []
        weekday = _weekday_text(date)
        if weekday:
            meta_parts.append(weekday)
        meta_parts.append("翻开 %d 张" % len(works))
        if missing:
            meta_parts.append("%d 张已不在图库" % missing)
        meta = QLabel("　".join(meta_parts))
        meta.setObjectName("Muted")
        meta.setWordWrap(True)
        info.addWidget(meta)
        info.addStretch(1)
        rail_layout.addLayout(info, 1)

        node = QVBoxLayout()
        node.setContentsMargins(0, 0, 0, 0)
        node.setSpacing(0)
        dot = QLabel("●")
        dot.setStyleSheet("color: #2f6bff; font-size: 10pt;")
        dot.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        node.addWidget(dot)
        line = QFrame()
        line.setFrameShape(QFrame.Shape.VLine)
        line.setStyleSheet("color: #dbe2ea;")
        node.addWidget(line, 1, Qt.AlignmentFlag.AlignHCenter)
        rail_layout.addLayout(node)
        row.addWidget(rail)

        card = QFrame()
        card.setObjectName("DayCard")
        card.setStyleSheet(
            "QFrame#DayCard { background: #ffffff; border: 1px solid #e6eaf0;"
            " border-radius: 10px; }"
        )
        grid = QGridLayout(card)
        grid.setContentsMargins(12, 12, 12, 12)
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(10)
        if works:
            for index, work in enumerate(works):
                item = FlipHistoryCard(work)
                item.double_clicked.connect(
                    lambda clicked, day_works=list(works): self._open_work(
                        day_works, clicked
                    )
                )
                grid.addWidget(item, index // 5, index % 5)
                source = self.window._cover_path(work)
                if source is not None:
                    self._thumb_labels[work.key] = item.thumb
                    self.window.thumbs.request(work.key, source)
                else:
                    item.thumb.setText("无图")
        else:
            empty = QLabel("这些作品已不在图库中")
            empty.setObjectName("Muted")
            grid.addWidget(empty, 0, 0)
        grid.setColumnStretch(5, 1)
        row.addWidget(card, 1)
        return entry

    def _open_work(self, works: list[Work], work: Work) -> None:
        if work not in works:
            return
        self.window.open_viewer_for(list(works), works.index(work))

    def _on_thumb_loaded(self, key: str, image: QImage) -> None:
        label = self._thumb_labels.pop(key, None)
        if label is None or image.isNull():
            return
        pixmap = QPixmap.fromImage(image).scaled(
            label.size(),
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        label.setPixmap(pixmap)


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.config = Config()
        apply_overrides(load_overrides(TAG_OVERRIDES_FILE))
        self.mode = "library"
        self.library_works: list[Work] = []
        self.favorites_works: list[Work] | None = None
        self.xp_works: list[Work] | None = None
        self.xp_keys: set[str] = load_xp_keys()
        self.works: list[Work] = []
        self.filtered: list[Work] = []
        self.favorites_index: dict[str, set[str]] = {}
        self._infinite_session: InfiniteRandomSession | None = None
        self.selected_authors: set[str] = set()
        self.selected_groups: dict[str, list[str]] = {}
        self.disabled_tags: set[str] = set()
        self.tag_match_all = True
        self.filters_dirty = False
        self._author_items: dict[str, QListWidgetItem] = {}
        self._tag_items: dict[str, TagEntry] = {}
        self._tag_counts: dict[str, int] = {}
        self._tag_inferred: dict[str, str] = {}
        self._tag_sections: list[dict] = []
        self._author_search_timer = QTimer(self)
        self._author_search_timer.setSingleShot(True)
        self._author_search_timer.setInterval(160)
        self._author_search_timer.timeout.connect(self.filter_author_items)
        self._tag_search_timer = QTimer(self)
        self._tag_search_timer.setSingleShot(True)
        self._tag_search_timer.setInterval(160)
        self._tag_search_timer.timeout.connect(self.filter_tag_items)
        self._apply_timer = QTimer(self)
        self._apply_timer.setSingleShot(True)
        self._apply_timer.setInterval(220)
        self._apply_timer.timeout.connect(self.apply_filter)
        self._tag_panel_height = 150
        self.tag_expanded = True
        self.sort_key = "date_desc"
        self.worker: ScanWorker | None = None
        self.startup_worker: IndexWorker | None = None
        self._startup_index: dict | None = None
        self.scan_mode = "library"
        self.scan_incremental = False
        self._index_ready = False
        self.progress_dialog: QProgressDialog | None = None
        self.viewer: ImageViewer | None = None
        self.daily_dialog: DailyRandomDialog | None = None
        self.flip_history_dialog: FlipHistoryDialog | None = None
        self._item_by_key: dict[str, QListWidgetItem] = {}
        self._thumb_cache: dict[str, QImage] = {}
        self._loaded_order: list[str] = []
        self._populate_timer = QTimer(self)
        self._populate_timer.setInterval(10)
        self._populate_timer.timeout.connect(self._populate_step)
        self._populate_works: list[Work] = []
        self._populate_index = 0
        self._index_timer = QTimer(self)
        self._index_timer.setSingleShot(True)
        self._index_timer.setInterval(1500)
        self._index_timer.timeout.connect(self._save_index)
        self._thumb_timer = QTimer(self)
        self._thumb_timer.setSingleShot(True)
        self._thumb_timer.setInterval(70)
        self._thumb_timer.timeout.connect(self.request_visible_thumbs)

        self.thumbs = ThumbnailManager(self)
        self.thumbs.loaded.connect(self.on_thumb_loaded)

        self.setWindowTitle("Pixiv 图库 v%s" % APP_VERSION)
        self.resize(1440, 900)
        self.setMinimumSize(1100, 720)
        self.build_ui()
        self.update_status()
        QTimer.singleShot(60, self.startup_load)

    # ---------------------------------------------------------------- 界面

    def build_ui(self) -> None:
        root = QWidget()
        root.setObjectName("Root")
        self.setCentralWidget(root)
        outer = QVBoxLayout(root)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        top = QFrame()
        top.setObjectName("TopBar")
        top.setFixedHeight(62)
        top_layout = QHBoxLayout(top)
        top_layout.setContentsMargins(22, 10, 18, 10)
        top_layout.setSpacing(12)
        title = QLabel("Pixiv 图库")
        title.setFont(QFont(FONT, 15, QFont.Weight.Bold))
        top_layout.addWidget(title)
        top_layout.addSpacing(16)

        self.library_btn = QPushButton("图库")
        self.favorites_btn = QPushButton("收藏库")
        self.xp_btn = QPushButton("XP图库")
        self.xp_btn.setToolTip("只显示标记为「符合XP」的作品")
        for button in (self.library_btn, self.favorites_btn, self.xp_btn):
            button.setObjectName("Segment")
            button.setCheckable(True)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.library_btn.setChecked(True)
        self.mode_group = QButtonGroup(self)
        self.mode_group.setExclusive(True)
        self.mode_group.addButton(self.library_btn)
        self.mode_group.addButton(self.favorites_btn)
        self.mode_group.addButton(self.xp_btn)
        self.library_btn.clicked.connect(lambda: self.switch_mode("library"))
        self.favorites_btn.clicked.connect(lambda: self.switch_mode("favorites"))
        self.xp_btn.clicked.connect(lambda: self.switch_mode("xp"))
        top_layout.addWidget(self.library_btn)
        top_layout.addWidget(self.favorites_btn)
        top_layout.addWidget(self.xp_btn)
        top_layout.addStretch(1)

        self.refresh_btn = QPushButton("刷新")
        self.settings_btn = QPushButton("设置")
        self.infinite_btn = QPushButton("无限随机")
        self.infinite_btn.setToolTip("按随机顺序连续播放全部图库作品，一轮全部播完后再开始下一轮")
        self.range_random_btn = QPushButton("范围随机")
        self.range_random_btn.setToolTip(
            "从当前筛选结果中按随机顺序连续播放，一轮全部播完后再重新洗牌"
        )
        self.daily_btn = QPushButton("每日随机")
        self.daily_btn.setToolTip("查看今天的随机作品")
        self.history_btn = QPushButton("翻牌记录")
        self.history_btn.setToolTip("按日期查看每天翻开过的作品")
        self.export_authors_btn = QPushButton("导出作者")
        self.export_authors_btn.setToolTip("把所有作者导出为 TXT，可导入 Pixiv 下载器")
        self.refresh_btn.clicked.connect(self.refresh_current)
        self.settings_btn.clicked.connect(self.open_settings)
        self.infinite_btn.clicked.connect(self.open_infinite_random)
        self.range_random_btn.clicked.connect(self.open_range_random)
        self.daily_btn.clicked.connect(self.open_daily_random)
        self.history_btn.clicked.connect(self.open_flip_history)
        self.export_authors_btn.clicked.connect(self.export_authors)
        top_layout.addWidget(self.history_btn)
        top_layout.addWidget(self.export_authors_btn)
        top_layout.addWidget(self.infinite_btn)
        top_layout.addWidget(self.range_random_btn)
        top_layout.addWidget(self.daily_btn)
        top_layout.addWidget(self.refresh_btn)
        top_layout.addWidget(self.settings_btn)
        outer.addWidget(top)

        tabs_bar = QFrame()
        tabs_bar.setObjectName("TopBar")
        tabs_bar.setFixedHeight(42)
        tabs_layout = QHBoxLayout(tabs_bar)
        tabs_layout.setContentsMargins(22, 0, 18, 0)
        self.view_tabs = QTabBar()
        self.view_tabs.setUsesScrollButtons(False)
        self.view_tabs.addTab("作品")
        self.view_tabs.addTab("作者")
        self.view_tabs.currentChanged.connect(self.on_view_tab_changed)
        tabs_layout.addWidget(self.view_tabs)
        tabs_layout.addStretch(1)
        outer.addWidget(tabs_bar)

        self.view_stack = QStackedWidget()
        outer.addWidget(self.view_stack, 1)
        self._build_works_page()
        self._build_author_page()
        self.view_stack.addWidget(self.works_page)
        self.view_stack.addWidget(self.author_page)

        self.status_label = QLabel("")
        self.statusBar().addWidget(self.status_label, 1)

    def _build_works_page(self) -> None:
        page = QWidget()
        page.setObjectName("Root")
        layout = QVBoxLayout(page)
        layout.setContentsMargins(18, 12, 18, 12)
        layout.setSpacing(8)

        header = QHBoxLayout()
        self.filter_label = QLabel("全部作品")
        self.filter_label.setFont(QFont(FONT, 11, QFont.Weight.Bold))
        self.count_label = QLabel("0 个作品")
        self.count_label.setObjectName("Muted")
        header.addWidget(self.filter_label)
        header.addSpacing(10)
        header.addWidget(self.count_label)
        self.clear_btn = QPushButton("清除筛选")
        self.clear_btn.setVisible(False)
        self.clear_btn.clicked.connect(lambda: self.apply_filter(reset=True))
        header.addWidget(self.clear_btn)
        header.addStretch(1)
        header.addWidget(QLabel("排序"))
        self.sort_box = QComboBox()
        self.sort_box.addItem("日期（新→旧）", "date_desc")
        self.sort_box.addItem("日期（旧→新）", "date_asc")
        self.sort_box.addItem("标题", "title")
        self.sort_box.addItem("作者", "author")
        self.sort_box.currentIndexChanged.connect(self.on_sort_changed)
        header.addWidget(self.sort_box)
        layout.addLayout(header)

        self.chip_scroll = QScrollArea()
        self.chip_scroll.setWidgetResizable(True)
        self.chip_scroll.setFixedHeight(48)
        self.chip_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.chip_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.chip_scroll.setStyleSheet("QScrollArea { background: #f2f4f7; border: none; }")
        self.chip_widget = QWidget()
        self.chip_widget.setStyleSheet("background: #f2f4f7;")
        self.chip_layout = QHBoxLayout(self.chip_widget)
        self.chip_layout.setContentsMargins(0, 0, 0, 0)
        self.chip_layout.setSpacing(6)
        self.chip_scroll.setWidget(self.chip_widget)
        layout.addWidget(self.chip_scroll)

        date_row = QHBoxLayout()
        date_row.setSpacing(6)
        date_row.addWidget(QLabel("日期"))
        self.year_combo = QComboBox()
        self.month_combo = QComboBox()
        self.day_combo = QComboBox()
        for label, combo in (("年", self.year_combo), ("月", self.month_combo), ("日", self.day_combo)):
            tag = QLabel(label)
            date_row.addWidget(tag)
            date_row.addWidget(combo)
        self.year_combo.setMinimumWidth(96)
        self.month_combo.setMinimumWidth(86)
        self.day_combo.setMinimumWidth(76)
        date_row.addStretch(1)
        date_row.addWidget(QLabel("日在「空」时只看年月"))
        for combo in (self.year_combo, self.month_combo, self.day_combo):
            combo.currentIndexChanged.connect(self.on_date_part_changed)
        self.day_combo.setEnabled(False)

        self.content_stack = QStackedWidget()
        self.grid = QListWidget()
        self.grid.setViewMode(QListView.ViewMode.IconMode)
        self.grid.setResizeMode(QListView.ResizeMode.Adjust)
        self.grid.setMovement(QListView.Movement.Static)
        self.grid.setSpacing(6)
        self.grid.setUniformItemSizes(True)
        self.grid.setGridSize(QSize(220, 278))
        self.grid.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.grid.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.grid.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.grid.setItemDelegate(WorkDelegate(self.grid))
        self.grid.setStyleSheet("QListWidget { background: #f2f4f7; } QListWidget::item { background: transparent; }")
        self.grid.itemDoubleClicked.connect(self.open_item)
        self.grid.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.grid.customContextMenuRequested.connect(self.show_work_menu)
        self.grid.verticalScrollBar().valueChanged.connect(lambda value: self._thumb_timer.start())
        self.grid.viewport().installEventFilter(self)
        self.content_stack.addWidget(self.grid)

        self.empty = QWidget()
        empty_layout = QVBoxLayout(self.empty)
        empty_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty_title = QLabel("还没有图库")
        self.empty_title.setFont(QFont(FONT, 14, QFont.Weight.Bold))
        self.empty_title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty_hint = QLabel("添加一个包含作品文件夹的图库路径开始浏览")
        self.empty_hint.setObjectName("Muted")
        self.empty_hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty_btn = QPushButton("添加图库路径")
        self.empty_btn.setObjectName("Primary")
        self.empty_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.empty_btn.clicked.connect(self.open_settings)
        empty_layout.addWidget(self.empty_title)
        empty_layout.addSpacing(6)
        empty_layout.addWidget(self.empty_hint)
        empty_layout.addSpacing(14)
        empty_layout.addWidget(self.empty_btn, alignment=Qt.AlignmentFlag.AlignCenter)
        self.content_stack.addWidget(self.empty)

        bottom = QWidget()
        bottom_layout = QVBoxLayout(bottom)
        bottom_layout.setContentsMargins(0, 0, 0, 0)
        bottom_layout.setSpacing(8)
        bottom_layout.addLayout(date_row)
        bottom_layout.addWidget(self.content_stack, 1)

        self.works_splitter = QSplitter(Qt.Orientation.Vertical)
        self.works_splitter.setChildrenCollapsible(False)
        self.works_splitter.setHandleWidth(6)
        self.tag_panel = self._build_tag_panel()
        self.works_splitter.addWidget(self.tag_panel)
        self.works_splitter.addWidget(bottom)
        self.works_splitter.setStretchFactor(0, 0)
        self.works_splitter.setStretchFactor(1, 1)
        self.works_splitter.setSizes([self._tag_panel_height, 560])
        layout.addWidget(self.works_splitter, 1)
        self.works_page = page

    def _build_author_page(self) -> None:
        page = QWidget()
        page.setObjectName("Root")
        layout = QVBoxLayout(page)
        layout.setContentsMargins(22, 16, 22, 16)
        layout.setSpacing(10)
        title = QLabel("按作者筛选")
        title.setFont(QFont(FONT, 14, QFont.Weight.Bold))
        layout.addWidget(title)
        hint = QLabel("可多选；不选任何作者表示全部。支持直接输入、拼音全拼、拼音首字母和模糊匹配。")
        hint.setObjectName("Muted")
        layout.addWidget(hint)

        search_row = QHBoxLayout()
        self.author_search = QLineEdit()
        self.author_search.setPlaceholderText("搜索作者，例如：月见 / yuejian / yj")
        self.author_search.textChanged.connect(lambda text: self._author_search_timer.start())
        search_row.addWidget(self.author_search, 1)
        self.author_selected_label = QLabel("已选 0 位作者")
        self.author_selected_label.setObjectName("Muted")
        search_row.addWidget(self.author_selected_label)
        layout.addLayout(search_row)

        tools = QHBoxLayout()
        for text, handler in (
            ("全选当前", lambda: self.check_visible(self.author_list, True)),
            ("取消全选", lambda: self.check_visible(self.author_list, False)),
            ("反选", lambda: self.check_visible(self.author_list, None)),
        ):
            button = QPushButton(text)
            button.clicked.connect(handler)
            tools.addWidget(button)
        tools.addStretch(1)
        view_btn = QPushButton("查看作品")
        view_btn.setObjectName("Primary")
        view_btn.clicked.connect(lambda: self.view_tabs.setCurrentIndex(0))
        tools.addWidget(view_btn)
        layout.addLayout(tools)

        self.author_list = CheckGrid(page, cell_width=150, cell_height=32)
        self.author_list.itemChanged.connect(self.on_author_item_changed)
        layout.addWidget(self.author_list, 1)
        self.author_result_label = QLabel("")
        self.author_result_label.setObjectName("Muted")
        layout.addWidget(self.author_result_label)
        self.author_page = page

    def _build_tag_panel(self) -> QFrame:
        panel = QFrame()
        panel.setObjectName("Panel")
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(10, 6, 10, 6)
        layout.setSpacing(4)

        header = QHBoxLayout()
        header.setSpacing(8)
        self.tag_toggle_btn = QPushButton("Tag 筛选 ▾")
        self.tag_toggle_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.tag_toggle_btn.setStyleSheet(
            "QPushButton { border: none; background: transparent; color: #1f2329;"
            " font-weight: 600; padding: 2px 4px; }"
            "QPushButton:hover { color: #2f6bff; }"
            "QPushButton:pressed { color: #1f2329; }"
        )
        self.tag_toggle_btn.clicked.connect(self.toggle_tag_panel)
        self.tag_toggle_btn.setToolTip("点击原作品名称筛选该作品；点左侧三角展开角色；右键禁用分组")
        header.addWidget(self.tag_toggle_btn)
        self.tag_selected_label = QLabel("未选择分组（全部）")
        self.tag_selected_label.setObjectName("Muted")
        header.addWidget(self.tag_selected_label)
        self.tag_search = QLineEdit()
        self.tag_search.setPlaceholderText("搜索原作品 / 角色，例如：明日方舟 / arknights")
        self.tag_search.textChanged.connect(lambda text: self._tag_search_timer.start())
        header.addWidget(self.tag_search, 1)
        header.addWidget(QLabel("匹配"))
        self.tag_mode_box = QComboBox()
        self.tag_mode_box.addItem("同时包含全部", True)
        self.tag_mode_box.addItem("满足任意一个", False)
        self.tag_mode_box.currentIndexChanged.connect(self.on_tag_mode_changed)
        header.addWidget(self.tag_mode_box)
        self.tag_export_btn = QPushButton("导出 Tag")
        self.tag_export_btn.setToolTip("导出图库全部 Tag、分类和中文翻译为 CSV，可编辑后重新导入")
        self.tag_export_btn.clicked.connect(self.export_tags)
        header.addWidget(self.tag_export_btn)
        self.tag_import_btn = QPushButton("导入分类")
        self.tag_import_btn.setToolTip("导入编辑过的 Tag CSV，应用自定义分类与中文翻译")
        self.tag_import_btn.clicked.connect(self.import_tags)
        header.addWidget(self.tag_import_btn)
        self.tag_result_label = QLabel("")
        self.tag_result_label.setObjectName("Muted")
        header.addWidget(self.tag_result_label)
        layout.addLayout(header)

        self.tag_list = TagFlowList(panel)
        self.tag_list.tag_clicked.connect(self.on_tag_clicked)
        self.tag_list.tag_right_clicked.connect(self.on_tag_right_click)
        layout.addWidget(self.tag_list, 1)
        return panel

    def toggle_tag_panel(self) -> None:
        sizes = self.works_splitter.sizes()
        total = sum(sizes) if sizes else 700
        if self.tag_expanded:
            if sizes and sizes[0] > 60:
                self._tag_panel_height = sizes[0]
            self.tag_list.hide()
            self.tag_expanded = False
            self.tag_toggle_btn.setText("Tag 筛选 ▸")
            self.works_splitter.setSizes([44, max(220, total - 44)])
        else:
            self.tag_list.show()
            self.tag_expanded = True
            self.tag_toggle_btn.setText("Tag 筛选 ▾")
            height = max(120, self._tag_panel_height)
            self.works_splitter.setSizes([height, max(220, total - height)])

    # ---------------------------------------------------------------- 数据加载

    def startup_load(self) -> None:
        if self.startup_worker and self.startup_worker.isRunning():
            return
        if not self.config.library_roots:
            self.works = []
            self.filtered = []
            self.rebuild_categories()
            self.apply_filter(reset=True)
            self.show_empty("还没有图库", "添加一个包含作品文件夹的图库路径开始浏览", "添加图库路径")
            self.update_status()
            return
        self.startup_worker = IndexWorker(self)
        self.startup_worker.done.connect(self.on_startup_index_ready)
        self.startup_worker.finished.connect(self.on_startup_worker_finished)
        self.status_label.setText("正在加载图库…")
        self.startup_worker.start()

    def on_startup_index_ready(self, data, works: list[Work], index: dict[str, set[str]]) -> None:
        if not isinstance(data, dict) or not self._index_matches(data):
            self.start_library_scan()
            return
        self._startup_index = data
        self.favorites_index = index
        self._index_ready = True
        apply_favorite_state(works, self.favorites_index)
        self.library_works = works
        self.xp_works = None
        if self.mode == "xp":
            self.set_source(self._xp_source_works())
        else:
            self.set_source(works)
        cached = self._startup_index
        self._startup_index = None
        if self.config.background_refresh and cached:
            self.start_background_refresh(cached)
        else:
            self.status_label.setText("已从本地索引加载 %d 个作品" % len(works))
        self._schedule_daily_auto_open()

    def on_startup_worker_finished(self) -> None:
        if self.startup_worker:
            self.startup_worker.deleteLater()
            self.startup_worker = None

    def _index_matches(self, data: dict) -> bool:
        roots = [os.path.normpath(str(root)) for root in (data.get("library_roots") or [])]
        expected = [os.path.normpath(str(root)) for root in self.config.library_roots]
        if roots != expected:
            return False
        favorites = os.path.normpath(self.config.favorites_root) if self.config.favorites_root else ""
        return str(data.get("favorites_root") or "") == favorites

    def start_background_refresh(self, cached: dict) -> None:
        if self.worker and self.worker.isRunning():
            return
        self.scan_mode = "library"
        self.scan_incremental = True
        self.worker = ScanWorker(
            self.config.library_roots,
            exclude_root=self.config.favorites_root,
            parent=self,
            incremental=True,
            previous_entries=list(cached.get("works") or []),
            previous_favorites=dict(self.favorites_index),
        )
        self.worker.progress.connect(self.on_background_progress)
        self.worker.done.connect(self.on_scan_done)
        self.worker.finished.connect(self.on_worker_finished)
        self.status_label.setText("正在后台检查图库更新…")
        self.worker.start()

    def on_background_progress(self, count: int) -> None:
        self.status_label.setText("正在后台检查图库更新…已检查 %d 个文件夹" % count)

    @staticmethod
    def _works_signature(works: list[Work]) -> tuple:
        return tuple(
            (
                work.key, work.title, work.author, work.date, tuple(work.tags),
                work.work_id, len(work.media), bool(work.favorite),
            )
            for work in works
        )

    @staticmethod
    def _tag_digest(works: list[Work]) -> int:
        value = 0
        for work in works:
            data = ("\x1f".join(work.tags) + "\x1e" + work.key).encode("utf-8", "ignore")
            value = zlib.crc32(data, value)
        return value

    def _save_index(self) -> None:
        if not self._index_ready or not self.config.library_roots:
            return
        save_library_index(
            self.library_works,
            self.config.library_roots,
            self.config.favorites_root,
            self.favorites_index,
        )

    def start_library_scan(self) -> None:
        if not self.config.library_roots:
            self.works = []
            self.filtered = []
            self.rebuild_categories()
            self.apply_filter(reset=True)
            self.show_empty("还没有图库", "添加一个包含作品文件夹的图库路径开始浏览", "添加图库路径")
            self.update_status()
            return
        self.start_scan(
            self.config.library_roots,
            index_root=self.config.favorites_root,
            exclude_root=self.config.favorites_root,
            mode="library",
        )

    def start_scan(self, roots: list[str], index_root: str = "", exclude_root: str = "", mode: str = "library") -> None:
        if self.worker and self.worker.isRunning():
            return
        self.scan_mode = mode
        self.scan_incremental = False
        self.worker = ScanWorker(roots, index_root, exclude_root, self)
        self.progress_dialog = QProgressDialog("正在扫描图库…", "取消", 0, 0, self)
        self.progress_dialog.setWindowTitle("扫描中")
        self.progress_dialog.setMinimumDuration(250)
        self.progress_dialog.setWindowModality(Qt.WindowModality.WindowModal)
        self.progress_dialog.setAutoClose(False)
        self.progress_dialog.setAutoReset(False)
        self.progress_dialog.canceled.connect(self.cancel_scan)
        self.worker.progress.connect(self.on_scan_progress)
        self.worker.done.connect(self.on_scan_done)
        self.worker.finished.connect(self.on_worker_finished)
        self.set_busy(True)
        self.worker.start()

    def cancel_scan(self) -> None:
        if self.worker and self.worker.isRunning():
            self.worker.requestInterruption()
            if self.progress_dialog:
                self.progress_dialog.setLabelText("正在停止扫描…")

    def on_scan_progress(self, count: int) -> None:
        if self.progress_dialog:
            self.progress_dialog.setLabelText("正在扫描图库…已检查 %d 个文件夹" % count)

    def on_scan_done(self, works: list[Work], index: dict[str, set[str]]) -> None:
        incremental = self.scan_incremental
        if self.worker and self.worker.isInterruptionRequested():
            if self.progress_dialog:
                self.progress_dialog.close()
                self.progress_dialog = None
            self.scan_incremental = False
            self.set_busy(False)
            return
        if self.progress_dialog:
            self.progress_dialog.close()
            self.progress_dialog = None
        if not incremental:
            self.favorites_index = index
        apply_favorite_state(works, self.favorites_index)
        changed = True
        if self.scan_mode == "library":
            self._index_ready = True
            changed = self._works_signature(works) != self._works_signature(self.library_works)
            self.library_works = works
            self.favorites_works = None
            self.xp_works = None
            if self.mode == "library" and changed:
                self.set_source(works)
            elif self.mode == "xp" and changed:
                self.set_source(self._xp_source_works())
            self._save_index()
        else:
            self.favorites_works = works
            if self.mode == "favorites":
                self.set_source(works)
            if self.library_works:
                self._save_index()
        self.scan_incremental = False
        self.set_busy(False)
        if incremental:
            self.status_label.setText(
                "后台检查完成：图库已是最新" if not changed else "后台检查完成：图库已更新"
            )
        else:
            self.update_status()
        self._schedule_daily_auto_open()

    def on_worker_finished(self) -> None:
        if self.worker:
            self.worker.deleteLater()
            self.worker = None
        self.set_busy(False)

    def set_busy(self, busy: bool) -> None:
        self.refresh_btn.setEnabled(not busy)
        self.settings_btn.setEnabled(not busy)
        self.library_btn.setEnabled(not busy)
        self.favorites_btn.setEnabled(not busy)
        self.xp_btn.setEnabled(not busy)
        self.infinite_btn.setEnabled(not busy)
        self.range_random_btn.setEnabled(not busy)

    def set_source(self, works: list[Work]) -> None:
        self.works = works
        self.rebuild_categories()
        self.apply_filter(reset=True)
        self.view_tabs.setCurrentIndex(0)

    def refresh_current(self) -> None:
        if self.mode == "library":
            self.start_library_scan()
        elif self.mode == "xp":
            self.xp_works = None
            self.set_source(self._xp_source_works())
            self.update_status()
        else:
            if self.config.favorites_root:
                self.favorites_works = None
                self.start_scan(
                    [self.config.favorites_root],
                    index_root=self.config.favorites_root,
                    mode="favorites",
                )

    def switch_mode(self, mode: str) -> None:
        if mode == self.mode:
            return
        if mode == "favorites":
            root = self.ensure_favorites_root()
            if not root:
                self.library_btn.setChecked(True)
                return
            self.mode = "favorites"
            if self.favorites_works is None:
                self.start_scan([root], index_root=root, mode="favorites")
            else:
                apply_favorite_state(self.favorites_works, self.favorites_index)
                self.set_source(self.favorites_works)
            self.update_status()
        elif mode == "xp":
            self.mode = "xp"
            self.xp_works = self._xp_source_works()
            self.set_source(self.xp_works)
            self.update_status()
        else:
            self.mode = "library"
            apply_favorite_state(self.library_works, self.favorites_index)
            self.set_source(self.library_works)
            self.update_status()

    # ---------------------------------------------------------------- 分类

    def rebuild_categories(self) -> None:
        authors: dict[str, int] = {}
        tags: dict[str, int] = {}
        work_tag_sets: list[set[str]] = []
        years: set[str] = set()
        blocked = self.config.blocked_tag_set
        for work in self.works:
            if blocked and blocked.intersection(work.tags):
                continue
            authors[work.author] = authors.get(work.author, 0) + 1
            work_tags: set[str] = set()
            for tag in work.tags:
                if tag in blocked:
                    continue
                tags[tag] = tags.get(tag, 0) + 1
                work_tags.add(tag)
            work_tag_sets.append(work_tags)
            if len(work.date) >= 4:
                years.add(work.date[:4])

        self.author_list.blockSignals(True)
        self.author_list.clear()
        self._author_items.clear()
        for author in sorted(authors, key=lambda value: value.casefold()):
            item = QListWidgetItem(author)
            item.setData(Qt.ItemDataRole.UserRole, author)
            item.setToolTip("%s · %d 个作品" % (author, authors[author]))
            item.setSizeHint(self.author_list.gridSize())
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Unchecked)
            self.author_list.addItem(item)
            self._author_items[author] = item
        self.author_list.blockSignals(False)

        self.tag_list.clear()
        try:
            overrides_mtime = TAG_OVERRIDES_FILE.stat().st_mtime_ns
        except OSError:
            overrides_mtime = 0
        cache_key = (
            APP_VERSION,
            self.mode,
            len(self.works),
            overrides_mtime,
            tuple(sorted(blocked)),
            self._tag_digest(self.works),
        )
        cached = load_sections_cache(TAG_SECTIONS_CACHE, cache_key)
        if cached is not None:
            sections, inferred = cached
        else:
            inferred = infer_tag_sources(self.works)
            sections = build_tag_sections(tags, inferred, work_tag_sets)
            save_sections_cache(TAG_SECTIONS_CACHE, cache_key, sections, inferred)
        self._tag_counts = dict(tags)
        self._tag_inferred = dict(inferred)
        self._tag_sections = sections
        self.tag_list.set_sections(sections)
        self._tag_items = self.tag_list.items()

        self.selected_authors.clear()
        self.selected_groups.clear()
        self.disabled_tags.clear()
        self.filters_dirty = False

        self.year_combo.blockSignals(True)
        self.month_combo.blockSignals(True)
        self.year_combo.clear()
        self.year_combo.addItem("全部年份", "")
        for year in sorted(years, reverse=True):
            self.year_combo.addItem("%s 年" % year, year)
        self.year_combo.setCurrentIndex(0)
        self.month_combo.clear()
        self.month_combo.addItem("全部月份", "")
        for month in range(1, 13):
            self.month_combo.addItem("%d 月" % month, "%02d" % month)
        self.month_combo.setCurrentIndex(0)
        self.year_combo.blockSignals(False)
        self.month_combo.blockSignals(False)
        self.update_day_options()

        self.author_search.clear()
        self.tag_search.clear()
        self.filter_author_items()
        self.filter_tag_items()
        self._update_selection_labels()
        self._update_view_tab_titles()
        self._rebuild_chips()

    def _export_tag_data(self) -> tuple[dict[str, int], list[dict]]:
        works = self.library_works or self.works
        blocked = self.config.blocked_tag_set
        counts: dict[str, int] = {}
        work_tag_sets: list[set[str]] = []
        for work in works:
            if blocked and blocked.intersection(work.tags):
                continue
            work_tags: set[str] = set()
            for tag in work.tags:
                if tag in blocked:
                    continue
                counts[tag] = counts.get(tag, 0) + 1
                work_tags.add(tag)
            work_tag_sets.append(work_tags)
        inferred = infer_tag_sources(works)
        return counts, build_tag_sections(counts, inferred, work_tag_sets)

    def export_tags(self) -> None:
        counts, sections = self._export_tag_data()
        if not counts:
            counts, sections = self._tag_counts, self._tag_sections
        if not counts:
            self.rebuild_categories()
            counts, sections = self._export_tag_data()
        if not counts:
            QMessageBox.information(self, "没有 Tag", "当前图库还没有可导出的 Tag。")
            return
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        default = CONFIG_DIR / ("tag_export_%s.csv" % time.strftime("%Y%m%d_%H%M%S"))
        path, _selected = QFileDialog.getSaveFileName(
            self,
            "导出全部 Tag",
            str(default),
            "CSV 文件 (*.csv);;所有文件 (*)",
        )
        if not path:
            return
        try:
            stats = export_tags_csv(path, counts, sections)
        except OSError as exc:
            QMessageBox.warning(self, "导出失败", str(exc))
            return
        QMessageBox.information(
            self,
            "导出完成",
            "已导出 %d 个 Tag。\n\n"
            "原作品分类：%d 个\nR18：%d 个\n其他：%d 个\n"
            "非中文且暂无翻译：%d 个。\n\n"
            "可以在 CSV 中补充「中文翻译」「分类」「子类」，"
            "再用「导入分类」应用。"
            % (
                stats["total"],
                sum(
                    len(section.get("groups") or [])
                    for section in sections
                    if section.get("kind") == "works"
                ),
                stats["r18"],
                stats["other"],
                stats["missing_translation"],
            ),
        )

    def import_tags(self) -> None:
        path, _selected = QFileDialog.getOpenFileName(
            self,
            "导入 Tag 分类",
            str(CONFIG_DIR),
            "CSV 文件 (*.csv);;所有文件 (*)",
        )
        if not path:
            return
        try:
            data, count = import_tags_csv(path)
            if not count:
                QMessageBox.warning(self, "没有数据", "文件中没有可导入的 Tag 行。")
                return
            save_overrides(TAG_OVERRIDES_FILE, data)
            apply_overrides(data)
        except Exception as exc:
            QMessageBox.warning(self, "导入失败", str(exc))
            return
        self.rebuild_categories()
        QMessageBox.information(
            self,
            "导入完成",
            "已导入 %d 行。\n翻译覆盖：%d 个\n分类覆盖：%d 个\n\n"
            "已保存到：%s"
            % (
                count,
                len(data.get("translations") or {}),
                len(data.get("categories") or {}),
                TAG_OVERRIDES_FILE,
            ),
        )

    def filter_author_items(self) -> None:
        query = self.author_search.text()
        visible = 0
        self.author_list.setUpdatesEnabled(False)
        try:
            for name, item in self._author_items.items():
                matched = search_utils.matches(name, query)
                should_hide = not matched
                if item.isHidden() != should_hide:
                    item.setHidden(should_hide)
                if matched:
                    visible += 1
        finally:
            self.author_list.setUpdatesEnabled(True)
        self.author_result_label.setText("显示 %d / %d 位作者" % (visible, len(self._author_items)))

    def _tag_entry_matches(self, entry: TagEntry, query: str) -> bool:
        if not query.strip():
            return True
        if search_utils.matches(entry.label, query):
            return True
        for tag in entry.tags:
            if search_utils.matches(tag, query):
                return True
            translation = translation_for(tag)
            if translation and search_utils.matches(translation, query):
                return True
        return False

    def filter_tag_items(self) -> None:
        query = self.tag_search.text()
        available = self._available_tags_for_and()
        selected = set(self.selected_groups)
        visible = 0
        self.tag_list.setUpdatesEnabled(False)
        try:
            for key, entry in self._tag_items.items():
                allowed = (
                    entry.disabled
                    or available is None
                    or key in selected
                    or bool(available.intersection(entry.tags))
                )
                matched = allowed and self._tag_entry_matches(entry, query)
                entry.setHidden(not matched)
                if matched:
                    visible += 1
        finally:
            self.tag_list.set_query(query, refresh=False)
            self.tag_list.setUpdatesEnabled(True)
        suffix = " · 禁用 %d 个" % len(self.disabled_tags) if self.disabled_tags else ""
        if available is not None and selected and not available:
            self.tag_result_label.setText("当前组合没有作品，请调整分组或作者/日期" + suffix)
        elif available is not None and not available:
            self.tag_result_label.setText("当前条件下没有可添加的分组" + suffix)
        else:
            self.tag_result_label.setText(
                "显示 %d / %d 个分组%s" % (visible, len(self._tag_items), suffix)
            )

    def _selected_group_sets(self) -> list[set[str]]:
        return [set(tags) for tags in self.selected_groups.values() if tags]

    def _available_tags_for_and(self) -> set[str] | None:
        if not self.tag_match_all:
            return None
        year = str(self.year_combo.currentData() or "")
        month = str(self.month_combo.currentData() or "")
        day = str(self.day_combo.currentData() or "")
        group_sets = self._selected_group_sets()
        available: set[str] = set()
        blocked = self.config.blocked_tag_set
        for work in self.works:
            if blocked and blocked.intersection(work.tags):
                continue
            if self.disabled_tags and self.disabled_tags.intersection(work.tags):
                continue
            if self.selected_authors and work.author not in self.selected_authors:
                continue
            date = work.date
            if year and (len(date) < 4 or date[:4] != year):
                continue
            if month and (len(date) < 7 or date[5:7] != month):
                continue
            if day and (len(date) < 10 or date[8:10] != day):
                continue
            work_tags = set(work.tags)
            if group_sets and any(not (members & work_tags) for members in group_sets):
                continue
            available.update(work_tags - blocked - self.disabled_tags)
        return available

    def on_author_item_changed(self, item: QListWidgetItem) -> None:
        value = str(item.data(Qt.ItemDataRole.UserRole) or "")
        if item.checkState() == Qt.CheckState.Checked:
            self.selected_authors.add(value)
        else:
            self.selected_authors.discard(value)
        self._filters_changed()

    def on_tag_clicked(self, key: str, checked: bool) -> None:
        entry = self._tag_items.get(key)
        if entry is None:
            return
        if entry.disabled:
            entry.set_checked(False)
            self.tag_list.refresh_layout()
            return
        entry.set_checked(checked)
        if checked:
            self.selected_groups[key] = list(entry.tags)
        else:
            self.selected_groups.pop(key, None)
        self._filters_changed()

    def on_tag_right_click(self, key: str) -> None:
        entry = self._tag_items.get(key)
        if entry is None:
            return
        if entry.disabled:
            entry.set_disabled(False)
            self.disabled_tags.difference_update(entry.tags)
        else:
            entry.set_disabled(True)
            self.disabled_tags.update(entry.tags)
            self.selected_groups.pop(key, None)
        self.tag_list.refresh_layout()
        self._filters_changed()

    def on_tag_mode_changed(self) -> None:
        self.tag_match_all = bool(self.tag_mode_box.currentData())
        self._filters_changed()

    def check_visible(self, widget: QListWidget, checked) -> None:
        widget.blockSignals(True)
        for index in range(widget.count()):
            item = widget.item(index)
            if item.isHidden():
                continue
            if checked is None:
                new_state = (
                    Qt.CheckState.Unchecked
                    if item.checkState() == Qt.CheckState.Checked
                    else Qt.CheckState.Checked
                )
            else:
                new_state = Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked
            item.setCheckState(new_state)
        widget.blockSignals(False)
        if widget is self.author_list:
            self.selected_authors = {
                name for name, item in self._author_items.items()
                if item.checkState() == Qt.CheckState.Checked
            }
        else:
            self.selected_groups = {
                key: list(entry.tags)
                for key, entry in self._tag_items.items()
                if entry.checkState() == Qt.CheckState.Checked
            }
        self._filters_changed()

    def _filters_changed(self) -> None:
        self.filters_dirty = True
        self._update_selection_labels()
        self._update_view_tab_titles()
        self._rebuild_chips()
        self._update_filter_controls()
        if self.view_tabs.currentIndex() == 0:
            self.filter_tag_items()
            self._apply_timer.start()

    def _update_selection_labels(self) -> None:
        author_count = len(self.selected_authors)
        tag_count = len(self.selected_groups)
        self.author_selected_label.setText(
            "已选 %d 位作者" % author_count if author_count else "未选择作者（全部）"
        )
        mode = "全部" if self.tag_match_all else "任一"
        suffix = " · 禁用 %d 个" % len(self.disabled_tags) if self.disabled_tags else ""
        self.tag_selected_label.setText(
            ("已选 %d 个分组（匹配：%s）%s" % (tag_count, mode, suffix))
            if tag_count else ("未选择分组（全部）%s" % suffix)
        )

    def _update_view_tab_titles(self) -> None:
        self.view_tabs.setTabText(
            1, "作者" + (" (%d)" % len(self.selected_authors) if self.selected_authors else "")
        )

    def _update_filter_controls(self) -> None:
        active = bool(self.selected_authors or self.selected_groups or self.disabled_tags or self._date_text())
        self.clear_btn.setVisible(active)

    def _add_chip(self, text: str, remover) -> None:
        button = QPushButton(text + "  ✕")
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        button.setStyleSheet(
            "QPushButton { background: #eef2f8; border: 1px solid #dfe6f0; border-radius: 12px;"
            " padding: 3px 10px; color: #2b3440; font-size: 9pt; }"
            "QPushButton:hover { background: #e3eaf6; }"
            "QPushButton:pressed { background: #eef2f8; }"
        )
        button.clicked.connect(lambda checked=False: remover())
        self.chip_layout.addWidget(button)

    def _rebuild_chips(self) -> None:
        while self.chip_layout.count():
            item = self.chip_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        has_chip = False
        for author in sorted(self.selected_authors, key=str.casefold):
            self._add_chip("作者：%s" % author, lambda name=author: self.remove_author(name))
            has_chip = True
        date_text = self._date_text()
        if date_text:
            self._add_chip(date_text, self.clear_date_filter)
            has_chip = True
        for key, entry in sorted(
            self.selected_groups.items(),
            key=lambda item: str(getattr(self._tag_items.get(item[0]), "label", item[0])).casefold(),
        ):
            label = str(getattr(self._tag_items.get(key), "label", key))
            self._add_chip(label, lambda group_key=key: self.remove_tag(group_key))
            has_chip = True
        if not has_chip:
            label = QLabel("未筛选：显示全部作品")
            label.setStyleSheet("color: #6b7280;")
            self.chip_layout.addWidget(label)
        self.chip_layout.addStretch(1)

    def remove_author(self, name: str) -> None:
        self.selected_authors.discard(name)
        item = self._author_items.get(name)
        if item is not None:
            self.author_list.blockSignals(True)
            item.setCheckState(Qt.CheckState.Unchecked)
            self.author_list.blockSignals(False)
        self._filters_changed()

    def remove_tag(self, key: str) -> None:
        self.selected_groups.pop(key, None)
        entry = self._tag_items.get(key)
        if entry is not None:
            entry.set_checked(False)
            self.tag_list.refresh_layout()
        self._filters_changed()

    def clear_date_filter(self) -> None:
        for combo in (self.year_combo, self.month_combo):
            combo.blockSignals(True)
            combo.setCurrentIndex(0)
            combo.blockSignals(False)
        self.update_day_options()
        self.apply_filter()

    def on_view_tab_changed(self, index: int) -> None:
        self.view_stack.setCurrentIndex(index)
        if index == 0:
            if self.filters_dirty:
                self.apply_filter()
            else:
                self.filter_tag_items()
        else:
            self.filter_author_items()
            self._update_selection_labels()

    def on_date_part_changed(self) -> None:
        if self.sender() in (self.year_combo, self.month_combo):
            self.update_day_options()
        self.apply_filter()

    def update_day_options(self) -> None:
        year = str(self.year_combo.currentData() or "")
        month = str(self.month_combo.currentData() or "")
        self.day_combo.blockSignals(True)
        self.day_combo.clear()
        self.day_combo.addItem("空", "")
        if month:
            reference_year = int(year) if year else 2000
            days = calendar.monthrange(reference_year, int(month))[1]
            for day in range(1, days + 1):
                self.day_combo.addItem("%d 日" % day, "%02d" % day)
            self.day_combo.setEnabled(True)
            self.day_combo.setCurrentIndex(0)
        else:
            self.day_combo.setEnabled(False)
            self.day_combo.setCurrentIndex(0)
        self.day_combo.blockSignals(False)

    def reset_filters(self) -> None:
        self.selected_authors.clear()
        self.selected_groups.clear()
        self.disabled_tags.clear()
        self.author_list.blockSignals(True)
        self.author_list.setUpdatesEnabled(False)
        try:
            for item in self._author_items.values():
                if item.checkState() != Qt.CheckState.Unchecked:
                    item.setCheckState(Qt.CheckState.Unchecked)
        finally:
            self.author_list.setUpdatesEnabled(True)
        self.author_list.blockSignals(False)
        self.tag_list.reset_states()
        for combo in (self.year_combo, self.month_combo):
            combo.blockSignals(True)
            combo.setCurrentIndex(0)
            combo.blockSignals(False)
        self.update_day_options()
        self.filters_dirty = False
        self._update_selection_labels()
        self._update_view_tab_titles()

    def _date_text(self) -> str:
        year = str(self.year_combo.currentData() or "")
        month = str(self.month_combo.currentData() or "")
        day = str(self.day_combo.currentData() or "")
        parts = []
        if year:
            parts.append("%s 年" % year)
        if month:
            parts.append("%d 月" % int(month))
        if day:
            parts.append("%d 日" % int(day))
        return "日期：" + " ".join(parts) if parts else ""

    def apply_filter(self, reset: bool = False) -> None:
        self._apply_timer.stop()
        if reset:
            self.reset_filters()
        year = str(self.year_combo.currentData() or "")
        month = str(self.month_combo.currentData() or "")
        day = str(self.day_combo.currentData() or "")
        works: list[Work] = []
        blocked = self.config.blocked_tag_set
        group_sets = self._selected_group_sets()
        for work in self.works:
            if blocked and blocked.intersection(work.tags):
                continue
            if self.disabled_tags and self.disabled_tags.intersection(work.tags):
                continue
            if self.selected_authors and work.author not in self.selected_authors:
                continue
            if group_sets:
                work_tags = set(work.tags)
                if self.tag_match_all:
                    if any(not (members & work_tags) for members in group_sets):
                        continue
                elif not any(members & work_tags for members in group_sets):
                    continue
            date = work.date
            if year and (len(date) < 4 or date[:4] != year):
                continue
            if month and (len(date) < 7 or date[5:7] != month):
                continue
            if day and (len(date) < 10 or date[8:10] != day):
                continue
            works.append(work)
        active = bool(self.selected_authors or self.selected_groups or self.disabled_tags or year or month or day)
        self.filtered = works
        if active:
            self.filter_label.setText("筛选结果")
        elif self.mode == "favorites":
            self.filter_label.setText("收藏库")
        elif self.mode == "xp":
            self.filter_label.setText("XP图库")
        else:
            self.filter_label.setText("全部作品")
        self.filters_dirty = False
        self._update_filter_controls()
        self._update_view_tab_titles()
        self._rebuild_chips()
        self.filter_tag_items()
        self.sort_works()
        self.reload_grid()

    def sort_works(self) -> None:
        if self.sort_key == "date_desc":
            self.filtered.sort(key=lambda work: work.date or "0000-00-00", reverse=True)
        elif self.sort_key == "date_asc":
            self.filtered.sort(key=lambda work: work.date or "9999-99-99")
        elif self.sort_key == "title":
            self.filtered.sort(key=lambda work: work.title.casefold())
        elif self.sort_key == "author":
            self.filtered.sort(key=lambda work: (work.author.casefold(), work.title.casefold()))

    def on_sort_changed(self) -> None:
        self.sort_key = str(self.sort_box.currentData())
        self.sort_works()
        self.reload_grid()

    # ---------------------------------------------------------------- 网格

    def reload_grid(self) -> None:
        self._populate_timer.stop()
        self._populate_works = list(self.filtered)
        self._populate_index = 0
        self.grid.setUpdatesEnabled(False)
        try:
            self.grid.clear()
            self._item_by_key.clear()
        finally:
            self.grid.setUpdatesEnabled(True)
        self.count_label.setText("%d 个作品" % len(self.filtered))
        if self.filtered:
            self.content_stack.setCurrentWidget(self.grid)
            self._populate_timer.start()
        else:
            if not self.works:
                if self.mode == "favorites":
                    self.show_empty(
                        "收藏库还是空的",
                        "在查看图片时按 F 收藏作品，或按 G 收藏当前图片",
                        "切换到图库",
                        lambda: self.library_btn.click(),
                    )
                elif self.mode == "xp":
                    self.show_empty(
                        "XP图库还是空的",
                        "在查看图片或右键菜单里点击「符合XP」，即可把作品加入 XP 图库",
                        "切换到图库",
                        lambda: self.library_btn.click(),
                    )
                else:
                    self.show_empty(
                        "还没有作品",
                        "图库路径下没有发现图片，检查一下目录结构或重新扫描",
                        "重新扫描",
                        self.refresh_current,
                    )
            else:
                self.show_empty("没有符合条件的作品", "换一个分类或选择全部作品试试", "", None)
        self._thumb_timer.start()

    def _populate_step(self) -> None:
        works = self._populate_works
        if not works or self._populate_index >= len(works):
            self._populate_timer.stop()
            self.request_visible_thumbs()
            return
        start = self._populate_index
        end = min(len(works), start + 320)
        self.grid.setUpdatesEnabled(False)
        try:
            for work in works[start:end]:
                item = QListWidgetItem()
                item.setData(WORK_ROLE, work)
                item.setData(FAV_ROLE, work.favorite)
                cached = self._thumb_cache.get(work.key)
                if cached is not None:
                    item.setData(THUMB_ROLE, cached)
                item.setSizeHint(QSize(220, 278))
                self.grid.addItem(item)
                self._item_by_key[work.key] = item
        finally:
            self.grid.setUpdatesEnabled(True)
        self._populate_index = end
        if end >= len(works):
            self._populate_timer.stop()
            self.request_visible_thumbs()

    def show_empty(self, title: str, hint: str, button_text: str = "", handler=None) -> None:
        self.empty_title.setText(title)
        self.empty_hint.setText(hint)
        if button_text:
            self.empty_btn.setText(button_text)
            self.empty_btn.show()
            try:
                self.empty_btn.clicked.disconnect()
            except (RuntimeError, TypeError):
                pass
            if handler:
                self.empty_btn.clicked.connect(handler)
        else:
            self.empty_btn.hide()
        self.content_stack.setCurrentWidget(self.empty)

    def request_visible_thumbs(self) -> None:
        if self.content_stack.currentWidget() is not self.grid or self.grid.count() == 0:
            return
        viewport = self.grid.viewport()
        grid_size = self.grid.gridSize()
        if grid_size.height() <= 0 or grid_size.width() <= 0:
            return
        columns = max(1, viewport.width() // grid_size.width())
        row_height = grid_size.height()
        scroll = self.grid.verticalScrollBar().value()
        first_row = max(0, scroll // row_height - 1)
        rows = viewport.height() // row_height + 3
        start = first_row * columns
        end = min(self.grid.count(), (first_row + rows) * columns)
        for index in range(start, end):
            item = self.grid.item(index)
            work: Work = item.data(WORK_ROLE)
            if work and not self._thumb_cache.get(work.key):
                if work.media:
                    self.thumbs.request(work.key, work.media[0].path)

    def on_thumb_loaded(self, key: str, image: QImage) -> None:
        self._thumb_cache[key] = image
        self._loaded_order.append(key)
        item = self._item_by_key.get(key)
        if item is not None and self.grid.row(item) >= 0:
            item.setData(THUMB_ROLE, image)
            index = self.grid.indexFromItem(item)
            if index.isValid():
                self.grid.update(index)
        while len(self._loaded_order) > 400:
            old_key = self._loaded_order.pop(0)
            old_item = self._item_by_key.get(old_key)
            if old_item is not None and self.grid.row(old_item) >= 0:
                old_item.setData(THUMB_ROLE, None)
            self._thumb_cache.pop(old_key, None)

    def eventFilter(self, watched, event) -> bool:
        if watched is self.grid.viewport() and event.type() == QEvent.Type.Resize:
            self._thumb_timer.start()
        return super().eventFilter(watched, event)

    def open_item(self, item: QListWidgetItem) -> None:
        work: Work = item.data(WORK_ROLE)
        if work not in self.filtered:
            return
        index = self.filtered.index(work)
        self.open_viewer(index)

    # ---------------------------------------------------------------- 每日随机

    def _daily_source_works(self) -> list[Work]:
        return self.library_works or self.works

    def open_daily_random(self) -> None:
        if self.daily_dialog is not None:
            self._mark_daily_seen()
            self.daily_dialog.show()
            self.daily_dialog.raise_()
            self.daily_dialog.activateWindow()
            return
        if not self._daily_source_works():
            QMessageBox.information(self, "每日随机", "图库还没有可用的作品。")
            return
        self._mark_daily_seen()
        self.daily_dialog = DailyRandomDialog(self)
        self.daily_dialog.finished.connect(self._on_daily_closed)
        self.daily_dialog.show()
        self.daily_dialog.raise_()
        self.daily_dialog.activateWindow()

    def _mark_daily_seen(self) -> None:
        today = time.strftime("%Y-%m-%d")
        state = load_daily_state()
        if state.get("last_auto_open") != today:
            state["last_auto_open"] = today
            save_daily_state(state)

    def _on_daily_closed(self, *_args) -> None:
        self.daily_dialog = None

    def open_flip_history(self) -> None:
        if self.flip_history_dialog is not None:
            self.flip_history_dialog.reload()
            self.flip_history_dialog.show()
            self.flip_history_dialog.raise_()
            self.flip_history_dialog.activateWindow()
            return
        self.flip_history_dialog = FlipHistoryDialog(self)
        self.flip_history_dialog.show()
        self.flip_history_dialog.raise_()
        self.flip_history_dialog.activateWindow()

    def _schedule_daily_auto_open(self) -> None:
        QTimer.singleShot(500, self.maybe_auto_open_daily)

    def maybe_auto_open_daily(self) -> None:
        works = self._daily_source_works()
        if not works:
            return
        state = load_daily_state()
        today = time.strftime("%Y-%m-%d")
        if state.get("last_auto_open") == today:
            return
        if self.daily_dialog is not None:
            state["last_auto_open"] = today
            save_daily_state(state)
            return
        day = ensure_daily_day(works, state, today, self.favorites_index)
        if not any(
            (day.get("categories", {}).get(category) or {}).get("cards")
            for category, _label in DAILY_CATEGORIES
        ):
            return
        state["last_auto_open"] = today
        save_daily_state(state)
        self.open_daily_random()

    # ---------------------------------------------------------------- 导出作者

    def export_authors(self) -> None:
        """把图库里的所有作者导出为可导入下载器的 TXT。"""
        works = list(self.library_works or self.works or [])
        authors: dict[str, str] = {}
        for work in works:
            if not work.author_id:
                continue
            authors.setdefault(work.author_id, work.author or "")
        if not authors:
            QMessageBox.information(
                self, "没有作者", "图库里还没有带作者 ID 的作品，无法导出。"
            )
            return
        default_name = "Pixiv作者列表_%s.txt" % time.strftime("%Y%m%d")
        path, _ = QFileDialog.getSaveFileName(
            self,
            "导出作者列表",
            str(Path.home() / default_name),
            "文本文件 (*.txt);;所有文件 (*.*)",
        )
        if not path:
            return
        lines = [
            "# Pixiv 图库作者列表 · 共 %d 位 · %s"
            % (len(authors), time.strftime("%Y-%m-%d %H:%M")),
            "# 每行：作者名 | 主页链接，可直接导入 Pixiv 下载器",
        ]
        ordered = sorted(
            authors.items(), key=lambda item: ((item[1] or "").casefold(), item[0])
        )
        for author_id, name in ordered:
            label = (name or "").strip() or ("作者 %s" % author_id)
            lines.append("%s | https://www.pixiv.net/users/%s" % (label, author_id))
        try:
            Path(path).write_text("\n".join(lines) + "\n", encoding="utf-8")
        except OSError as exc:
            QMessageBox.warning(self, "导出失败", "无法写入文件：%s" % exc)
            return
        self.status_label.setText("已导出 %d 位作者：%s" % (len(authors), path))

    def open_viewer(self, index: int) -> None:
        if not self.filtered:
            return
        self.open_viewer_for(self.filtered, index)

    def open_viewer_for(self, works: list[Work], index: int, session=None) -> None:
        if not works or self.viewer is not None:
            return
        self.viewer = ImageViewer(works, index, self, self, session=session)
        self.viewer.closed.connect(self.on_viewer_closed)
        self.viewer.work_changed.connect(self.on_viewer_work_changed)
        self.viewer.show()
        self.viewer.raise_()
        self.viewer.activateWindow()

    def on_viewer_closed(self) -> None:
        if self._infinite_session is not None:
            self._infinite_session.save()
            self._infinite_session = None
        self.viewer = None

    # ---------------------------------------------------------------- 随机播放

    def _infinite_source_works(self) -> list[Work]:
        return list(self.library_works or [])

    def _range_random_source_works(self) -> list[Work]:
        return list(self.filtered or [])

    def open_infinite_random(self) -> None:
        if self.viewer is not None:
            if self._infinite_session is not None and self._infinite_session.persist:
                self.viewer.raise_()
                self.viewer.activateWindow()
                return
            self.viewer.close()
            if self.viewer is not None:
                return
        works = self._infinite_source_works()
        if not works:
            QMessageBox.information(self, "无限随机播放", "图库还没有可用的作品。")
            return
        session = InfiniteRandomSession(works, INFINITE_RANDOM_FILE)
        current = session.current_work()
        if current is None or not session.has_works():
            QMessageBox.information(self, "无限随机播放", "图库还没有可用的作品。")
            return
        self._infinite_session = session
        self.open_viewer_for([current], 0, session=session)
        if self.viewer is not None:
            self.viewer.start_autoplay()

    def open_range_random(self) -> None:
        if self.viewer is not None:
            if self._infinite_session is not None and not self._infinite_session.persist:
                self.viewer.raise_()
                self.viewer.activateWindow()
                return
            self.viewer.close()
            if self.viewer is not None:
                return
        works = self._range_random_source_works()
        if not works:
            QMessageBox.information(self, "范围随机播放", "当前筛选结果没有可播放的作品。")
            return
        # 从当前筛选结果重新洗牌，不读写无限随机的持久化进度
        session = InfiniteRandomSession(works, persist=False, label="范围随机播放")
        current = session.current_work()
        if current is None or not session.has_works():
            QMessageBox.information(self, "范围随机播放", "当前筛选结果没有可播放的作品。")
            return
        self._infinite_session = session
        self.open_viewer_for([current], 0, session=session)
        if self.viewer is not None:
            self.viewer.start_autoplay()

    def on_viewer_work_changed(self, work: Work) -> None:
        item = self._item_by_key.get(work.key)
        if item is not None:
            self.grid.setCurrentItem(item)
            self.grid.scrollToItem(item, QAbstractItemView.ScrollHint.PositionAtCenter)

    # ---------------------------------------------------------------- 作品右键菜单

    def show_work_menu(self, position: QPoint) -> None:
        index = self.grid.indexAt(position)
        if not index.isValid():
            return
        item = self.grid.item(index.row())
        if item is None:
            return
        if not item.isSelected():
            self.grid.clearSelection()
            item.setSelected(True)
            self.grid.setCurrentItem(item)
        selected_items = [entry for entry in self.grid.selectedItems() if entry.data(WORK_ROLE)]
        works = [entry.data(WORK_ROLE) for entry in selected_items]
        if not works:
            return
        clicked_work = item.data(WORK_ROLE)
        self.show_work_context_menu(works, clicked_work, self.grid.viewport().mapToGlobal(position))

    def show_work_context_menu(self, works: list[Work], clicked_work: Work, global_pos: QPoint) -> None:
        if not works or clicked_work is None:
            return
        menu = QMenu(self)
        info_action = menu.addAction("查看作品信息")
        all_xp = bool(works) and all(self.is_work_xp(work) for work in works)
        xp_action = menu.addAction("取消符合XP" if all_xp else "符合XP")
        range_play_action = menu.addAction("从当前筛选结果随机播放")
        copy_info_row = QWidgetAction(menu)
        copy_row = QWidget()
        copy_row.setMinimumWidth(300)
        copy_row_layout = QHBoxLayout(copy_row)
        copy_row_layout.setContentsMargins(18, 4, 18, 4)
        copy_row_layout.setSpacing(8)
        copy_info_btn = QPushButton("复制作品信息")
        copy_info_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        copy_info_btn.setStyleSheet(
            "QPushButton { border: none; background: transparent; color: #1f2329;"
            " padding: 2px 0; text-align: left; }"
            "QPushButton:hover { color: #2f6bff; }"
            "QPushButton:pressed { color: #1f2329; }"
        )
        copy_info_btn.clicked.connect(
            lambda checked=False: (self._copy_work_info(works, clicked_work), menu.close())
        )
        copy_row_layout.addWidget(copy_info_btn)
        copy_row_layout.addStretch(1)
        copy_path_box = QCheckBox("含文件夹路径")
        copy_path_box.setCursor(Qt.CursorShape.PointingHandCursor)
        copy_path_box.setStyleSheet(
            "QCheckBox { color: #1f2329; background: transparent; }"
            "QCheckBox::indicator { width: 15px; height: 15px; border: 1px solid #b9c2cf;"
            " border-radius: 3px; background: #ffffff; }"
            "QCheckBox::indicator:checked { background: #2f6bff; border: 1px solid #2f6bff; }"
        )
        copy_path_box.setChecked(bool(self.config.copy_info_include_path))
        copy_path_box.toggled.connect(self._set_copy_info_path)
        copy_row_layout.addWidget(copy_path_box)
        copy_info_row.setDefaultWidget(copy_row)
        menu.addAction(copy_info_row)
        copy_both_action = menu.addAction("复制信息和作品")
        menu.addSeparator()
        copy_work_action = menu.addAction("复制作品")
        copy_cover_action = menu.addAction("复制封面")
        copy_author_action = menu.addAction("复制作者信息")
        menu.addSeparator()
        cut_action = menu.addAction("剪贴")
        delete_action = menu.addAction("删除")
        action = menu.exec(global_pos)
        if action == info_action:
            WorkInfoDialog(clicked_work, self).exec()
        elif action == range_play_action:
            self.open_range_random()
        elif action == xp_action:
            _ok, message = self.set_works_xp(works, not all_xp)
            self.status_label.setText(message)
            if not all_xp and self.mode == "xp" and self.viewer is not None:
                self.viewer.close()
            elif self.viewer is not None:
                self.viewer.update_favorite_buttons()
        elif action == copy_both_action:
            self._copy_info_and_works(works, clicked_work)
        elif action == copy_work_action:
            self._copy_work_images(works)
        elif action == copy_cover_action:
            self._copy_covers(works, clicked_work)
        elif action == copy_author_action:
            self._copy_author_info(works)
        elif action == cut_action:
            self._cut_works(works)
        elif action == delete_action:
            self._delete_works(works)

    def _set_copy_info_path(self, checked: bool) -> None:
        self.config.copy_info_include_path = bool(checked)
        self.config.save()

    def _copy_work_info(self, works: list[Work], clicked_work: Work) -> None:
        text = "\n\n---\n\n".join(
            self._work_info_text(work, self.config.copy_info_include_path) for work in works
        )
        mime = QMimeData()
        mime.setText(text)
        image = self._work_info_card(works, clicked_work)
        if not image.isNull():
            mime.setImageData(image)
        QApplication.clipboard().setMimeData(mime)
        self.status_label.setText("已复制作品信息（封面+文字卡片）")

    def _work_image_paths(self, works: list[Work]) -> list[Path]:
        paths: list[Path] = []
        for work in works:
            images = [media.path for media in work.media if media.kind == "image"]
            if not images:
                images = [media.path for media in work.media]
            paths.extend(images)
        return paths

    def _save_clipboard_card(self, image: QImage) -> Path | None:
        """把信息卡存成临时图片，供 QQ 等按文件列表粘贴时一起带上。"""
        try:
            CONFIG_DIR.mkdir(parents=True, exist_ok=True)
            path = CONFIG_DIR / "clipboard_info.png"
            if image.save(str(path), "PNG"):
                return path
        except OSError:
            pass
        return None

    def _copy_info_and_works(self, works: list[Work], clicked_work: Work) -> None:
        mime = QMimeData()
        image = self._work_info_card(works, clicked_work)
        image_paths = [path for path in self._work_image_paths(works) if path.exists()]
        urls = [QUrl.fromLocalFile(str(path)) for path in image_paths]
        if not image.isNull():
            mime.setImageData(image)
            card_path = self._save_clipboard_card(image)
            if card_path is not None:
                urls.insert(0, QUrl.fromLocalFile(str(card_path)))
        if urls:
            mime.setUrls(urls)
        QApplication.clipboard().setMimeData(mime)
        self.status_label.setText("已复制作品信息图和 %d 张作品图片" % len(image_paths))

    def _author_text(self, work: Work) -> str:
        if work.author_id:
            return "%s（ID %s）" % (work.author, work.author_id)
        return work.author

    def _work_info_text(self, work: Work, include_path: bool = False) -> str:
        lines = [
            "作品名：%s" % work.title,
            "作者：%s" % self._author_text(work),
            "发布日期：%s" % (work.date or "未知"),
            "作品 ID：%s" % (work.work_id or "未知"),
            "Tag：%s" % ("、".join(work.tags) if work.tags else "无"),
        ]
        if include_path:
            lines.append("文件夹：%s" % work.folder)
        if work.work_id:
            lines.append("链接：https://www.pixiv.net/artworks/%s" % work.work_id)
        return "\n".join(lines)

    def _work_info_html(self, work: Work, include_path: bool) -> str:
        def escape(value) -> str:
            return html_module.escape(str(value or ""))

        parts = [
            '<div style="font-size:27px; font-weight:700; color:#1f2329;">%s</div>'
            % escape(work.title),
            '<p style="font-size:18px; color:#3a4048; margin:12px 0 0 0;">作者：%s</p>'
            % escape(self._author_text(work)),
            '<p style="font-size:18px; color:#3a4048; margin:6px 0 0 0;">发布日期：%s</p>'
            % escape(work.date or "未知"),
            '<p style="font-size:18px; color:#3a4048; margin:6px 0 0 0;">作品 ID：%s</p>'
            % escape(work.work_id or "未知"),
            '<p style="font-size:18px; color:#3a4048; margin:6px 0 0 0;">Tag：%s</p>'
            % escape("、".join(work.tags) if work.tags else "无"),
        ]
        if include_path:
            parts.append(
                '<p style="font-size:16px; color:#3a4048; margin:6px 0 0 0;">文件夹：%s</p>'
                % escape(work.folder)
            )
        if work.work_id:
            parts.append(
                '<p style="font-size:15px; color:#2f6bff; margin:10px 0 0 0;">'
                "https://www.pixiv.net/artworks/%s</p>" % escape(work.work_id)
            )
        return '<div style="font-family:\'Microsoft YaHei UI\';">%s</div>' % "".join(parts)

    def _work_info_card(self, works: list[Work], clicked_work: Work) -> QImage:
        """生成「封面 + 文字信息」的卡片图，便于一次粘贴到 QQ。"""
        include_path = bool(self.config.copy_info_include_path)
        card_works = list(works[:INFO_CARD_MAX_WORKS])
        body = "<hr>".join(self._work_info_html(work, include_path) for work in card_works)
        if len(works) > len(card_works):
            body += (
                '<p style="font-size:16px; color:#6b7280; margin-top:12px;">'
                "……共 %d 个作品，卡片仅显示前 %d 个，其余见文字说明</p>"
                % (len(works), len(card_works))
            )
        text_width = 640
        document = QTextDocument()
        document.setDocumentMargin(0)
        document.setDefaultFont(QFont(FONT, 10))
        document.setHtml(
            '<div style="font-family:\'Microsoft YaHei UI\'; color:#1f2329;">%s</div>' % body
        )
        document.setTextWidth(text_width)
        text_height = max(1, int(document.size().height()))

        cover = self._cover_image(clicked_work, 640)
        if not cover.isNull():
            cover = cover.scaled(
                560,
                560,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
        has_cover = not cover.isNull()
        margin = 40
        gap = 36
        cover_width = cover.width() if has_cover else 0
        cover_height = cover.height() if has_cover else 0
        content_height = max(text_height, cover_height)
        width = margin * 2 + (cover_width + gap if has_cover else 0) + text_width
        height = margin * 2 + content_height

        image = QImage(width, height, QImage.Format_RGB32)
        image.fill(QColor("#ffffff"))
        painter = QPainter(image)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        painter.setPen(QPen(QColor("#e2e6ec"), 2))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRoundedRect(QRectF(1, 1, width - 2, height - 2), 18, 18)

        if has_cover:
            cover_rect = QRectF(margin, margin, cover_width, cover_height)
            path = QPainterPath()
            path.addRoundedRect(cover_rect, 14, 14)
            painter.save()
            painter.setClipPath(path)
            painter.drawImage(cover_rect, cover)
            painter.restore()
            painter.setPen(QPen(QColor("#e2e6ec"), 1))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawPath(path)
            text_x = margin + cover_width + gap
        else:
            text_x = margin

        painter.translate(text_x, margin)
        document.drawContents(painter, QRectF(0, 0, text_width, text_height))
        painter.end()
        return image

    def _copy_text(self, text: str, what: str) -> None:
        mime = QMimeData()
        mime.setText(text)
        QApplication.clipboard().setMimeData(mime)
        self.status_label.setText("已复制%s" % what)

    def _set_clipboard_files(self, paths: list[Path], move: bool = False) -> bool:
        existing = []
        seen = set()
        for path in paths:
            text = str(path)
            if text in seen or not Path(path).exists():
                continue
            seen.add(text)
            existing.append(Path(path))
        if not existing:
            return False
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(str(path)) for path in existing])
        if move:
            mime.setData(
                'application/x-qt-windows-mime;value="Preferred DropEffect"',
                struct.pack("<I", 2),
            )
        QApplication.clipboard().setMimeData(mime)
        return True

    def _copy_work_images(self, works: list[Work]) -> None:
        paths = self._work_image_paths(works)
        if self._set_clipboard_files(paths):
            self.status_label.setText("已复制 %d 张作品图片到剪贴板" % len(paths))
        else:
            self.status_label.setText("没有可复制的图片")

    def _cover_path(self, work: Work) -> Path | None:
        if not work.media:
            return None
        for media in work.media:
            if media.kind == "image" and media.path.exists():
                return media.path
        first = work.media[0]
        if first.kind == "video":
            poster = video_poster(first.path)
            if poster and poster.exists():
                return poster
        return first.path if first.path.exists() else None

    def _cover_image(self, work: Work, max_size: int = 0) -> QImage:
        if not work.media:
            return QImage()
        first = work.media[0]
        if first.kind == "image":
            reader = QImageReader(str(first.path))
            reader.setAutoTransform(True)
            if max_size > 0:
                size = reader.size()
                if size.isValid() and size.width() > 0 and size.height() > 0:
                    scale = min(max_size / size.width(), max_size / size.height(), 1.0)
                    if scale < 1.0:
                        reader.setScaledSize(
                            QSize(
                                max(1, int(size.width() * scale)),
                                max(1, int(size.height() * scale)),
                            )
                        )
            return reader.read()
        poster = video_poster(first.path)
        if poster:
            if max_size > 0:
                return load_thumbnail(poster, max_size)
            return QImage(str(poster))
        return QImage()

    def _copy_covers(self, works: list[Work], clicked_work: Work) -> None:
        paths = [path for path in (self._cover_path(work) for work in works) if path]
        if not paths:
            self.status_label.setText("没有可复制的封面")
            return
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(str(path)) for path in paths])
        image = self._cover_image(clicked_work, 1600)
        if not image.isNull():
            mime.setImageData(image)
        QApplication.clipboard().setMimeData(mime)
        self.status_label.setText("已复制 %d 个作品封面" % len(paths))

    def _copy_author_info(self, works: list[Work]) -> None:
        lines = []
        seen = set()
        for work in works:
            key = (work.author, work.author_id)
            if key in seen:
                continue
            seen.add(key)
            lines.append(self._author_text(work))
        self._copy_text("\n".join(lines), "作者信息")

    def _cut_works(self, works: list[Work]) -> None:
        folders = [work.folder for work in works]
        if self._set_clipboard_files(folders, move=True):
            self.status_label.setText(
                "已剪切 %d 个作品，粘贴到目标位置后请刷新图库" % len(folders)
            )
        else:
            self.status_label.setText("没有可剪切的文件夹")

    def _delete_works(self, works: list[Work]) -> None:
        if not works:
            return
        preview = "\n".join("《%s》" % work.title for work in works[:6])
        if len(works) > 6:
            preview += "\n…"
        answer = QMessageBox.question(
            self,
            "删除作品",
            "将把 %d 个作品文件夹移到 Windows 回收站：\n\n%s\n\n确定继续吗？" % (len(works), preview),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            ok = send_to_recycle_bin([work.folder for work in works])
        finally:
            QApplication.restoreOverrideCursor()
        if not ok:
            QMessageBox.warning(self, "删除失败", "部分文件无法移入回收站，请检查是否被占用。")
            return
        keys = {str(work.folder) for work in works}
        self.works[:] = [work for work in self.works if str(work.folder) not in keys]
        self.filtered[:] = [work for work in self.filtered if str(work.folder) not in keys]
        if self.library_works is not self.works:
            self.library_works[:] = [
                work for work in self.library_works if str(work.folder) not in keys
            ]
        removed_identities = {work_identity(work) for work in works}
        if removed_identities & self.xp_keys:
            self.xp_keys -= removed_identities
            save_xp_keys(self.xp_keys)
            self.xp_works = None
        if self.mode == "favorites":
            for work in works:
                self.favorites_index.pop(work.rel, None)
            apply_favorite_state(self.library_works, self.favorites_index)
            self.favorites_works = self.works
        elif self.mode == "xp":
            self.xp_works = list(self.works)
        if self.viewer is not None:
            if self._infinite_session is not None:
                before_key = self._infinite_session.current_key
                has_works = self._infinite_session.remove_keys(keys)
                if not has_works:
                    self.viewer.close()
                elif self._infinite_session.current_key != before_key:
                    # 删除的是当前作品：自动跳到下一张有效作品
                    self.viewer.refresh_infinite_work()
            else:
                self.viewer.close()
        self.reload_grid()
        self.filter_tag_items()
        self.update_status()
        self.status_label.setText("已删除 %d 个作品（可在回收站恢复）" % len(works))

    # ---------------------------------------------------------------- 收藏接口

    def is_favorites_view(self) -> bool:
        return self.mode == "favorites"

    # ---------------------------------------------------------------- XP 图库接口

    def is_xp_view(self) -> bool:
        return self.mode == "xp"

    def _xp_source_works(self) -> list[Work]:
        return [
            work for work in (self.library_works or [])
            if work_identity(work) in self.xp_keys
        ]

    def is_work_xp(self, work: Work) -> bool:
        return work_identity(work) in self.xp_keys

    def _set_xp_keys(self, works: list[Work], marked: bool) -> int:
        changed = 0
        for work in works:
            identity = work_identity(work)
            if marked:
                if identity not in self.xp_keys:
                    self.xp_keys.add(identity)
                    changed += 1
            elif identity in self.xp_keys:
                self.xp_keys.discard(identity)
                changed += 1
        if changed:
            save_xp_keys(self.xp_keys)
            self.xp_works = None
            if self.mode == "xp":
                self.set_source(self._xp_source_works())
            self.update_status()
        return changed

    def set_work_xp(self, work: Work, marked: bool) -> tuple[bool, str]:
        changed = self._set_xp_keys([work], marked)
        if not changed:
            return True, "这个作品已经标记为符合XP" if marked else "这个作品还没有标记符合XP"
        return True, "已标记为符合XP" if marked else "已取消符合XP"

    def set_works_xp(self, works: list[Work], marked: bool) -> tuple[bool, str]:
        changed = self._set_xp_keys(works, marked)
        if not changed:
            message = "所选作品已经标记为符合XP" if marked else "所选作品还没有标记符合XP"
            return True, message
        message = (
            "已标记 %d 个作品为符合XP" if marked else "已取消 %d 个作品的符合XP"
        ) % changed
        return True, message

    def binding_map(self) -> dict[str, list[str]]:
        mapping: dict[str, list[str]] = {}
        for action, tokens in self.config.shortcuts.items():
            for token in tokens:
                mapping.setdefault(token, []).append(action)
        return mapping

    def ensure_favorites_root(self) -> str:
        root = self.config.favorites_root
        if root and Path(root).is_dir():
            return root
        parent = QApplication.activeWindow() or self
        chosen = QFileDialog.getExistingDirectory(parent, "选择收藏库文件夹")
        if not chosen:
            return ""
        chosen = os.path.normpath(chosen)
        for library_root in self.config.library_roots:
            if os.path.normcase(os.path.abspath(chosen)) == os.path.normcase(os.path.abspath(library_root)):
                QMessageBox.warning(parent, "路径冲突", "收藏库不能与图库路径相同。")
                return ""
        self.config.favorites_root = chosen
        self.config.save()
        self.favorites_index = scan_favorites_index(chosen)
        apply_favorite_state(self.library_works, self.favorites_index)
        self.favorites_works = None
        if self.mode == "library":
            self.apply_filter()
        self.update_status()
        return chosen

    def _favorite_names(self, work: Work) -> set[str]:
        return self.favorites_index.get(work.rel, set())

    def is_work_favorite(self, work: Work) -> bool:
        return bool(self._favorite_names(work))

    def is_image_favorite(self, work: Work, media: Media) -> bool:
        return media.path.name in self._favorite_names(work)

    def favorite_work(self, work: Work) -> tuple[bool, str]:
        root = self.ensure_favorites_root()
        if not root:
            return False, "已取消设置收藏库"
        existing = set(self._favorite_names(work))
        missing = work.media_names - existing if existing else set(work.media_names)
        if not missing:
            return True, "这个作品已经收藏过了"
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            copy_work_to_favorites(work, root)
        except OSError as exc:
            return False, "收藏失败：%s" % exc
        finally:
            QApplication.restoreOverrideCursor()
        names = set(work.media_names)
        self.favorites_index[work.rel] = names
        work.favorite = True
        work.favorite_names = set(names)
        self._favorites_changed(work)
        return True, "已补全作品收藏" if existing else "已收藏作品"

    def favorite_image(self, work: Work, media: Media) -> tuple[bool, str]:
        root = self.ensure_favorites_root()
        if not root:
            return False, "已取消设置收藏库"
        if self.is_image_favorite(work, media):
            return True, "这张图已经收藏过了"
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            copy_image_to_favorites(work, media, root)
        except OSError as exc:
            return False, "收藏失败：%s" % exc
        finally:
            QApplication.restoreOverrideCursor()
        names = set(self._favorite_names(work))
        names.add(media.path.name)
        self.favorites_index[work.rel] = names
        work.favorite = True
        work.favorite_names = set(names)
        self._favorites_changed(work)
        return True, "已收藏当前图片"

    def unfavorite_work(self, work: Work) -> tuple[bool, str]:
        root = self.config.favorites_root
        if not root:
            return False, "还没有设置收藏库"
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            ok = remove_favorite_work(work, root)
        finally:
            QApplication.restoreOverrideCursor()
        if not ok:
            return False, "移入回收站失败，请检查文件是否被占用"
        self.favorites_index.pop(work.rel, None)
        work.favorite = False
        work.favorite_names = set()
        self._favorites_changed(work)
        return True, "已取消收藏作品"

    def unfavorite_image(self, work: Work, media: Media) -> tuple[bool, str]:
        root = self.config.favorites_root
        if not root:
            return False, "还没有设置收藏库"
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            ok = remove_favorite_image(work, media, root)
        finally:
            QApplication.restoreOverrideCursor()
        if not ok:
            return False, "移入回收站失败，请检查文件是否被占用"
        names = set(self._favorite_names(work))
        names.discard(media.path.name)
        if names:
            self.favorites_index[work.rel] = names
            work.favorite = True
        else:
            self.favorites_index.pop(work.rel, None)
            work.favorite = False
        work.favorite_names = names
        self._favorites_changed(work)
        return True, "已取消收藏当前图片"

    def _favorites_changed(self, work: Work) -> None:
        self.favorites_works = None
        if self.mode == "favorites":
            self.apply_filter()
        else:
            item = self._item_by_key.get(work.key)
            if item is not None:
                item.setData(FAV_ROLE, work.favorite)
                index = self.grid.indexFromItem(item)
                if index.isValid():
                    self.grid.update(index)
        self.update_status()
        self._index_timer.start()

    # ---------------------------------------------------------------- 设置

    def open_settings(self, tab: int = 0) -> None:
        dialog = SettingsDialog(self.config, self, start_tab=tab)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        roots_changed = [os.path.normpath(root) for root in dialog.roots] != [
            os.path.normpath(root) for root in self.config.library_roots
        ]
        favorites_changed = dialog.favorites != self.config.favorites_root
        blocked_changed = sorted(dialog.blocked_tags) != sorted(self.config.blocked_tags)
        self.config.library_roots = [os.path.normpath(root) for root in dialog.roots]
        self.config.favorites_root = dialog.favorites
        self.config.shortcuts = {key: list(value) for key, value in dialog.shortcuts.items()}
        self.config.blocked_tags = sorted(dialog.blocked_tags, key=str.casefold)
        self.config.background_refresh = bool(dialog.background_refresh)
        self.config.save()
        if roots_changed or blocked_changed:
            self.library_works = []
            self.favorites_works = None
            self.mode = "library"
            self.library_btn.setChecked(True)
            self.start_library_scan()
        elif favorites_changed:
            self.favorites_works = None
            self.favorites_index = scan_favorites_index(self.config.favorites_root)
            apply_favorite_state(self.library_works, self.favorites_index)
            self.apply_filter()
        self.update_status()

    # ---------------------------------------------------------------- 状态

    def closeEvent(self, event) -> None:
        if self.startup_worker and self.startup_worker.isRunning():
            self.startup_worker.requestInterruption()
            self.startup_worker.wait(5000)
        if self.worker and self.worker.isRunning():
            self.worker.requestInterruption()
            self.worker.wait(2000)
        if self.viewer is not None:
            self.viewer.close()
        if self.daily_dialog is not None:
            self.daily_dialog.close()
            self.daily_dialog = None
        self.thumbs.pool.clear()
        self.thumbs.pool.waitForDone(1500)
        self._index_timer.stop()
        self._save_index()
        super().closeEvent(event)

    def update_status(self) -> None:
        favorites = self.config.favorites_root or "未设置"
        if self.mode == "favorites":
            source = "收藏库"
        elif self.mode == "xp":
            source = "XP图库"
        else:
            source = "图库"
        works = len(self.works)
        images = sum(work.count for work in self.works)
        self.status_label.setText(
            "%s %d 个作品 · %d 张图片    图库路径 %d 个    收藏路径：%s"
            % (source, works, images, len(self.config.library_roots), favorites)
        )


def main() -> None:
    app = QApplication(sys.argv)
    app.setApplicationName("Pixiv 图库")
    app.setApplicationVersion(APP_VERSION)
    app.setFont(QFont(FONT, 9))
    app.setStyleSheet(STYLE)
    _install_crash_log()
    caret_cleaner = CaretCleaner(app)
    app.installEventFilter(caret_cleaner)
    window = MainWindow()
    window.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
