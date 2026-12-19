"""自适应 Tag 分组气泡：按原作品折叠、角色合并、单行完整显示。"""

from __future__ import annotations

from dataclasses import dataclass, field

from PySide6.QtCore import QRect, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPen
from PySide6.QtWidgets import QFrame, QScrollArea, QSizePolicy, QVBoxLayout, QWidget

FONT = "Microsoft YaHei UI"

CHIP_COLORS = [
    "#4f7cff", "#3a9d7a", "#8a63d2", "#b9823e",
    "#2f9aa8", "#c05a7a", "#6b7f3a", "#5d6bb0",
]
R18_CHIP_COLORS = ["#d9536f", "#c05a7a", "#b04a63", "#d16a85"]
DRESS_CHIP_COLORS = ["#b9823e", "#a8743a", "#c08a4a", "#9c6a33"]
OTHER_CHIP_COLORS = ["#7a8699", "#6b7f3a", "#3f8f8f", "#8a7a6b"]


@dataclass
class TagEntry:
    key: str
    label: str
    count: int
    section: str
    group: str
    tags: list[str] = field(default_factory=list)
    members: list[tuple[str, int]] = field(default_factory=list)
    all_members: bool = False
    child_keys: list[str] = field(default_factory=list)
    parent_key: str = ""
    checked: bool = False
    disabled: bool = False
    hidden: bool = False
    hover: bool = False
    color: str = ""
    rect: QRect = field(default_factory=QRect)

    @property
    def tag(self) -> str:
        return self.key

    @property
    def text(self) -> str:
        return self.label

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
        if self.all_members:
            return "%s · 共 %d 个作品\n点击筛选该作品全部内容，选中后在下方显示角色" % (
                self.label,
                self.count,
            )
        aliases = " · 已合并 %d 个同义 Tag" % len(self.tags) if len(self.tags) > 1 else ""
        return "%s · %d 个作品%s\n左键选择，右键禁用/恢复" % (
            self.label,
            self.count,
            aliases,
        )


