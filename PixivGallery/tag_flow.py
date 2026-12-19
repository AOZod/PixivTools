"""自适应 Tag 气泡列表：单行完整显示、按宽度自动换行。"""

from __future__ import annotations

from dataclasses import dataclass, field

from PySide6.QtCore import QRect, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPen
from PySide6.QtWidgets import QFrame, QScrollArea, QSizePolicy, QVBoxLayout, QWidget

from tag_taxonomy import display_tag

FONT = "Microsoft YaHei UI"

CHIP_COLORS = [
    "#4f7cff", "#3a9d7a", "#8a63d2", "#b9823e",
    "#2f9aa8", "#c05a7a", "#6b7f3a", "#5d6bb0",
]
R18_CHIP_COLORS = ["#d9536f", "#c05a7a", "#b04a63", "#d16a85"]
OTHER_CHIP_COLORS = ["#7a8699", "#6b7f3a", "#3f8f8f", "#8a7a6b"]


@dataclass
class TagEntry:
    tag: str
    count: int
    section: str
    group: str
    text: str
    checked: bool = False
    disabled: bool = False
    hidden: bool = False
    hover: bool = False
    color: str = ""
    rect: QRect = field(default_factory=QRect)

    def setHidden(self, hidden: bool) -> None:  # noqa: N802 - 兼容 Qt 命名
        self.hidden = bool(hidden)

    def isHidden(self) -> bool:  # noqa: N802
        return self.hidden

    def setCheckState(self, state) -> None:  # noqa: N802
        self.checked = state == Qt.CheckState.Checked

    def checkState(self):  # noqa: N802
        return Qt.CheckState.Checked if self.checked else Qt.CheckState.Unchecked

    def set_checked(self, checked: bool) -> None:
        self.checked = bool(checked)

    def set_disabled(self, disabled: bool) -> None:
        self.disabled = bool(disabled)
        if self.disabled:
            self.checked = False

    def tooltip(self) -> str:
        return "%s · %d 个作品\n左键选择，右键禁用/恢复" % (self.tag, self.count)


