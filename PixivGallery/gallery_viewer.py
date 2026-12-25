"""图片查看器：缩放、翻页、全屏、沉浸模式与收藏。"""

from __future__ import annotations

import os
import random
from pathlib import Path

from PySide6.QtCore import (
    QEasingCurve,
    QEvent,
    QPoint,
    QPointF,
    QPropertyAnimation,
    QRect,
    QRectF,
    QSize,
    Qt,
    QTimer,
    QUrl,
    QVariantAnimation,
    Signal,
)
from PySide6.QtGui import (
    QColor,
    QDesktopServices,
    QFont,
    QFontMetrics,
    QImage,
    QImageReader,
    QKeySequence,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
)
from PySide6.QtWidgets import (
    QAbstractSpinBox,
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QFrame,
    QGraphicsDropShadowEffect,
    QGraphicsOpacityEffect,
    QGraphicsPixmapItem,
    QGraphicsScene,
    QGraphicsView,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSlider,
    QSpinBox,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from gallery_model import ACTION_LABELS, Media, Work, friendly_token, video_poster

FONT = "Microsoft YaHei UI"
MAX_DISPLAY_PIXELS = 20_000_000
MAX_DISPLAY_SIDE = 7000


def read_display_image(path: Path) -> QImage:
    """读取图片；超大图限制像素数，避免解码时卡死或占满内存。"""
    reader = QImageReader(str(path))
    reader.setAutoTransform(True)
    size = reader.size()
    if size.isValid() and size.width() > 0 and size.height() > 0:
        width, height = size.width(), size.height()
        scale = min(
            1.0,
            MAX_DISPLAY_SIDE / max(width, height),
            (MAX_DISPLAY_PIXELS / float(width * height)) ** 0.5,
        )
        if scale < 1.0:
            reader.setScaledSize(
                QSize(max(1, int(width * scale)), max(1, int(height * scale)))
            )
    return reader.read()


class ImageCanvas(QGraphicsView):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._scene = QGraphicsScene(self)
        self._item = QGraphicsPixmapItem()
        self._scene.addItem(self._item)
        self.setScene(self._scene)
        self.setBackgroundBrush(QColor("#0d0f12"))
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.setResizeAnchor(QGraphicsView.ViewportAnchor.AnchorViewCenter)
        self.setDragMode(QGraphicsView.DragMode.ScrollHandDrag)
        self.setRenderHints(QPainter.RenderHint.SmoothPixmapTransform | QPainter.RenderHint.Antialiasing)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.zoom_factor = 1.0
        self.wheel_callback = None
        self.double_click_callback = None
        self.key_callback = None
        self.resize_callback = None

    def set_image(self, image: QImage) -> None:
        self._item.setPixmap(QPixmap.fromImage(image))
        self._scene.setSceneRect(self._item.boundingRect())
        self.zoom_factor = 1.0
        self._fit()

    def clear_image(self) -> None:
        self._item.setPixmap(QPixmap())
        self.zoom_factor = 1.0

    def _fit(self) -> None:
        if self._item.pixmap().isNull():
            return
        self.resetTransform()
        self.fitInView(self._item, Qt.AspectRatioMode.KeepAspectRatio)

    def reset_zoom(self) -> None:
        self.zoom_factor = 1.0
        self._fit()

    def zoom_by(self, factor: float) -> None:
        if self._item.pixmap().isNull():
            return
        target = max(0.25, min(8.0, self.zoom_factor * factor))
        if abs(target - self.zoom_factor) < 0.001:
            return
        self.scale(target / self.zoom_factor, target / self.zoom_factor)
        self.zoom_factor = target

    def wheelEvent(self, event):
        if self.wheel_callback:
            self.wheel_callback(event)
        else:
            event.ignore()

    def mouseDoubleClickEvent(self, event):
        if self.double_click_callback:
            self.double_click_callback(event)
        else:
            super().mouseDoubleClickEvent(event)

    def keyPressEvent(self, event):
        if self.key_callback:
            self.key_callback(event)
        else:
            super().keyPressEvent(event)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.zoom_factor == 1.0:
            self._fit()
        if self.resize_callback:
            self.resize_callback()


def _paint_nx_text(painter: QPainter, text: str, size: int, opacity: float, outline: bool) -> None:
    """在已平移到中心的坐标系中绘制 n/x 文本。"""
    if not text or opacity <= 0:
        return
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setOpacity(opacity)
    font = QFont("Segoe UI", size, QFont.Weight.Bold)
    metrics = QFontMetrics(font)
    text_rect = metrics.boundingRect(text)
    x = -text_rect.width() / 2.0 - text_rect.left()
    baseline = (metrics.ascent() - metrics.descent()) / 2.0
    path = QPainterPath()
    path.addText(QPointF(x, baseline), font, text)
    if outline:
        pen = QPen(
            QColor(0, 0, 0, 220),
            max(2.0, size / 12.0),
            Qt.PenStyle.SolidLine,
            Qt.PenCapStyle.RoundCap,
            Qt.PenJoinStyle.RoundJoin,
        )
        painter.strokePath(path, pen)
    painter.fillPath(path, QColor(255, 255, 255, 245))
    painter.restore()


class PageIndicator(QWidget):
    """可配置字号、透明度与描边的 n/x 浮层。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._text = ""
        self._opacity = 1.0
        self._size = 46
        self._outline = False
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground)
        self.setStyleSheet("background: transparent;")

    def set_options(self, size: int, opacity_percent: int, outline: bool) -> None:
        self._size = max(16, min(96, int(size)))
        self._opacity = max(0.0, min(1.0, opacity_percent / 100.0))
        self._outline = bool(outline)
        self.adjustSize()
        self.update()

    def set_text(self, text: str) -> None:
        self._text = text
        self.adjustSize()
        self.update()

    def set_opacity(self, value: float) -> None:
        self._opacity = max(0.0, min(1.0, float(value)))
        self.update()

    def opacity(self) -> float:
        return self._opacity

    def sizeHint(self) -> QSize:
        metrics = QFontMetrics(QFont("Segoe UI", self._size, QFont.Weight.Bold))
        return QSize(metrics.horizontalAdvance(self._text) + 30, metrics.height() + 22)

    def paintEvent(self, event) -> None:
        if not self._text or self._opacity <= 0:
            return
        painter = QPainter(self)
        painter.translate(self.width() / 2.0, self.height() / 2.0)
        _paint_nx_text(painter, self._text, self._size, self._opacity, self._outline)


class IndicatorPreview(QWidget):
    """选项窗口里的 n/x 实时预览，按固定比例缩小以显示字号变化。"""

    SCALE = 0.32

    def __init__(self, parent=None):
        super().__init__(parent)
        self._text = "3/12"
        self._size = 46
        self._opacity = 1.0
        self._outline = False
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setStyleSheet("background: transparent;")

    def set_options(self, size: int, opacity_percent: int, outline: bool) -> None:
        self._size = max(16, min(96, int(size)))
        self._opacity = max(0.0, min(1.0, opacity_percent / 100.0))
        self._outline = bool(outline)
        self.update()

    def paintEvent(self, event) -> None:
        if not self._text or self._opacity <= 0:
            return
        painter = QPainter(self)
        painter.translate(self.width() / 2.0, self.height() / 2.0)
        painter.scale(self.SCALE, self.SCALE)
        _paint_nx_text(painter, self._text, self._size, self._opacity, self._outline)


class ViewerTitleBar(QFrame):
    def __init__(self, viewer):
        super().__init__(viewer)
        self.viewer = viewer
        self.setObjectName("TopBar")
        self._drag_offset = None

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and not self.viewer.isMaximized():
            self._drag_offset = event.globalPosition().toPoint() - self.viewer.frameGeometry().topLeft()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._drag_offset is not None:
            self.viewer.move(event.globalPosition().toPoint() - self._drag_offset)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        self._drag_offset = None
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.viewer.toggle_maximized()
            event.accept()
            return
        super().mouseDoubleClickEvent(event)


class ViewerOptionsDialog(QDialog):
    """查看器细节选项：n/x 外观、连播与自动播放。"""

    def __init__(self, viewer):
        super().__init__(
            viewer,
            Qt.WindowType.Dialog | Qt.WindowType.FramelessWindowHint,
        )
        self.viewer = viewer
        self._drag_offset = None
        self.setWindowTitle("查看选项")
        self.setModal(True)
        self.setFixedSize(530, 400)
        self.setStyleSheet(
            "QDialog { background: #f2f4f7; }"
            "QFrame#OptionsRoot { background: #f2f4f7; border: 1px solid #cfd7e1; }"
            "QLabel { color: #1f2329; background: transparent; }"
            "QLabel#Muted { color: #6b7280; }"
            "QCheckBox { color: #1f2329; background: transparent; spacing: 8px; }"
            "QCheckBox::indicator { width: 16px; height: 16px; background: #ffffff;"
            " border: 1px solid #7c8798; border-radius: 4px; }"
            "QCheckBox::indicator:hover { border-color: #2f6bff; }"
            "QCheckBox::indicator:checked { background: #2f6bff; border: 1px solid #2f6bff; }"
            "QLineEdit { background: transparent; color: #1f2329; border: none;"
            " selection-background-color: #ffffff; selection-color: #1f2329; }"
            "QWidget#PlainRow { background: transparent; }"
            "QComboBox { background: #ffffff; color: #1f2329; border: 1px solid #d5dbe4;"
            " border-radius: 6px; padding: 4px 8px; min-width: 110px; min-height: 20px; }"
            "QComboBox::drop-down { border: none; width: 20px; }"
            "QComboBox QAbstractItemView { background: #ffffff; color: #1f2329;"
            " border: 1px solid #d5dbe4; selection-background-color: #e8efff;"
            " selection-color: #1f2329; }"
            "QSpinBox, QDoubleSpinBox { background: #ffffff; color: #1f2329;"
            " border: 1px solid #d5dbe4; border-radius: 6px; padding: 4px 8px;"
            " min-height: 20px; selection-background-color: #ffffff;"
            " selection-color: #1f2329; }"
            "QToolButton#StepButton { background: #ffffff; color: #1f2329;"
            " border: 1px solid #98a2b3; border-radius: 6px;"
            " font-size: 16px; font-weight: 700; padding: 0px; }"
            "QToolButton#StepButton:hover { background: #e8efff; border-color: #2f6bff;"
            " color: #2f6bff; }"
            "QToolButton#StepButton:pressed { background: #d7e3ff; border-color: #2f6bff; }"
            "QPushButton { background: #ffffff; border: 1px solid #d5dbe4; border-radius: 6px;"
            " padding: 6px 16px; color: #1f2329; }"
            "QPushButton:hover { background: #f6f8fa; }"
            "QPushButton#Primary { background: #2f6bff; border: 1px solid #2f6bff;"
            " color: #ffffff; }"
            "QPushButton#Primary:hover { background: #2a60e6; border-color: #2a60e6; }"
            "QSlider { background: transparent; }"
            "QSlider::groove:horizontal { height: 4px; background: #dfe5ee; border-radius: 2px; }"
            "QSlider::sub-page:horizontal { background: #2f6bff; border-radius: 2px; }"
            "QSlider::handle:horizontal { width: 14px; margin: -6px 0;"
            " background: #2f6bff; border-radius: 7px; }"
            "QFrame#PreviewFrame { background: #14171c; border: 1px solid #2c333d;"
            " border-radius: 10px; }"
        )
        config = getattr(viewer.controller, "config", None)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        root = QFrame()
        root.setObjectName("OptionsRoot")
        outer.addWidget(root)

        layout = QVBoxLayout(root)
        layout.setContentsMargins(18, 14, 18, 14)
        layout.setSpacing(8)

        title = QLabel("查看选项")
        title.setFont(QFont(FONT, 12, QFont.Weight.Bold))
        layout.addWidget(title)

        grid = QGridLayout()
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(8)
        grid.setColumnStretch(1, 1)

        grid.addWidget(QLabel("n/x 字号"), 0, 0)
        self.size_spin = QSpinBox()
        self.size_spin.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.NoButtons)
        self.size_spin.setRange(16, 96)
        self.size_spin.setSuffix(" px")
        self.size_spin.setValue(int(getattr(config, "view_nx_size", 46)))
        grid.addWidget(self._spin_row(self.size_spin), 0, 1)

        grid.addWidget(QLabel("n/x 透明度"), 1, 0)
        self.opacity_slider = QSlider(Qt.Orientation.Horizontal)
        self.opacity_slider.setRange(10, 100)
        self.opacity_slider.setValue(int(getattr(config, "view_nx_opacity", 100)))
        self.opacity_value = QLabel("%d%%" % self.opacity_slider.value())
        self.opacity_value.setMinimumWidth(38)
        self.opacity_slider.valueChanged.connect(
            lambda value: self.opacity_value.setText("%d%%" % value)
        )
        opacity_row = QWidget()
        opacity_row.setObjectName("PlainRow")
        opacity_layout = QHBoxLayout(opacity_row)
        opacity_layout.setContentsMargins(0, 0, 0, 0)
        opacity_layout.setSpacing(8)
        opacity_layout.addWidget(self.opacity_slider, 1)
        opacity_layout.addWidget(self.opacity_value)
        grid.addWidget(opacity_row, 1, 1)

        self.visible_check = QCheckBox("显示 n/x 页码")
        self.visible_check.setChecked(bool(getattr(config, "view_nx_visible", True)))
        grid.addWidget(self.visible_check, 2, 1)

        self.outline_check = QCheckBox("n/x 文字描边")
        self.outline_check.setChecked(bool(getattr(config, "view_nx_outline", False)))
        grid.addWidget(self.outline_check, 3, 1)

        self.continuous_check = QCheckBox("连播：最后一张后进入下一个作品")
        self.continuous_check.setChecked(bool(getattr(config, "view_continuous", True)))
        grid.addWidget(self.continuous_check, 4, 0, 1, 2)

        grid.addWidget(QLabel("自动播放间隔"), 5, 0)
        self.interval_spin = QDoubleSpinBox()
        self.interval_spin.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.NoButtons)
        self.interval_spin.setRange(1.0, 60.0)
        self.interval_spin.setDecimals(1)
        self.interval_spin.setSingleStep(0.5)
        self.interval_spin.setSuffix(" 秒")
        self.interval_spin.setValue(float(getattr(config, "view_autoplay_interval", 3.0)))
        grid.addWidget(self._spin_row(self.interval_spin), 5, 1)

        grid.addWidget(QLabel("播放顺序"), 6, 0)
        self.order_box = QComboBox()
        self.order_box.addItem("顺序播放", "sequential")
        self.order_box.addItem("乱序播放", "random")
        self.order_box.setCurrentIndex(
            1 if getattr(config, "view_play_order", "sequential") == "random" else 0
        )
        grid.addWidget(self.order_box, 6, 1)

        grid.addWidget(QLabel("顺序方向"), 7, 0)
        self.direction_box = QComboBox()
        self.direction_box.addItem("正序", "forward")
        self.direction_box.addItem("倒序", "reverse")
        self.direction_box.setCurrentIndex(
            1 if getattr(config, "view_play_direction", "forward") == "reverse" else 0
        )
        grid.addWidget(self.direction_box, 7, 1)
        self.order_box.currentIndexChanged.connect(self._sync_direction)
        self._sync_direction()

        self.preview_frame = QFrame()
        self.preview_frame.setObjectName("PreviewFrame")
        self.preview_frame.setFixedSize(190, 170)
        preview_layout = QVBoxLayout(self.preview_frame)
        preview_layout.setContentsMargins(8, 8, 8, 8)
        preview_layout.setSpacing(6)
        preview_title = QLabel("预览（约为实际的 1/3）")
        preview_title.setStyleSheet("color: #7f8a99; background: transparent; font-size: 8pt;")
        preview_title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        preview_layout.addWidget(preview_title, 0, Qt.AlignmentFlag.AlignHCenter)
        self.preview_indicator = IndicatorPreview(self.preview_frame)
        preview_layout.addWidget(self.preview_indicator, 1)
        self.preview_hint = QLabel("n/x 已隐藏")
        self.preview_hint.setStyleSheet("color: #7f8a99; background: transparent; font-size: 9pt;")
        self.preview_hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        preview_layout.addWidget(self.preview_hint, 1, Qt.AlignmentFlag.AlignCenter)
        grid.addWidget(self.preview_frame, 0, 2, 5, 1, Qt.AlignmentFlag.AlignTop)

        layout.addLayout(grid)
        layout.addStretch(1)

        hint = QLabel("自动播放按钮在查看器顶部；n/x 会按上面的设置显示。")
        hint.setObjectName("Muted")
        hint.setWordWrap(True)
        layout.addWidget(hint)

        button_row = QHBoxLayout()
        button_row.setSpacing(8)
        self.apply_btn = QPushButton("应用")
        self.apply_btn.clicked.connect(self._apply)
        self.ok_btn = QPushButton("确定")
        self.ok_btn.setObjectName("Primary")
        self.ok_btn.clicked.connect(self.accept)
        self.cancel_btn = QPushButton("取消")
        self.cancel_btn.clicked.connect(self.reject)
        button_row.addWidget(self.apply_btn)
        button_row.addStretch(1)
        button_row.addWidget(self.ok_btn)
        button_row.addWidget(self.cancel_btn)
        layout.addLayout(button_row)

        self.size_spin.valueChanged.connect(self._refresh_preview)
        self.opacity_slider.valueChanged.connect(self._refresh_preview)
        self.outline_check.toggled.connect(self._refresh_preview)
        self.visible_check.toggled.connect(self._refresh_preview)
        self._refresh_preview()

    def _spin_row(self, spin) -> QWidget:
        row = QWidget()
        row.setObjectName("PlainRow")
        row_layout = QHBoxLayout(row)
        row_layout.setContentsMargins(0, 0, 0, 0)
        row_layout.setSpacing(4)
        row_layout.addWidget(spin, 1)
        minus = self._step_button("−", "减小")
        plus = self._step_button("+", "增大")
        minus.clicked.connect(lambda checked=False: self._step_spin(spin, -1))
        plus.clicked.connect(lambda checked=False: self._step_spin(spin, 1))
        row_layout.addWidget(minus)
        row_layout.addWidget(plus)
        return row

    def _step_button(self, text: str, tooltip: str) -> QToolButton:
        button = QToolButton()
        button.setObjectName("StepButton")
        button.setText(text)
        button.setToolTip(tooltip)
        button.setFixedSize(30, 30)
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        return button

    def _step_spin(self, spin, direction: int) -> None:
        spin.setValue(spin.value() + direction * spin.singleStep())
        line = spin.lineEdit()
        if line is not None:
            line.deselect()

    def _refresh_preview(self) -> None:
        visible = self.visible_check.isChecked()
        self.preview_indicator.set_options(
            self.size_spin.value(),
            self.opacity_slider.value(),
            self.outline_check.isChecked(),
        )
        self.preview_indicator.setVisible(visible)
        self.preview_hint.setVisible(not visible)

    def _sync_direction(self) -> None:
        self.direction_box.setEnabled(self.order_box.currentData() == "sequential")

    def _apply(self) -> None:
        config = getattr(self.viewer.controller, "config", None)
        if config is not None:
            config.view_nx_visible = self.visible_check.isChecked()
            config.view_nx_size = self.size_spin.value()
            config.view_nx_opacity = self.opacity_slider.value()
            config.view_nx_outline = self.outline_check.isChecked()
            config.view_continuous = self.continuous_check.isChecked()
            config.view_autoplay_interval = self.interval_spin.value()
            config.view_play_order = str(self.order_box.currentData())
            config.view_play_direction = str(self.direction_box.currentData())
            save = getattr(config, "save", None)
            if callable(save):
                save()
        self.viewer.apply_view_options()
        self.viewer.flash_indicator()

    def accept(self) -> None:
        self._apply()
        super().accept()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and event.position().y() <= 40:
            self._drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._drag_offset is not None and event.buttons() & Qt.MouseButton.LeftButton:
            self.move(event.globalPosition().toPoint() - self._drag_offset)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        self._drag_offset = None
        super().mouseReleaseEvent(event)


class ImageViewer(QWidget):
    closed = Signal()
    work_changed = Signal(object)

    def __init__(self, works: list[Work], work_index: int, controller, parent=None, session=None):
        super().__init__(
            parent,
            Qt.WindowType.Window | Qt.WindowType.FramelessWindowHint,
        )
        self.infinite_session = session
        self._infinite_key = session.current_key if session is not None else ""
        self.works = list(works) if works else []
        if session is not None:
            current = session.current_work()
            if current is not None:
                self.works = [current]
        self.work_index = max(0, min(work_index, len(self.works) - 1)) if self.works else 0
        self.media_index = 0
        self.controller = controller
        self.immersive = False
        self._previous_maximized = False
        self._resize_margin = 6
        self.autoplay_running = False
        self._fade_timer = QTimer(self)
        self._fade_timer.setSingleShot(True)
        self._fade_timer.timeout.connect(self._fade_indicator)

        self.setWindowTitle("Pixiv 图库 - 查看")
        self.resize(1280, 860)
        self.setMinimumSize(640, 480)
        self.setMouseTracking(True)
        self.setStyleSheet(
            "QWidget { background: #0d0f12; }"
            "QFrame#TopBar { background: #171a1f; }"
            "QLabel { color: #ffffff; background: transparent; }"
            "QToolButton { color: #d6dbe3; background: transparent; border: none; padding: 6px 10px;"
            " border-radius: 6px; font-size: 13px; }"
            "QToolButton:hover { background: #262c35; }"
            "QToolButton:pressed { background: #262c35; }"
            "QToolButton#PlayButton { background: #ffffff; color: #111418; padding: 10px 24px;"
            " border-radius: 8px; font-size: 14px; }"
            "QToolButton#PlayButton:hover { background: #f0f2f5; }"
        )

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        self.top_bar = ViewerTitleBar(self)
        self.top_bar.setFixedHeight(54)
        self.top_bar.setMouseTracking(True)
        top_layout = QHBoxLayout(self.top_bar)
        top_layout.setContentsMargins(18, 5, 10, 5)
        top_layout.setSpacing(8)

        info_box = QVBoxLayout()
        info_box.setSpacing(1)
        self.title_label = QLabel("")
        self.title_label.setFont(QFont(FONT, 12, QFont.Weight.Bold))
        self.sub_label = QLabel("")
        self.sub_label.setStyleSheet("color: #9aa3af; font-size: 9pt;")
        info_box.addWidget(self.title_label)
        info_box.addWidget(self.sub_label)
        top_layout.addLayout(info_box, 1)

        self.work_fav_btn = self._tool_button("♡ 作品", "收藏/取消收藏作品（F）")
        self.image_fav_btn = self._tool_button("☆ 本图", "收藏/取消收藏当前图片（G）")
        self.xp_btn = self._tool_button("✧ XP", "标记/取消符合XP")
        self.reset_btn = self._tool_button("还原", "还原为默认缩放（R）")
        self.options_btn = self._tool_button("选项", "查看器细节选项")
        self.autoplay_btn = self._tool_button("自动播放", "开始/暂停自动播放（J）")
        self.immersive_btn = self._tool_button("沉浸", "沉浸模式（F12）")
        for button in (
            self.work_fav_btn, self.image_fav_btn, self.xp_btn, self.reset_btn,
            self.options_btn, self.autoplay_btn, self.immersive_btn,
        ):
            top_layout.addWidget(button)
        top_layout.addSpacing(6)
        self.minimize_btn = self._tool_button("—", "最小化")
        self.maximize_btn = self._tool_button("□", "最大化")
        self.close_btn = self._tool_button("✕", "关闭图片（Esc）")
        for button in (self.minimize_btn, self.maximize_btn, self.close_btn):
            top_layout.addWidget(button)
        self.work_fav_btn.clicked.connect(self.toggle_favorite_work)
        self.image_fav_btn.clicked.connect(self.toggle_favorite_image)
        self.xp_btn.clicked.connect(self.toggle_xp_work)
        self.reset_btn.clicked.connect(self.reset_zoom)
        self.options_btn.clicked.connect(self.open_options)
        self.autoplay_btn.clicked.connect(self.toggle_autoplay)
        self.immersive_btn.clicked.connect(self.toggle_immersive)
        self.minimize_btn.clicked.connect(self.showMinimized)
        self.maximize_btn.clicked.connect(self.toggle_maximized)
        self.close_btn.clicked.connect(self.close)
        layout.addWidget(self.top_bar)

        self.canvas = ImageCanvas(self)
        self.canvas.wheel_callback = self.handle_wheel
        self.canvas.double_click_callback = self.handle_double_click
        self.canvas.key_callback = self.handle_key
        self.canvas.resize_callback = self.layout_overlays
        layout.addWidget(self.canvas, 1)

        self.canvas.viewport().setMouseTracking(True)
        self.canvas.setMouseTracking(True)
        self.canvas.viewport().installEventFilter(self)
        self.canvas.installEventFilter(self)
        self.top_bar.installEventFilter(self)

        self.page_indicator = PageIndicator(self.canvas)
        self.page_indicator.hide()

        self._fade_animation = QVariantAnimation(self)
        self._fade_animation.setDuration(520)
        self._fade_animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._fade_animation.valueChanged.connect(self.page_indicator.set_opacity)
        self._fade_animation.finished.connect(self.page_indicator.hide)

        self.play_btn = QToolButton(self.canvas)
        self.play_btn.setObjectName("PlayButton")
        self.play_btn.setText("▶  播放动图")
        self.play_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.play_btn.clicked.connect(self.open_video)
        self.play_btn.hide()

        self.autoplay_timer = QTimer(self)
        self.autoplay_timer.timeout.connect(self._autoplay_tick)

        self.toast_label = QLabel(self.canvas)
        self.toast_label.setFont(QFont(FONT, 10))
        self.toast_label.setStyleSheet(
            "background: #171a1f; color: #ffffff; border: 1px solid #2c333d;"
            " border-radius: 8px; padding: 8px 14px;"
        )
        self.toast_label.hide()
        self._toast_timer = QTimer(self)
        self._toast_timer.setSingleShot(True)
        self._toast_timer.timeout.connect(self.toast_label.hide)

        self.show_work(self.work_index, 0)
        self.apply_view_options()
        self.canvas.setFocus()

    # ---------------------------------------------------------------- 基础

    def _tool_button(self, text: str, tooltip: str) -> QToolButton:
        button = QToolButton(self.top_bar)
        button.setText(text)
        button.setToolTip(tooltip)
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        button.setFont(QFont(FONT, 9))
        return button

    def current_work(self) -> Work | None:
        if self.infinite_session is not None:
            return self.infinite_session.current_work()
        if not self.works:
            return None
        return self.works[self.work_index]

    def current_media(self) -> Media:
        work = self.current_work()
        return work.media[self.media_index]

    def show_work(self, work_index: int, media_index: int = 0) -> None:
        if self.infinite_session is not None:
            work = self.infinite_session.current_work()
            if work is None or not work.media:
                self.close()
                return
            self.media_index = 0
            self.load_media()
            self.work_changed.emit(work)
            return
        if not self.works:
            self.close()
            return
        self.work_index = max(0, min(work_index, len(self.works) - 1))
        work = self.current_work()
        if not work.media:
            return
        self.media_index = max(0, min(media_index, len(work.media) - 1))
        self.load_media()
        self.work_changed.emit(work)

    def load_media(self) -> None:
        work = self.current_work()
        if work is None or not work.media:
            self.close()
            return
        if self.infinite_session is not None:
            self._infinite_key = self.infinite_session.current_key
        media = self.current_media()
        self.setWindowTitle("%s - Pixiv 图库" % work.title)
        self.title_label.setText(work.title)
        self.sub_label.setText("%d / %d · %s" % (self.media_index + 1, len(work.media), work.author))
        self.update_favorite_buttons()
        self.play_btn.hide()

        if media.kind == "video":
            poster = video_poster(media.path)
            if poster:
                image = read_display_image(poster)
            else:
                image = QImage()
            if image.isNull():
                image = self._text_image("动图作品\n点击播放按钮用系统播放器打开")
            self.canvas.set_image(image)
            if not self.immersive:
                self.play_btn.show()
        else:
            image = read_display_image(media.path)
            if image.isNull():
                image = self._text_image("无法读取这张图片\n%s" % media.path.name)
            self.canvas.set_image(image)

        self.layout_overlays()
        self.flash_indicator()

    def _text_image(self, text: str) -> QImage:
        image = QImage(1000, 620, QImage.Format_RGB32)
        image.fill(QColor("#16191e"))
        painter = QPainter(image)
        painter.setPen(QColor("#c7ceda"))
        painter.setFont(QFont(FONT, 16))
        painter.drawText(image.rect(), Qt.AlignmentFlag.AlignCenter, text)
        painter.end()
        return image

    def update_favorite_buttons(self) -> None:
        work = self.current_work()
        media = self.current_media()
        work_fav = self.controller.is_work_favorite(work)
        image_fav = self.controller.is_image_favorite(work, media)
        self.work_fav_btn.setText("♥ 作品" if work_fav else "♡ 作品")
        self.work_fav_btn.setStyleSheet("color: #ff7b8a;" if work_fav else "")
        self.image_fav_btn.setText("★ 本图" if image_fav else "☆ 本图")
        self.image_fav_btn.setStyleSheet("color: #ffd166;" if image_fav else "")
        xp_check = getattr(self.controller, "is_work_xp", None)
        xp_marked = bool(xp_check(work)) if callable(xp_check) else False
        self.xp_btn.setText("✦ XP" if xp_marked else "✧ XP")
        self.xp_btn.setStyleSheet("color: #7dd3fc;" if xp_marked else "")

    # ---------------------------------------------------------------- 翻页

    def step_image(self, delta: int) -> None:
        if self._advance(delta):
            self._restart_autoplay_countdown()

    def _advance(self, delta: int, allow_cross: bool | None = None) -> bool:
        """切换到相邻图片；连播开启时跨作品衔接。返回是否成功切换。"""
        if allow_cross is None:
            config = getattr(self.controller, "config", None)
            allow_cross = bool(getattr(config, "view_continuous", True))
        work = self.current_work()
        if work is None or not work.media:
            self.close()
            return False
        if (
            self.infinite_session is not None
            and self._infinite_key
            and self.infinite_session.current_key != self._infinite_key
        ):
            # 当前作品已被删除并被会话自动跳过，直接显示新的当前作品
            self.media_index = 0
            self.load_media()
            self.work_changed.emit(work)
            return True
        target = self.media_index + delta
        if 0 <= target < len(work.media):
            self.media_index = target
            self.load_media()
            return True
        if not allow_cross:
            return False
        if self.infinite_session is not None:
            target_work = (
                self.infinite_session.next_work()
                if delta > 0
                else self.infinite_session.previous_work()
            )
            if target_work is None:
                return False
            self.media_index = 0 if delta > 0 else max(0, len(target_work.media) - 1)
            self.load_media()
            self.work_changed.emit(target_work)
            return True
        if delta > 0 and self.work_index + 1 < len(self.works):
            self.work_index += 1
            self.media_index = 0
            self.load_media()
            self.work_changed.emit(self.current_work())
            return True
        if delta < 0 and self.work_index > 0:
            self.work_index -= 1
            self.media_index = max(0, len(self.current_work().media) - 1)
            self.load_media()
            self.work_changed.emit(self.current_work())
            return True
        return False

    def step_work(self, delta: int) -> None:
        if self.infinite_session is not None:
            target_work = (
                self.infinite_session.next_work()
                if delta > 0
                else self.infinite_session.previous_work()
            )
            if target_work is None:
                if not self.infinite_session.has_works():
                    self.close()
                return
            self.media_index = 0
            self.load_media()
            self.work_changed.emit(target_work)
            self._restart_autoplay_countdown()
            return
        target = self.work_index + delta
        if target < 0 or target >= len(self.works):
            return
        self.work_index = target
        self.media_index = 0
        self.load_media()
        self.work_changed.emit(self.current_work())
        self._restart_autoplay_countdown()

    def refresh_infinite_work(self) -> None:
        """无限随机中删除当前作品后，切换到下一张有效作品并重新计时。"""
        if self.infinite_session is None:
            return
        work = self.infinite_session.current_work()
        if work is None or not work.media:
            self.close()
            return
        self.media_index = 0
        self.load_media()
        self.work_changed.emit(work)
        self._restart_autoplay_countdown()

    def flash_indicator(self) -> None:
        config = getattr(self.controller, "config", None)
        if self.immersive or not bool(getattr(config, "view_nx_visible", True)):
            return
        work = self.current_work()
        if work is None or not work.media:
            self.page_indicator.hide()
            return
        text = "%d / %d" % (self.media_index + 1, len(work.media))
        self.page_indicator.set_text(text)
        self._fade_animation.stop()
        base_opacity = max(0.0, min(1.0, getattr(config, "view_nx_opacity", 100) / 100.0))
        self.page_indicator.set_opacity(base_opacity)
        self.page_indicator.show()
        self.page_indicator.raise_()
        self.layout_overlays()
        self._fade_timer.start(620)

    def _fade_indicator(self) -> None:
        self._fade_animation.stop()
        self._fade_animation.setStartValue(self.page_indicator.opacity())
        self._fade_animation.setEndValue(0.0)
        self._fade_animation.start()

    def layout_overlays(self) -> None:
        if not hasattr(self, "page_indicator"):
            return
        size = self.canvas.size()
        self.page_indicator.adjustSize()
        self.page_indicator.move(
            max(0, (size.width() - self.page_indicator.width()) // 2),
            max(24, int(size.height() * 0.16) - self.page_indicator.height() // 2),
        )
        self.play_btn.adjustSize()
        self.play_btn.move(
            max(0, (size.width() - self.play_btn.width()) // 2),
            max(0, (size.height() - self.play_btn.height()) // 2),
        )
        self.toast_label.adjustSize()
        self.toast_label.move(
            max(0, (size.width() - self.toast_label.width()) // 2),
            max(0, size.height() - self.toast_label.height() - 36),
        )

    # ---------------------------------------------------------------- 缩放

    def zoom(self, factor: float) -> None:
        self.canvas.zoom_by(factor)

    def reset_zoom(self) -> None:
        self.canvas.reset_zoom()

    # ---------------------------------------------------------------- 窗口与选项

    def toggle_maximized(self) -> None:
        if self.immersive:
            return
        if self.isMaximized():
            self.showNormal()
            self._sync_max_button()
        else:
            self.showMaximized()
            self._sync_max_button()
        self.canvas.setFocus()

    def _sync_max_button(self) -> None:
        if self.isMaximized():
            self.maximize_btn.setText("❐")
            self.maximize_btn.setToolTip("窗口化")
        else:
            self.maximize_btn.setText("□")
            self.maximize_btn.setToolTip("最大化")

    def handle_double_click(self, event) -> None:
        if self.immersive:
            self.toggle_immersive()
            return
        self.toggle_maximized()
        event.accept()

    def toggle_immersive(self) -> None:
        if self.immersive:
            self.exit_immersive()
        else:
            self.enter_immersive()

    def enter_immersive(self) -> None:
        if self.immersive:
            return
        self.immersive = True
        self._previous_maximized = self.isMaximized()
        self.top_bar.hide()
        self.page_indicator.hide()
        self.play_btn.hide()
        self.toast_label.hide()
        self.canvas.setCursor(Qt.CursorShape.BlankCursor)
        self.showFullScreen()
        self.canvas.setFocus()

    def exit_immersive(self) -> None:
        if not self.immersive:
            return
        self.immersive = False
        self.canvas.unsetCursor()
        if self._previous_maximized:
            self.showMaximized()
        else:
            self.showNormal()
        self._sync_max_button()
        self.top_bar.show()
        work = self.current_work()
        media = work.media[self.media_index] if work and work.media else None
        self.play_btn.setVisible(bool(media and media.kind == "video"))
        self.canvas.setFocus()
        self.layout_overlays()
        self.flash_indicator()

    # ---------------------------------------------------------------- 选项与自动播放

    def apply_view_options(self) -> None:
        config = getattr(self.controller, "config", None)
        self.page_indicator.set_options(
            int(getattr(config, "view_nx_size", 46)),
            int(getattr(config, "view_nx_opacity", 100)),
            bool(getattr(config, "view_nx_outline", False)),
        )
        if not bool(getattr(config, "view_nx_visible", True)):
            self._fade_timer.stop()
            self._fade_animation.stop()
            self.page_indicator.hide()
        if self.autoplay_running:
            interval = max(1.0, float(getattr(config, "view_autoplay_interval", 3.0)))
            self.autoplay_timer.start(int(interval * 1000))
        if self.page_indicator.isVisible():
            self.layout_overlays()

    def open_options(self) -> None:
        dialog = ViewerOptionsDialog(self)
        dialog.move(self.frameGeometry().center() - dialog.rect().center())
        dialog.exec()
        self.canvas.setFocus()

    def toggle_autoplay(self) -> None:
        if self.autoplay_running:
            self.stop_autoplay(notify=True)
        else:
            self.start_autoplay()

    def start_autoplay(self) -> None:
        config = getattr(self.controller, "config", None)
        interval = max(1.0, float(getattr(config, "view_autoplay_interval", 3.0)))
        self.autoplay_running = True
        self.autoplay_timer.start(int(interval * 1000))
        self.autoplay_btn.setText("暂停播放")
        self.autoplay_btn.setToolTip("暂停自动播放")
        if self.infinite_session is not None:
            label = getattr(self.infinite_session, "label", "无限随机播放")
            self.show_toast(
                "%s：第 %d 轮 · 剩余 %d 个 · 每 %.1f 秒切换"
                % (label, self.infinite_session.round, self.infinite_session.remaining_count(), interval)
            )
        else:
            self.show_toast("自动播放：每 %.1f 秒切换" % interval)

    def _restart_autoplay_countdown(self) -> None:
        """手动翻页后重新开始自动播放倒计时。"""
        if not self.autoplay_running:
            return
        config = getattr(self.controller, "config", None)
        interval = max(1.0, float(getattr(config, "view_autoplay_interval", 3.0)))
        self.autoplay_timer.start(int(interval * 1000))

    def stop_autoplay(self, notify: bool = False) -> None:
        self.autoplay_timer.stop()
        self.autoplay_running = False
        self.autoplay_btn.setText("自动播放")
        self.autoplay_btn.setToolTip("开始/暂停自动播放")
        if notify:
            self.show_toast("已暂停自动播放")

    def _autoplay_tick(self) -> None:
        if self.infinite_session is not None:
            if not self._advance(1):
                if not self.infinite_session.has_works():
                    self.close()
                else:
                    self.stop_autoplay()
            return
        config = getattr(self.controller, "config", None)
        order = str(getattr(config, "view_play_order", "sequential"))
        if order == "random":
            if not self._random_step():
                self.stop_autoplay()
            return
        direction = str(getattr(config, "view_play_direction", "forward"))
        delta = 1 if direction == "forward" else -1
        if not self._advance(delta):
            self.stop_autoplay()

    def _random_step(self) -> bool:
        if len(self.works) > 1:
            candidates = [i for i in range(len(self.works)) if i != self.work_index]
            target_work = random.choice(candidates)
            target_media = self.works[target_work].media
            media_index = random.randrange(len(target_media)) if target_media else 0
            self.show_work(target_work, media_index)
            return True
        work = self.current_work()
        if len(work.media) <= 1:
            return False
        candidates = [i for i in range(len(work.media)) if i != self.media_index]
        self.media_index = random.choice(candidates)
        self.load_media()
        return True

    # ---------------------------------------------------------------- 边框缩放

    def _edge_flags(self, point: QPoint) -> Qt.Edge:
        if self.isMaximized() or self.isFullScreen():
            return Qt.Edge(0)
        margin = self._resize_margin
        width = self.width()
        height = self.height()
        edges = Qt.Edge(0)
        if point.x() <= margin:
            edges |= Qt.Edge.LeftEdge
        elif point.x() >= width - margin:
            edges |= Qt.Edge.RightEdge
        if point.y() <= margin:
            edges |= Qt.Edge.TopEdge
        elif point.y() >= height - margin:
            edges |= Qt.Edge.BottomEdge
        return edges

    @staticmethod
    def _cursor_for_edges(edges: Qt.Edge) -> Qt.CursorShape | None:
        if edges == (Qt.Edge.LeftEdge | Qt.Edge.TopEdge):
            return Qt.CursorShape.SizeFDiagCursor
        if edges == (Qt.Edge.RightEdge | Qt.Edge.BottomEdge):
            return Qt.CursorShape.SizeFDiagCursor
        if edges == (Qt.Edge.RightEdge | Qt.Edge.TopEdge):
            return Qt.CursorShape.SizeBDiagCursor
        if edges == (Qt.Edge.LeftEdge | Qt.Edge.BottomEdge):
            return Qt.CursorShape.SizeBDiagCursor
        if edges & (Qt.Edge.LeftEdge | Qt.Edge.RightEdge):
            return Qt.CursorShape.SizeHorCursor
        if edges & (Qt.Edge.TopEdge | Qt.Edge.BottomEdge):
            return Qt.CursorShape.SizeVerCursor
        return None

    def eventFilter(self, obj, event):
        if obj in (self.canvas.viewport(), self.canvas, self.top_bar):
            if event.type() == QEvent.Type.MouseMove:
                widget = obj if isinstance(obj, QWidget) else self.canvas.viewport()
                point = widget.mapTo(self, event.position().toPoint())
                cursor = self._cursor_for_edges(self._edge_flags(point))
                if cursor is None:
                    if widget is not self.top_bar:
                        widget.unsetCursor()
                else:
                    widget.setCursor(cursor)
            elif (
                event.type() == QEvent.Type.MouseButtonPress
                and event.button() == Qt.MouseButton.LeftButton
            ):
                widget = obj if isinstance(obj, QWidget) else self.canvas.viewport()
                point = widget.mapTo(self, event.position().toPoint())
                edges = self._edge_flags(point)
                if edges:
                    handle = self.windowHandle()
                    if handle is not None:
                        handle.startSystemResize(edges)
                    return True
            elif (
                event.type() == QEvent.Type.ContextMenu
                and obj in (self.canvas.viewport(), self.canvas)
            ):
                self.show_context_menu(event.globalPos())
                return True
        return super().eventFilter(obj, event)

    def leaveEvent(self, event):
        self.canvas.viewport().unsetCursor()
        super().leaveEvent(event)

    # ---------------------------------------------------------------- 收藏

    def execute(self, action: str) -> None:
        if action == "prev_image":
            self.step_image(-1)
        elif action == "next_image":
            self.step_image(1)
        elif action == "zoom_in":
            self.zoom(1.25)
        elif action == "zoom_out":
            self.zoom(1 / 1.25)
        elif action == "zoom_reset":
            self.reset_zoom()
        elif action == "prev_work":
            self.step_work(-1)
        elif action == "next_work":
            self.step_work(1)
        elif action == "autoplay":
            self.toggle_autoplay()
        elif action == "immersive":
            self.toggle_immersive()
        elif action == "close_image":
            self.close()
        elif action == "favorite_work":
            self.toggle_favorite_work()
        elif action == "favorite_image":
            self.toggle_favorite_image()

    def favorite_work_only(self) -> None:
        work = self.current_work()
        if self.controller.is_work_favorite(work):
            self.show_toast("这个作品已经收藏过了")
            return
        ok, message = self.controller.favorite_work(work)
        self.show_toast(message)
        if ok:
            self.update_favorite_buttons()

    def favorite_image_only(self) -> None:
        work = self.current_work()
        media = self.current_media()
        if self.controller.is_image_favorite(work, media):
            self.show_toast("这张图已经收藏过了")
            return
        ok, message = self.controller.favorite_image(work, media)
        self.show_toast(message)
        if ok:
            self.update_favorite_buttons()

    def toggle_favorite_work(self) -> None:
        work = self.current_work()
        if self.controller.is_work_favorite(work):
            self.unfavorite_work()
        else:
            self.favorite_work_only()

    def toggle_xp_work(self) -> None:
        work = self.current_work()
        marked = self.controller.is_work_xp(work)
        ok, message = self.controller.set_work_xp(work, not marked)
        self.show_toast(message)
        if not ok:
            return
        self.update_favorite_buttons()
        if marked and self.controller.is_xp_view():
            self.close()

    def toggle_favorite_image(self) -> None:
        work = self.current_work()
        media = self.current_media()
        if self.controller.is_image_favorite(work, media):
            self.unfavorite_image()
        else:
            self.favorite_image_only()

    def unfavorite_work(self) -> None:
        work = self.current_work()
        if not self.controller.is_work_favorite(work):
            self.show_toast("这个作品还没有收藏")
            return
        ok, message = self.controller.unfavorite_work(work)
        self.show_toast(message)
        if ok:
            self.update_favorite_buttons()
            if self.controller.is_favorites_view():
                self.close()

    def unfavorite_image(self) -> None:
        work = self.current_work()
        media = self.current_media()
        if not self.controller.is_image_favorite(work, media):
            self.show_toast("这张图还没有收藏")
            return
        ok, message = self.controller.unfavorite_image(work, media)
        self.show_toast(message)
        if ok:
            self.update_favorite_buttons()

    def show_toast(self, message: str) -> None:
        if not message:
            return
        if self.immersive:
            return
        self.toast_label.setText(message)
        self.toast_label.adjustSize()
        self.toast_label.show()
        self.toast_label.raise_()
        self.layout_overlays()
        self._toast_timer.start(1800)

    # ---------------------------------------------------------------- 输入

    def show_context_menu(self, global_pos) -> None:
        """查看图片时右键复用图库的作品菜单。"""
        if not self.works:
            return
        work = self.current_work()
        if work is None:
            self.close()
            return
        self.controller.show_work_context_menu([work], work, global_pos)
        if self.infinite_session is not None:
            return
        if work.folder.exists():
            return
        index = self.work_index
        self.works = [item for item in self.works if item.folder.exists()]
        if not self.works:
            self.close()
            return
        self.show_work(min(index, len(self.works) - 1), 0)

    def handle_key(self, event) -> None:
        key = event.key()
        if key == Qt.Key.Key_Escape:
            if self.immersive:
                self.exit_immersive()
            else:
                self.close()
            event.accept()
            return
        if key == Qt.Key.Key_Space:
            self.execute("next_image")
            event.accept()
            return
        token = QKeySequence(event.keyCombination()).toString(QKeySequence.SequenceFormat.PortableText)
        if token:
            actions = self.controller.binding_map().get(token, [])
            for action in actions:
                self.execute(action)
        event.accept()

    def handle_wheel(self, event) -> None:
        delta = event.angleDelta().y()
        if delta == 0:
            event.ignore()
            return
        modifiers = event.modifiers()
        prefix = ""
        if modifiers & Qt.KeyboardModifier.ControlModifier:
            prefix += "Ctrl+"
        if modifiers & Qt.KeyboardModifier.ShiftModifier:
            prefix += "Shift+"
        if modifiers & Qt.KeyboardModifier.AltModifier:
            prefix += "Alt+"
        token = prefix + ("WheelUp" if delta > 0 else "WheelDown")
        actions = self.controller.binding_map().get(token, [])
        for action in actions:
            self.execute(action)
        event.accept()

    def keyPressEvent(self, event):
        self.handle_key(event)

    def open_video(self) -> None:
        media = self.current_media()
        if media.kind != "video":
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(media.path.resolve())))

    # ---------------------------------------------------------------- 生命周期

    def changeEvent(self, event):
        super().changeEvent(event)
        if (
            event.type() == QEvent.Type.WindowStateChange
            and not self.immersive
            and hasattr(self, "maximize_btn")
        ):
            self._sync_max_button()

    def closeEvent(self, event):
        self.canvas.unsetCursor()
        self._fade_timer.stop()
        self._fade_animation.stop()
        self.autoplay_timer.stop()
        self.autoplay_running = False
        self.closed.emit()
        super().closeEvent(event)