class TagFlowCanvas(QWidget):
    tag_clicked = Signal(str, bool)
    tag_right_clicked = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMouseTracking(True)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.entries: dict[str, TagEntry] = {}
        self.sections: list[dict] = []
        self._section_index: dict[str, list[TagEntry]] = {}
        self._kinds: dict[str, str] = {}
        self.collapsed: set[str] = set()
        self.query = ""
        self._known_sections: set[str] = set()
        self._draw_items: list[tuple] = []
        self._hit_entries: list[TagEntry] = []
        self._header_hits: list[dict] = []
        self._hover_key = ""
        self._last_width = -1
        self._relayouting = False
        self._chip_font = QFont(FONT, 9)
        self._chip_metrics = QFontMetrics(self._chip_font)
        self._header_font = QFont(FONT, 10)
        self._header_font.setBold(True)
        self._sub_font = QFont(FONT, 8)
        self._count_font = QFont(FONT, 8)

    # ---------------------------------------------------------------- 数据

    def set_sections(self, sections: list[dict]) -> None:
        self.sections = sections or []
        self.entries = {}
        self._section_index = {}
        self._kinds = {
            str(section.get("title") or ""): str(section.get("kind") or "")
            for section in self.sections
        }
        titles: set[str] = set()

        def make_entry(group: dict, title: str, parent_key: str = "") -> TagEntry:
            key = str(group.get("key") or group.get("label") or "")
            entry = TagEntry(
                key=key,
                label=str(group.get("label") or key),
                count=int(group.get("count") or 0),
                section=title,
                group=str(group.get("title") or ""),
                tags=[str(tag) for tag in group.get("tags") or []],
                members=list(group.get("members") or []),
                all_members=bool(group.get("all")),
                parent_key=parent_key,
            )
            entry.color = self._chip_color(key, title)
            self.entries[key] = entry
            return entry

        for section in self.sections:
            title = str(section.get("title") or "")
            titles.add(title)
            bucket = self._section_index.setdefault(title, [])
            for group in section.get("groups") or []:
                entry = make_entry(group, title)
                if not entry.key:
                    continue
                bucket.append(entry)
                for child_group in group.get("children") or []:
                    child = make_entry(child_group, title, entry.key)
                    if child.key:
                        entry.child_keys.append(child.key)
        self.collapsed &= titles
        for title in titles - self._known_sections:
            if self._kinds.get(title) != "works":
                self.collapsed.add(title)
        self._known_sections = titles
        self._last_width = -1
        self.relayout()

    def set_query(self, query: str, refresh: bool = True) -> None:
        query = str(query or "")
        if query == self.query:
            return
        self.query = query
        if refresh:
            self.relayout()

    @staticmethod
    def _chip_color(key: str, section: str) -> str:
        if section == "R18":
            palette = R18_CHIP_COLORS
        elif section == "服饰":
            palette = DRESS_CHIP_COLORS
        elif section == "其他":
            palette = OTHER_CHIP_COLORS
        else:
            palette = CHIP_COLORS
        return palette[sum(ord(char) for char in key) % len(palette)]

    def reset_states(self) -> None:
        for entry in self.entries.values():
            entry.checked = False
            entry.disabled = False
        self.update()

    def _work_visible(self, entry: TagEntry) -> bool:
        if not entry.hidden:
            return True
        return any(
            key in self.entries and not self.entries[key].hidden
            for key in entry.child_keys
        )

    def _section_entries(self, title: str) -> list[TagEntry]:
        entries = self._section_index.get(title, [])
        if self._kinds.get(title) == "works":
            return [entry for entry in entries if self._work_visible(entry)]
        return [entry for entry in entries if not entry.hidden]

    def _section_expanded(self, title: str) -> bool:
        if self.query.strip():
            return bool(self._section_entries(title))
        return title not in self.collapsed

    # ---------------------------------------------------------------- 布局

    def relayout(self) -> None:
        if self._relayouting:
            return
        self._relayouting = True
        try:
            for entry in self.entries.values():
                entry.rect = QRect()
            width = max(320, self.width())
            margin = 10
            content_width = max(120, width - margin * 2)
            chip_height = max(26, self._chip_metrics.height() + 9)
            header_height = 30
            sub_height = 20
            gap_x = 6
            gap_y = 7
            y = margin
            longest = 0
            draw_items: list[tuple] = []
            hits: list[TagEntry] = []
            header_hits: list[dict] = []

            for section in self.sections:
                title = str(section.get("title") or "")
                kind = str(section.get("kind") or "")
                entries = self._section_entries(title)
                if not entries:
                    continue
                header_rect = QRect(margin, y, content_width, header_height)

                if kind == "works":
                    expanded = self._section_expanded(title)
                    tri_rect = QRect(margin + 2, y + (header_height - 18) // 2, 18, 18)
                    draw_items.append(("header", section, header_rect, tri_rect, QRect(), None))
                    header_hits.append(
                        {
                            "title": title,
                            "rect": header_rect,
                            "pill": QRect(),
                            "entry": None,
                        }
                    )
                    y += header_height
                    if not expanded:
                        y += 2
                        continue
                    x = margin
                    for entry in entries:
                        x, y = self._place_chip(
                            entry, x, y, margin, content_width,
                            chip_height, gap_x, gap_y, draw_items, hits,
                        )
                        longest = max(longest, entry.rect.width())
                    y += chip_height + gap_y
                    for entry in entries:
                        child_entries = [
                            self.entries[key]
                            for key in entry.child_keys
                            if key in self.entries and not self.entries[key].hidden
                        ]
                        if not child_entries:
                            continue
                        if not (
                            entry.checked
                            or self.query.strip()
                            or any(child.checked for child in child_entries)
                        ):
                            continue
                        draw_items.append(
                            ("subheader", "角色 · %s · %d 个选项" % (entry.label, len(child_entries)),
                             QRect(margin + 4, y, content_width, sub_height))
                        )
                        y += sub_height + 2
                        x = margin
                        for child in child_entries:
                            x, y = self._place_chip(
                                child, x, y, margin, content_width,
                                chip_height, gap_x, gap_y, draw_items, hits,
                            )
                            longest = max(longest, child.rect.width())
                        y += chip_height + gap_y
                    y += 6
                    continue

                all_entry = self.entries.get(str(section.get("all_key") or ""))
                if all_entry is not None and all_entry.hidden:
                    all_entry = None
                expanded = self._section_expanded(title)
                tri_rect = QRect(margin + 2, y + (header_height - 18) // 2, 18, 18)
                pill_rect = QRect()
                if all_entry is not None:
                    pill_width = min(
                        content_width - 30,
                        self._chip_metrics.horizontalAdvance(all_entry.label) + 28,
                    )
                    pill_rect = QRect(
                        margin + 22,
                        y + (header_height - chip_height) // 2,
                        max(40, pill_width),
                        chip_height,
                    )
                    all_entry.rect = pill_rect
                    longest = max(longest, pill_rect.width() + 22)
                draw_items.append(("header", section, header_rect, tri_rect, pill_rect, all_entry))
                header_hits.append(
                    {
                        "title": title,
                        "rect": header_rect,
                        "pill": pill_rect,
                        "entry": all_entry,
                    }
                )
                y += header_height

                if expanded:
                    children = [entry for entry in entries if entry is not all_entry]
                    order: list[str] = []
                    buckets: dict[str, list[TagEntry]] = {}
                    for entry in children:
                        if entry.group not in buckets:
                            buckets[entry.group] = []
                            order.append(entry.group)
                        buckets[entry.group].append(entry)
                    for group_title in order:
                        if group_title and group_title != title:
                            draw_items.append(
                                ("subheader", group_title,
                                 QRect(margin + 4, y, content_width, sub_height))
                            )
                            y += sub_height + 2
                        x = margin
                        for entry in buckets[group_title]:
                            x, y = self._place_chip(
                                entry, x, y, margin, content_width,
                                chip_height, gap_x, gap_y, draw_items, hits,
                            )
                            longest = max(longest, entry.rect.width())
                        y += chip_height + gap_y
                    y += 6
                else:
                    y += 2

            self._draw_items = draw_items
            self._hit_entries = hits
            self._header_hits = header_hits
            self.setMinimumWidth(max(1, longest + margin * 2))
            self.setMinimumHeight(max(40, y + margin))
            self.update()
        finally:
            self._relayouting = False

    def _place_chip(
        self, entry: TagEntry, x: int, y: int, margin: int, content_width: int,
        chip_height: int, gap_x: int, gap_y: int,
        draw_items: list[tuple], hits: list[TagEntry],
    ) -> tuple[int, int]:
        chip_width = self._chip_metrics.horizontalAdvance(entry.label) + 26
        if x > margin and x + chip_width > margin + content_width:
            x = margin
            y += chip_height + gap_y
        entry.rect = QRect(x, y, chip_width, chip_height)
        draw_items.append(("chip", entry))
        hits.append(entry)
        return x + chip_width + gap_x, y

    def sizeHint(self) -> QSize:
        return QSize(600, max(120, self.minimumHeight()))

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        if event.size().width() != self._last_width:
            self._last_width = event.size().width()
            self.relayout()

    # ---------------------------------------------------------------- 绘制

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
                _kind, section, rect, tri_rect, pill_rect, all_entry = item
                if not rect.intersects(clip):
                    continue
                title = str(section.get("title") or "")
                expanded = self._section_expanded(title)
                painter.setFont(self._sub_font)
                painter.setPen(QPen(QColor("#8a93a0")))
                painter.drawText(
                    tri_rect,
                    Qt.AlignmentFlag.AlignCenter,
                    "▾" if expanded else "▸",
                )
                painter.setFont(self._header_font)
                if all_entry is not None and pill_rect.isValid():
                    self._paint_chip(painter, all_entry, pill_rect, colors)
                else:
                    painter.setPen(QPen(QColor("#1f2329")))
                    painter.drawText(
                        rect.adjusted(24, 0, -110, 0),
                        Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                        title,
                    )
                painter.setFont(self._count_font)
                painter.setPen(QPen(QColor("#9aa2ad")))
                painter.drawText(
                    rect.adjusted(0, 0, -8, 0),
                    Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight,
                    "%d 个作品" % int(section.get("total") or 0),
                )
            elif kind == "subheader":
                _kind, title, rect = item
                if not rect.intersects(clip):
                    continue
                painter.setFont(self._sub_font)
                painter.setPen(QPen(QColor("#6b7280")))
                painter.drawText(rect, Qt.AlignmentFlag.AlignVCenter, title)
            else:
                entry: TagEntry = item[1]
                if not entry.rect.intersects(clip):
                    continue
                self._paint_chip(painter, entry, entry.rect, colors)
        painter.end()

    def _paint_chip(self, painter, entry: TagEntry, rect: QRect, colors: dict) -> None:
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
        painter.drawRoundedRect(rect, 6, 6)
        if entry.checked:
            painter.setPen(QPen(QColor("#ffffff"), 1))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(rect.adjusted(1, 1, -1, -1), 5, 5)
        font = QFont(self._chip_font)
        if entry.disabled:
            font.setStrikeOut(True)
        painter.setFont(font)
        painter.setPen(QPen(QColor("#9aa2ad" if entry.disabled else "#ffffff")))
        painter.drawText(
            rect.adjusted(13, 0, -13, 0),
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
            entry.label,
        )

    # ---------------------------------------------------------------- 交互

    def _entry_at(self, point):
        for entry in reversed(self._hit_entries):
            if entry.rect.contains(point):
                return entry
        return None

    def _header_at(self, point):
        for hit in self._header_hits:
            pill = hit["pill"]
            if hit["entry"] is not None and pill.isValid() and pill.contains(point):
                return hit
            if hit["rect"].contains(point):
                return hit
        return None

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        point = event.position().toPoint()
        entry = self._entry_at(point)
        hover_key = entry.key if entry else ""
        if hover_key != self._hover_key:
            if self._hover_key:
                old = self.entries.get(self._hover_key)
                if old:
                    old.hover = False
            self._hover_key = hover_key
            if entry:
                entry.hover = True
            self.update()
        if entry:
            self.setToolTip(entry.tooltip())
            self.setCursor(Qt.CursorShape.PointingHandCursor)
        elif self._header_at(point):
            header = self._header_at(point)
            kind = self._kinds.get(str(header.get("title") or ""), "")
            self.setToolTip(
                "点击折叠/展开原作品" if kind == "works" else "点击展开/折叠分类"
            )
            self.setCursor(Qt.CursorShape.PointingHandCursor)
        else:
            self.setToolTip("")
            self.unsetCursor()
        super().mouseMoveEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        if self._hover_key:
            entry = self.entries.get(self._hover_key)
            if entry:
                entry.hover = False
            self._hover_key = ""
            self.update()
        self.unsetCursor()
        super().leaveEvent(event)

    def mousePressEvent(self, event) -> None:  # noqa: N802
        point = event.position().toPoint()
        header = self._header_at(point)
        if header is not None:
            entry = header["entry"]
            if entry is not None and header["pill"].contains(point):
                if event.button() == Qt.MouseButton.RightButton:
                    self.tag_right_clicked.emit(entry.key)
                    return
                if event.button() == Qt.MouseButton.LeftButton and not entry.disabled:
                    entry.checked = not entry.checked
                    self.relayout()
                    self.tag_clicked.emit(entry.key, entry.checked)
                    return
            if event.button() == Qt.MouseButton.LeftButton:
                title = header["title"]
                if title in self.collapsed:
                    self.collapsed.discard(title)
                else:
                    self.collapsed.add(title)
                self.relayout()
                return
        entry = self._entry_at(point)
        if entry is not None:
            if event.button() == Qt.MouseButton.RightButton:
                self.tag_right_clicked.emit(entry.key)
                return
            if event.button() == Qt.MouseButton.LeftButton and not entry.disabled:
                entry.checked = not entry.checked
                self.relayout()
                self.tag_clicked.emit(entry.key, entry.checked)
                return
        super().mousePressEvent(event)


class TagFlowList(QWidget):
    """对外的 Tag 分组气泡列表。"""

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

    def _relay_click(self, key: str, checked: bool) -> None:
        if not self.signalsBlocked():
            self.tag_clicked.emit(key, checked)

    def _relay_right(self, key: str) -> None:
        if not self.signalsBlocked():
            self.tag_right_clicked.emit(key)

    def set_sections(self, sections: list[dict]) -> None:
        self.canvas.set_sections(sections)

    def set_query(self, query: str, refresh: bool = True) -> None:
        self.canvas.set_query(query, refresh)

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
        self.canvas.relayout()