class TagFlowCanvas(QWidget):
    tag_clicked = Signal(str, bool)
    tag_right_clicked = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMouseTracking(True)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.entries: dict[str, TagEntry] = {}
        self.sections: list[dict] = []
        self._draw_items: list[tuple] = []
        self._hit_entries: list[TagEntry] = []
        self._hover_tag = ""
        self._last_width = -1
        self._relayouting = False
        self._chip_font = QFont(FONT, 9)
        self._chip_metrics = QFontMetrics(self._chip_font)
        self._header_font = QFont(FONT, 10)
        self._header_font.setBold(True)
        self._sub_font = QFont(FONT, 8)
        self._count_font = QFont(FONT, 8)

    def set_sections(self, sections: list[dict]) -> None:
        self.sections = sections or []
        self.entries = {}
        for section in self.sections:
            title = str(section.get("title") or "")
            for group in section.get("groups") or []:
                group_title = str(group.get("title") or "")
                for tag, count in group.get("tags") or []:
                    tag = str(tag)
                    entry = TagEntry(
                        tag=tag,
                        count=int(count),
                        section=title,
                        group=group_title,
                        text="#" + display_tag(tag),
                    )
                    entry.color = self._chip_color(tag, title)
                    self.entries[tag] = entry
        self._last_width = -1
        self.relayout()

    @staticmethod
    def _chip_color(tag: str, section: str) -> str:
        if section == "R18":
            palette = R18_CHIP_COLORS
        elif section == "其他":
            palette = OTHER_CHIP_COLORS
        else:
            palette = CHIP_COLORS
        return palette[sum(ord(char) for char in tag) % len(palette)]

    def reset_states(self) -> None:
        for entry in self.entries.values():
            entry.checked = False
            entry.disabled = False
        self.update()

    def relayout(self) -> None:
        if self._relayouting:
            return
        self._relayouting = True
        try:
            width = max(320, self.width())
            margin = 10
            content_width = max(120, width - margin * 2)
            chip_height = max(26, self._chip_metrics.height() + 9)
            header_height = 28
            sub_height = 20
            gap_x = 6
            gap_y = 7
            y = margin
            longest = 0
            draw_items: list[tuple] = []
            hits: list[TagEntry] = []

            for section in self.sections:
                title = str(section.get("title") or "")
                groups = section.get("groups") or []
                visible_groups = []
                for group in groups:
                    visible = [
                        entry
                        for entry in self.entries.values()
                        if entry.section == title
                        and entry.group == str(group.get("title") or "")
                        and not entry.hidden
                    ]
                    if visible:
                        visible_groups.append((group, visible))
                if not visible_groups:
                    continue

                draw_items.append(
                    ("header", title, int(section.get("total") or 0), QRect(margin, y, content_width, header_height))
                )
                y += header_height + 2
                for group, visible in visible_groups:
                    group_title = str(group.get("title") or "")
                    if group_title and group_title != title:
                        draw_items.append(
                            ("subheader", group_title, QRect(margin, y, content_width, sub_height))
                        )
                        y += sub_height + 2
                    x = margin
                    for entry in visible:
                        chip_width = self._chip_metrics.horizontalAdvance(entry.text) + 26
                        longest = max(longest, chip_width)
                        if x > margin and x + chip_width > margin + content_width:
                            x = margin
                            y += chip_height + gap_y
                        entry.rect = QRect(x, y, chip_width, chip_height)
                        draw_items.append(("chip", entry))
                        hits.append(entry)
                        x += chip_width + gap_x
                    y += chip_height + gap_y
                y += 6

            self._draw_items = draw_items
            self._hit_entries = hits
            self.setMinimumWidth(max(1, longest + margin * 2))
            self.setMinimumHeight(max(40, y + margin))
            self.update()
        finally:
            self._relayouting = False

    def sizeHint(self) -> QSize:
        return QSize(600, max(120, self.minimumHeight()))

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        if event.size().width() != self._last_width:
            self._last_width = event.size().width()
            self.relayout()

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.fillRect(self.rect(), QColor("#ffffff"))
        colors = {
            str(section.get("title") or ""): str(section.get("color") or "#4f7cff")
            for section in self.sections
        }
        clip = event.rect()
        for item in self._draw_items:
            kind = item[0]
            if kind == "header":
                _kind, title, total, rect = item
                if not rect.intersects(clip):
                    continue
                painter.setFont(self._header_font)
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QColor(colors.get(title, "#4f7cff")))
                painter.drawRoundedRect(rect.x(), rect.center().y() - 4, 4, 8, 2, 2)
                painter.setPen(QPen(QColor("#1f2329")))
                painter.drawText(
                    rect.adjusted(10, 0, 0, 0),
                    Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                    title,
                )
                if total:
                    painter.setFont(self._count_font)
                    painter.setPen(QPen(QColor("#9aa2ad")))
                    painter.drawText(
                        rect,
                        Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight,
                        "%d 个作品" % total,
                    )
            elif kind == "subheader":
                _kind, title, rect = item
                if not rect.intersects(clip):
                    continue
                painter.setFont(self._sub_font)
                painter.setPen(QPen(QColor("#6b7280")))
                painter.drawText(rect, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, title)
            else:
                entry: TagEntry = item[1]
                if not entry.rect.intersects(clip):
                    continue
                if entry.disabled:
                    background = QColor("#e9edf2")
                elif entry.checked:
                    background = QColor("#2f6bff")
                else:
                    background = QColor(entry.color or colors.get(entry.section, "#4f7cff"))
                    if entry.hover:
                        background = background.lighter(108)
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(background)
                painter.drawRoundedRect(entry.rect, 6, 6)
                if entry.checked:
                    painter.setPen(QPen(QColor("#ffffff"), 1))
                    painter.setBrush(Qt.BrushStyle.NoBrush)
                    painter.drawRoundedRect(entry.rect.adjusted(1, 1, -1, -1), 5, 5)
                font = QFont(self._chip_font)
                if entry.disabled:
                    font.setStrikeOut(True)
                painter.setFont(font)
                painter.setPen(QPen(QColor("#9aa2ad" if entry.disabled else "#ffffff")))
                painter.drawText(
                    entry.rect.adjusted(12, 0, -12, 0),
                    Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                    entry.text,
                )
        painter.end()

    def _entry_at(self, point):
        for entry in reversed(self._hit_entries):
            if entry.rect.contains(point):
                return entry
        return None

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        entry = self._entry_at(event.position().toPoint())
        hover_tag = entry.tag if entry else ""
        if hover_tag != self._hover_tag:
            if self._hover_tag:
                old = self.entries.get(self._hover_tag)
                if old:
                    old.hover = False
            self._hover_tag = hover_tag
            if entry:
                entry.hover = True
            self.update()
        if entry:
            self.setToolTip(entry.tooltip())
            self.setCursor(Qt.CursorShape.PointingHandCursor)
        else:
            self.setToolTip("")
            self.unsetCursor()
        super().mouseMoveEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        if self._hover_tag:
            entry = self.entries.get(self._hover_tag)
            if entry:
                entry.hover = False
            self._hover_tag = ""
            self.update()
        self.unsetCursor()
        super().leaveEvent(event)

    def mousePressEvent(self, event) -> None:  # noqa: N802
        entry = self._entry_at(event.position().toPoint())
        if entry is not None:
            if event.button() == Qt.MouseButton.RightButton:
                self.tag_right_clicked.emit(entry.tag)
                return
            if event.button() == Qt.MouseButton.LeftButton and not entry.disabled:
                entry.checked = not entry.checked
                self.update()
                self.tag_clicked.emit(entry.tag, entry.checked)
                return
        super().mousePressEvent(event)


class TagFlowList(QWidget):
    """对外的 Tag 气泡列表，兼容原先 tag_list 的常用接口。"""

    tag_clicked = Signal(str, bool)
    tag_right_clicked = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self.scroll = QScrollArea(self)
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.scroll.setStyleSheet("QScrollArea { background: #ffffff; border: none; }")
        self.canvas = TagFlowCanvas(self.scroll)
        self.scroll.setWidget(self.canvas)
        layout.addWidget(self.scroll)
        self.canvas.tag_clicked.connect(self._relay_click)
        self.canvas.tag_right_clicked.connect(self._relay_right)

    def _relay_click(self, tag: str, checked: bool) -> None:
        if not self.signalsBlocked():
            self.tag_clicked.emit(tag, checked)

    def _relay_right(self, tag: str) -> None:
        if not self.signalsBlocked():
            self.tag_right_clicked.emit(tag)

    def set_sections(self, sections: list[dict]) -> None:
        self.canvas.set_sections(sections)

    def items(self) -> dict[str, TagEntry]:
        return self.canvas.entries

    def clear(self) -> None:
        self.canvas.set_sections([])

    def refresh_layout(self) -> None:
        self.canvas.relayout()

    def reset_states(self) -> None:
        self.canvas.reset_states()

    def setUpdatesEnabled(self, enabled: bool) -> None:  # noqa: N802
        super().setUpdatesEnabled(enabled)
        self.canvas.setUpdatesEnabled(enabled)
        if enabled:
            self.canvas.relayout()

    def check_visible(self, checked) -> None:
        for entry in self.canvas.entries.values():
            if entry.hidden:
                continue
            entry.checked = (
                not entry.checked if checked is None else bool(checked)
            )
        self.canvas.update()
