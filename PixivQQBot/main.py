"""Pixiv 群每日翻牌：桌面控制台。"""

from __future__ import annotations

import faulthandler
import sys
import threading
import time
import traceback

from PySide6.QtCore import QObject, QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices, QFont, QIcon, QPainter, QPalette, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QSystemTrayIcon,
    QVBoxLayout,
    QWidget,
)

from bot import DailyBotService
from config import (
    APP_NAME,
    APP_VERSION,
    CONFIG_DIR,
    CONFIG_FILE,
    ERROR_FILE,
    GALLERY_INDEX,
    AppConfig,
    append_log as write_log,
    apply_autostart,
    parse_group_ids,
    parse_tags,
)
from daily_store import DailyStore, today_text
from gallery_index import GalleryLibrary
from onebot import OneBotClient

FONT = "Microsoft YaHei UI"

STYLE = """
QMainWindow, QWidget#Root { background: #f2f4f7; }
QDialog, QMessageBox { background: #ffffff; }
QMessageBox QLabel { color: #1f2329; }
QFrame#TopBar { background: #ffffff; border-bottom: 1px solid #e7ebf1; }
QFrame#Card { background: #ffffff; border: 1px solid #e6eaf0; border-radius: 12px; }
QLabel { color: #1f2329; }
QLabel#Title { font-size: 17pt; font-weight: 700; color: #1f2329; }
QLabel#Subtitle { color: #6b7280; font-size: 9pt; }
QLabel#SectionTitle { font-weight: 700; color: #1f2329; font-size: 10pt; }
QLabel#Muted { color: #6b7280; font-size: 9pt; }
QLabel#Status { color: #9aa2ad; font-size: 9pt; font-weight: 600; }
QLabel#Status[state="on"] { color: #0f9d58; }
QLabel#Today { color: #2f6bff; font-size: 9pt; font-weight: 600; }
QLineEdit, QSpinBox {
    background: #ffffff; color: #1f2329; border: 1px solid #dde1e6;
    border-radius: 6px; padding: 5px 8px; min-height: 20px;
}
QLineEdit:focus, QSpinBox:focus { border-color: #2f6bff; }
QSpinBox::up-button, QSpinBox::down-button {
    width: 16px; border: none; background: transparent;
}
QPushButton {
    background: #ffffff; border: 1px solid #dde1e6; border-radius: 6px;
    padding: 6px 14px; color: #1f2329;
}
QPushButton:hover { background: #f6f8fa; }
QPushButton:pressed { background: #eef1f5; }
QPushButton:disabled { color: #9aa2ad; background: #f6f7f9; }
QPushButton#Primary { background: #2f6bff; color: #ffffff; border: none; }
QPushButton#Primary:hover { background: #2a60e6; }
QPushButton#Primary:pressed { background: #2557cc; }
QPushButton#Primary:disabled { background: #aebfe8; color: #ffffff; }
QCheckBox { color: #1f2329; spacing: 8px; background: transparent; }
QCheckBox::indicator {
    width: 16px; height: 16px; background: #ffffff;
    border: 1px solid #b9c2cf; border-radius: 4px;
}
QCheckBox::indicator:hover { border-color: #2f6bff; }
QCheckBox::indicator:checked { background: #2f6bff; border: 1px solid #2f6bff; }
QPlainTextEdit#Log {
    background: #fbfcfe; color: #1f2329; border: 1px solid #e6eaf0;
    border-radius: 8px; padding: 8px; font-family: Consolas, "Microsoft YaHei UI";
    font-size: 9pt;
}
QScrollArea { background: transparent; border: none; }
QScrollArea > QWidget > QWidget { background: transparent; }
QMenu { background: #ffffff; border: 1px solid #dde1e6; padding: 4px; }
QMenu::item { padding: 6px 22px; border-radius: 5px; }
QMenu::item:selected { background: #e8efff; color: #1f2329; }
"""

HELP_DEPLOY = """1. 下载并安装 NapCatQQ（GitHub：NapNeko/NapCatQQ Releases），用它登录一个专门作为机器人的 QQ 号。

2. 打开 NapCat WebUI，在「网络配置」中新建：
   · HTTP 服务器：主机 127.0.0.1，端口 3000，并设置一个 Token；
   · HTTP 客户端（事件上报）：地址 http://127.0.0.1:5701/event，启用上报。

3. 在本程序填写相同的地址、Token、群号与监听端口，保存后点击「启动服务」。需要同时服务多个群聊时，群号之间用逗号或空格分隔；所有服务群共用同一套每日牌库与名额。每日牌库分为非R18与R18各 10 张，与本地图库每日随机互不互通。

4. 机器人 QQ 需要先加入你的群；默认把作品群发到当前群，也可以加「私信」参数改用私信（需要添加机器人为好友或群临时会话支持）。

5. 本程序只读取 PixivGallery 的图库索引，图库关闭也能运行；NapCat 负责 QQ 收发，两者互不干扰。

6. 修改端口、Token 或群号后需要重启服务；日志会提示每次连接与发送结果。"""


class Bridge(QObject):
    log = Signal(str)
    async_done = Signal(str, object)
    async_error = Signal(str, str)


class WheelSafeSpinBox(QSpinBox):
    """忽略鼠标滚轮，避免滚动设置页时误改数值。"""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.setFocusPolicy(Qt.StrongFocus)

    def wheelEvent(self, event) -> None:  # noqa: N802 - Qt 约定
        event.ignore()


class MainWindow(QMainWindow):
    def __init__(self, minimized: bool = False):
        super().__init__()
        self.config = AppConfig.load()
        self.store = DailyStore()
        self.library = GalleryLibrary()
        self.service: DailyBotService | None = None
        self.bridge = Bridge()
        self.bridge.log.connect(self.append_log_view)
        self.bridge.async_done.connect(self.on_async_done)
        self.bridge.async_error.connect(self.on_async_error)
        self._quitting = False
        self._tray_hint_shown = False

        self.setWindowTitle("%s %s" % (APP_NAME, APP_VERSION))
        self.setWindowIcon(make_icon())
        self.resize(1120, 760)
        self.setMinimumSize(960, 660)
        self.setStyleSheet(STYLE)

        self._build_ui()
        self._build_tray()
        self._load_to_widgets()
        self._update_status(False)
        self._tick()

        self.timer = QTimer(self)
        self.timer.timeout.connect(self._tick)
        self.timer.start(2000)

        QTimer.singleShot(150, self.refresh_library_stats)
        QTimer.singleShot(500, self._maybe_autostart)
        if minimized and self.tray.isVisible():
            QTimer.singleShot(0, self.hide)

    # ------------------------------------------------------------ 界面

    def _build_ui(self) -> None:
        root = QWidget()
        root.setObjectName("Root")
        self.setCentralWidget(root)
        outer = QVBoxLayout(root)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        top = QFrame()
        top.setObjectName("TopBar")
        top_layout = QHBoxLayout(top)
        top_layout.setContentsMargins(22, 16, 22, 16)
        top_layout.setSpacing(14)

        icon_label = QLabel()
        icon_label.setPixmap(make_icon().pixmap(QSize(44, 44)))
        icon_label.setFixedSize(44, 44)
        top_layout.addWidget(icon_label)

        titles = QVBoxLayout()
        titles.setSpacing(2)
        title = QLabel("Pixiv 群每日翻牌")
        title.setObjectName("Title")
        subtitle = QLabel(
            "每日非R18与R18各 10 张牌，群友每类最多翻 %d 张，默认群发"
            % self.config.slot_count
        )
        subtitle.setObjectName("Subtitle")
        titles.addWidget(title)
        titles.addWidget(subtitle)
        top_layout.addLayout(titles)
        top_layout.addStretch(1)

        status_box = QVBoxLayout()
        status_box.setSpacing(2)
        status_box.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.status_label = QLabel("未运行")
        self.status_label.setObjectName("Status")
        self.status_label.setAlignment(Qt.AlignRight)
        self.today_label = QLabel("今日 0/10")
        self.today_label.setObjectName("Today")
        self.today_label.setAlignment(Qt.AlignRight)
        status_box.addWidget(self.status_label)
        status_box.addWidget(self.today_label)
        top_layout.addLayout(status_box)

        self.start_button = QPushButton("启动服务")
        self.start_button.setObjectName("Primary")
        self.start_button.setFixedWidth(104)
        self.start_button.clicked.connect(self.start_service)
        top_layout.addWidget(self.start_button)

        self.stop_button = QPushButton("停止服务")
        self.stop_button.setFixedWidth(104)
        self.stop_button.clicked.connect(self.stop_service)
        top_layout.addWidget(self.stop_button)

        outer.addWidget(top)

        body = QHBoxLayout()
        body.setContentsMargins(18, 16, 18, 18)
        body.setSpacing(16)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setFixedWidth(442)
        left_host = QWidget()
        left_layout = QVBoxLayout(left_host)
        left_layout.setContentsMargins(0, 0, 4, 0)
        left_layout.setSpacing(14)

        card = QFrame()
        card.setObjectName("Card")
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(18, 16, 18, 18)
        card_layout.setSpacing(12)

        card_layout.addWidget(self._section("连接设置"))
        grid = QGridLayout()
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(9)
        grid.setColumnStretch(1, 1)
        row = 0

        self.api_edit = QLineEdit()
        self.api_edit.setPlaceholderText("http://127.0.0.1:3000")
        row = self._add_field(grid, row, "OneBot 地址", self.api_edit)

        self.token_edit = QLineEdit()
        self.token_edit.setEchoMode(QLineEdit.Password)
        self.token_edit.setPlaceholderText("与 NapCat HTTP 服务保持一致")
        row = self._add_field(grid, row, "Access Token", self.token_edit)

        self.group_edit = QLineEdit()
        self.group_edit.setPlaceholderText("例如 123456789，多个群用逗号分隔")
        row = self._add_field(grid, row, "服务群号", self.group_edit)
        group_hint = QLabel("多个群用逗号或空格分隔；所有服务群共用同一套每日牌库、总名额和每人每天 1 次限制。")
        group_hint.setObjectName("Muted")
        group_hint.setWordWrap(True)
        grid.addWidget(group_hint, row, 0, 1, 2)
        row += 1

        self.port_spin = WheelSafeSpinBox()
        self.port_spin.setRange(1024, 65535)
        row = self._add_field(grid, row, "事件监听端口", self.port_spin)

        card_layout.addLayout(grid)
        card_layout.addWidget(self._divider())
        card_layout.addWidget(self._section("翻牌设置"))

        grid2 = QGridLayout()
        grid2.setHorizontalSpacing(10)
        grid2.setVerticalSpacing(9)
        grid2.setColumnStretch(1, 1)
        row = 0

        self.slot_spin = WheelSafeSpinBox()
        self.slot_spin.setRange(1, 10)
        row = self._add_field(grid2, row, "每日名额", self.slot_spin)

        self.cooldown_spin = WheelSafeSpinBox()
        self.cooldown_spin.setRange(0, 365)
        self.cooldown_spin.setSuffix(" 天")
        row = self._add_field(grid2, row, "作品冷却", self.cooldown_spin)

        self.max_media_spin = WheelSafeSpinBox()
        self.max_media_spin.setRange(0, 100)
        self.max_media_spin.setSuffix(" 个")
        row = self._add_field(grid2, row, "单个作品最多发送", self.max_media_spin)

        hint = QLabel("非R18与R18两套牌库各自独立，群友每类最多翻 10 张（本项上限 10）；最多发送填 0 表示发送全部文件。")
        hint.setObjectName("Muted")
        hint.setWordWrap(True)
        grid2.addWidget(hint, row, 0, 1, 2)

        self.fav_check = QCheckBox("排除已收藏作品")
        grid2.addWidget(self.fav_check, row + 1, 0, 1, 2)

        self.tags_edit = QLineEdit()
        self.tags_edit.setPlaceholderText("多个标签用逗号分隔，可留空")
        row = self._add_field(grid2, row + 2, "屏蔽标签", self.tags_edit)
        card_layout.addLayout(grid2)
        card_layout.addWidget(self._divider())
        card_layout.addWidget(self._section("启动与托盘"))

        self.auto_start_check = QCheckBox("程序启动后自动运行服务")
        self.autostart_check = QCheckBox("开机时自动启动本程序（最小化到托盘）")
        self.tray_check = QCheckBox("关闭窗口时最小化到托盘，保持机器人运行")
        card_layout.addWidget(self.auto_start_check)
        card_layout.addWidget(self.autostart_check)
        card_layout.addWidget(self.tray_check)

        buttons = QGridLayout()
        buttons.setHorizontalSpacing(8)
        buttons.setVerticalSpacing(8)
        self.save_button = QPushButton("保存设置")
        self.save_button.setObjectName("Primary")
        self.save_button.clicked.connect(self.save_settings)
        self.test_button = QPushButton("测试连接")
        self.test_button.clicked.connect(self.test_connection)
        self.test_dm_button = QPushButton("测试私信")
        self.test_dm_button.clicked.connect(self.test_private)
        self.help_button = QPushButton("部署说明")
        self.help_button.clicked.connect(self.show_deploy_help)
        buttons.addWidget(self.save_button, 0, 0)
        buttons.addWidget(self.test_button, 0, 1)
        buttons.addWidget(self.test_dm_button, 1, 0)
        buttons.addWidget(self.help_button, 1, 1)
        card_layout.addLayout(buttons)

        self.gallery_label = QLabel("图库：正在读取索引…")
        self.gallery_label.setObjectName("Muted")
        self.gallery_label.setWordWrap(True)
        card_layout.addWidget(self.gallery_label)

        left_layout.addWidget(card)
        left_layout.addStretch(1)
        scroll.setWidget(left_host)
        body.addWidget(scroll)

        right = QFrame()
        right.setObjectName("Card")
        right_layout = QVBoxLayout(right)
        right_layout.setContentsMargins(18, 16, 18, 16)
        right_layout.setSpacing(10)

        log_header = QHBoxLayout()
        log_title = QLabel("运行日志")
        log_title.setObjectName("SectionTitle")
        log_header.addWidget(log_title)
        log_header.addStretch(1)
        clear_button = QPushButton("清空日志")
        clear_button.clicked.connect(lambda: self.log_view.clear())
        open_button = QPushButton("打开配置目录")
        open_button.clicked.connect(self.open_config_dir)
        log_header.addWidget(clear_button)
        log_header.addWidget(open_button)
        right_layout.addLayout(log_header)

        self.log_view = QPlainTextEdit()
        self.log_view.setObjectName("Log")
        self.log_view.setReadOnly(True)
        self.log_view.setMaximumBlockCount(4000)
        right_layout.addWidget(self.log_view, 1)

        tip = QLabel(
            "群内 @机器人 后发送「/help」查看全部指令，例如「/flip」「/flip 3」「/R18」「/board」；"
            "支持中文模糊指令；默认群发，末尾加「私信」改为私信发送；已翻过再发会重发作品。"
        )
        tip.setObjectName("Muted")
        tip.setWordWrap(True)
        right_layout.addWidget(tip)

        body.addWidget(right, 1)
        outer.addLayout(body, 1)

    def _section(self, text: str) -> QLabel:
        label = QLabel(text)
        label.setObjectName("SectionTitle")
        return label

    def _divider(self) -> QFrame:
        line = QFrame()
        line.setFrameShape(QFrame.HLine)
        line.setFixedHeight(1)
        line.setStyleSheet("background: #edf0f4; border: none;")
        return line

    @staticmethod
    def _add_field(grid: QGridLayout, row: int, label_text: str, widget) -> int:
        label = QLabel(label_text)
        label.setObjectName("Muted")
        grid.addWidget(label, row, 0)
        grid.addWidget(widget, row, 1)
        return row + 1

    def _build_tray(self) -> None:
        self.tray = QSystemTrayIcon(make_icon(), self)
        self.tray.setToolTip("%s %s" % (APP_NAME, APP_VERSION))
        menu = QMenu()
        self.tray_show_action = menu.addAction("显示主界面")
        self.tray_show_action.triggered.connect(self.show_window)
        menu.addSeparator()
        self.tray_start_action = menu.addAction("启动服务")
        self.tray_start_action.triggered.connect(self.start_service)
        self.tray_stop_action = menu.addAction("停止服务")
        self.tray_stop_action.triggered.connect(self.stop_service)
        menu.addSeparator()
        quit_action = menu.addAction("退出")
        quit_action.triggered.connect(self.quit_app)
        self.tray.setContextMenu(menu)
        self.tray.activated.connect(self._tray_activated)
        if QSystemTrayIcon.isSystemTrayAvailable():
            self.tray.show()

    def _tray_activated(self, reason) -> None:
        if reason in (QSystemTrayIcon.Trigger, QSystemTrayIcon.DoubleClick):
            self.show_window()

    def show_window(self) -> None:
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def hide_to_tray(self) -> None:
        if not self.tray.isVisible():
            return
        self.hide()
        if not self._tray_hint_shown:
            self._tray_hint_shown = True
            self.tray.showMessage(
                APP_NAME,
                "程序已最小化到托盘，机器人会继续运行。",
                QSystemTrayIcon.Information,
                3000,
            )

    # ------------------------------------------------------------ 配置

    def _load_to_widgets(self) -> None:
        cfg = self.config
        self.api_edit.setText(cfg.api_base)
        self.token_edit.setText(cfg.api_token)
        self.group_edit.setText("，".join(str(gid) for gid in cfg.group_ids))
        self.port_spin.setValue(cfg.listen_port)
        self.slot_spin.setValue(cfg.slot_count)
        self.cooldown_spin.setValue(cfg.cooldown_days)
        self.max_media_spin.setValue(cfg.max_media)
        self.fav_check.setChecked(cfg.exclude_favorites)
        self.tags_edit.setText("，".join(cfg.blocked_tags))
        self.auto_start_check.setChecked(cfg.auto_start)
        self.autostart_check.setChecked(cfg.autostart)
        self.tray_check.setChecked(cfg.minimize_to_tray)

    def collect_config(self) -> AppConfig:
        cfg = self.config
        cfg.api_base = self.api_edit.text()
        cfg.api_token = self.token_edit.text()
        cfg.group_ids = parse_group_ids(self.group_edit.text())
        cfg.listen_port = self.port_spin.value()
        cfg.slot_count = self.slot_spin.value()
        cfg.cooldown_days = self.cooldown_spin.value()
        cfg.max_media = self.max_media_spin.value()
        cfg.exclude_favorites = self.fav_check.isChecked()
        cfg.blocked_tags = parse_tags(self.tags_edit.text())
        cfg.auto_start = self.auto_start_check.isChecked()
        cfg.autostart = self.autostart_check.isChecked()
        cfg.minimize_to_tray = self.tray_check.isChecked()
        cfg.normalize()
        return cfg

    def save_settings(self) -> None:
        was_running = bool(self.service and self.service.running)
        cfg = self.collect_config()
        try:
            cfg.save()
            apply_autostart(cfg.autostart)
        except OSError as exc:
            self.append_log_view("保存设置失败：%s" % exc)
            QMessageBox.warning(self, "保存失败", str(exc))
            return
        self.append_log_view("设置已保存到 %s" % CONFIG_FILE)
        if was_running:
            self._stop_service_inner()
            self.append_log_view("正在按新配置重启服务…")
            self.start_service(silent=True)

    # ------------------------------------------------------------ 服务

    def start_service(self, silent: bool = False) -> None:
        if self.service and self.service.running:
            return
        cfg = self.collect_config()
        if not cfg.group_ids:
            message = "请先填写至少一个群号。"
            self.append_log_view(message)
            if not silent:
                QMessageBox.warning(self, "无法启动", message)
            return
        if not GALLERY_INDEX.is_file():
            message = "未找到图库索引：\n%s\n\n请先打开 PixivGallery 完成一次扫描。" % GALLERY_INDEX
            self.append_log_view(message)
            if not silent:
                QMessageBox.warning(self, "无法启动", message)
            return
        try:
            cfg.save()
            apply_autostart(cfg.autostart)
        except OSError as exc:
            self.append_log_view("配置保存或开机自启设置失败：%s" % exc)
        service = DailyBotService(
            cfg,
            store=self.store,
            library=self.library,
            logger=self.log_from_service,
        )
        try:
            service.start()
        except Exception as exc:
            self.append_log_view("启动失败：%s" % exc)
            if not silent:
                QMessageBox.critical(self, "启动失败", str(exc))
            return
        self.service = service
        self._update_status(True)
        self.append_log_view(
            "监听端口 %s，服务群 %s"
            % (cfg.listen_port, "、".join(str(gid) for gid in cfg.group_ids))
        )

    def stop_service(self) -> None:
        if not self.service:
            return
        self._stop_service_inner()
        self.append_log_view("服务已停止。")

    def _stop_service_inner(self) -> None:
        if self.service:
            self.service.stop()
            self.service = None
        self._update_status(False)

    def _maybe_autostart(self) -> None:
        if self.config.auto_start and self.config.group_ids:
            self.start_service(silent=True)

    def _update_status(self, running: bool) -> None:
        self.status_label.setText("运行中" if running else "未运行")
        self.status_label.setProperty("state", "on" if running else "off")
        self.status_label.style().unpolish(self.status_label)
        self.status_label.style().polish(self.status_label)
        self.start_button.setEnabled(not running)
        self.stop_button.setEnabled(running)
        self.tray_start_action.setEnabled(not running)
        self.tray_stop_action.setEnabled(running)
        self.tray.setToolTip(
            "%s｜%s｜%s" % (APP_NAME, "运行中" if running else "未运行", self.today_label.text())
        )

    def _tick(self) -> None:
        try:
            self.store.reload()
        except Exception:
            pass
        n_claimed, n_total = self.store.summary(today_text(), "normal")
        r_claimed, r_total = self.store.summary(today_text(), "r18")
        summary_text = "今日 非R18 %d/%d · R18 %d/%d" % (
            n_claimed,
            n_total,
            r_claimed,
            r_total,
        )
        self.today_label.setText(summary_text)
        if self.service and self.service.running:
            self.tray.setToolTip("%s｜运行中｜%s" % (APP_NAME, summary_text))

    def log_from_service(self, text: str) -> None:
        write_log(text)
        self.bridge.log.emit(text)

    def append_log_view(self, text: str) -> None:
        stamp = time.strftime("%H:%M:%S")
        self.log_view.appendPlainText("[%s] %s" % (stamp, text))
        bar = self.log_view.verticalScrollBar()
        bar.setValue(bar.maximum())

    # ------------------------------------------------------------ 测试

    def _client(self) -> OneBotClient:
        cfg = self.collect_config()
        return OneBotClient(cfg.api_base, cfg.api_token, timeout=10.0)

    def test_connection(self) -> None:
        self.test_button.setEnabled(False)
        self.append_log_view("正在测试 OneBot 连接…")
        client = self._client()
        self._run_async("conn", client.get_login_info)

    def test_private(self) -> None:
        text, ok = QInputDialog.getText(self, "测试私信", "接收测试私信的 QQ 号：")
        if not ok:
            return
        qq_text = text.strip()
        if not qq_text.isdigit() or len(qq_text) < 5:
            QMessageBox.warning(self, "QQ 号不正确", "请输入真实 QQ 号（纯数字，至少 5 位）。")
            return
        client = self._client()
        qq = int(qq_text)
        message = "【PixivQQBot】测试消息：如果你收到这条私信，说明机器人私信通道正常。"
        self.append_log_view("正在向 %s 发送测试私信…" % qq)
        self._run_async("dm", lambda: client.send_private_text(qq, message))

    def _run_async(self, tag: str, func) -> None:
        def runner():
            try:
                result = func()
            except Exception as exc:
                self.bridge.async_error.emit(tag, str(exc))
            else:
                self.bridge.async_done.emit(tag, result)

        threading.Thread(target=runner, daemon=True).start()

    def on_async_done(self, tag: str, result) -> None:
        if tag == "conn":
            self.test_button.setEnabled(True)
            data = result if isinstance(result, dict) else {}
            nickname = str(data.get("nickname") or "机器人")
            user_id = data.get("user_id") or ""
            self.append_log_view("连接成功：%s（%s）" % (nickname, user_id))
            if self.service and self.service.running:
                self.append_log_view(
                    "当前运行中的服务已同步使用新地址/Token；如修改了设置，请点击「保存设置」以便下次启动继续生效。"
                )
            QMessageBox.information(self, "连接成功", "已连接 OneBot：\n%s（%s）" % (nickname, user_id))
        elif tag == "dm":
            self.append_log_view("测试私信已发送。")
            QMessageBox.information(self, "已发送", "测试私信已发送，请到 QQ 查看。")
        elif tag == "lib":
            count, saved_at = result if isinstance(result, tuple) else (0, "")
            if count:
                text = "图库：%s 个作品" % format(count, ",")
                if saved_at:
                    text += "（索引更新于 %s）" % saved_at
            else:
                text = "图库：索引里没有可用作品"
            self.gallery_label.setText(text)
            self.append_log_view(text)
            self.gallery_label.setToolTip(str(GALLERY_INDEX))

    def on_async_error(self, tag: str, message: str) -> None:
        if tag == "conn":
            self.test_button.setEnabled(True)
            self.append_log_view("连接失败：%s" % message)
            QMessageBox.warning(
                self,
                "连接失败",
                "%s\n\n请确认 NapCat 已启动，并在 WebUI 的「网络配置」中开启 HTTP 服务器；"
                "地址、端口和 Token 需要与上方填写的一致。" % message,
            )
        elif tag == "dm":
            self.append_log_view("测试私信失败：%s" % message)
            QMessageBox.warning(
                self,
                "发送失败",
                "%s\n\n请确认 OneBot 已连接，且测试 QQ 已添加机器人为好友。" % message,
            )
        elif tag == "lib":
            self.gallery_label.setText("图库：未找到可用索引")
            self.gallery_label.setToolTip(str(GALLERY_INDEX))
            self.append_log_view("读取图库索引失败：%s" % message)

    def refresh_library_stats(self) -> None:
        self._run_async("lib", lambda: (len(self.library.load()), self.library.saved_at))

    # ------------------------------------------------------------ 其它

    def show_deploy_help(self) -> None:
        box = QMessageBox(self)
        box.setWindowTitle("NapCat 部署说明")
        box.setIcon(QMessageBox.Information)
        box.setText(HELP_DEPLOY)
        box.setStandardButtons(QMessageBox.Ok)
        box.exec()

    def open_config_dir(self) -> None:
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(CONFIG_DIR)))

    def closeEvent(self, event) -> None:  # noqa: N802 - Qt 约定
        if not self._quitting and self.tray_check.isChecked() and self.tray.isVisible():
            event.ignore()
            self.hide_to_tray()
            return
        self._quitting = True
        self._stop_service_inner()
        self.tray.hide()
        event.accept()
        QApplication.quit()

    def quit_app(self) -> None:
        self._quitting = True
        self._stop_service_inner()
        self.tray.hide()
        QApplication.quit()


def make_icon() -> QIcon:
    pixmap = QPixmap(64, 64)
    pixmap.fill(Qt.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.Antialiasing, True)
    painter.setPen(Qt.NoPen)
    painter.setBrush(QColor("#2f6bff"))
    painter.drawRoundedRect(4, 4, 56, 56, 15, 15)
    painter.setBrush(QColor("#ffffff"))
    painter.drawRoundedRect(16, 12, 32, 40, 5, 5)
    painter.setBrush(QColor("#2f6bff"))
    font = QFont(FONT, 15)
    font.setBold(True)
    painter.setFont(font)
    painter.drawText(pixmap.rect(), Qt.AlignCenter, "翻")
    painter.end()
    return QIcon(pixmap)


def install_error_log() -> None:
    try:
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        handle = open(ERROR_FILE, "a", encoding="utf-8", buffering=1)
        faulthandler.enable(handle, all_threads=True)

        def hook(exc_type, exc, tb):
            try:
                handle.write("\n[%s] 未处理异常：\n" % time.strftime("%Y-%m-%d %H:%M:%S"))
                traceback.print_exception(exc_type, exc, tb, file=handle)
                handle.flush()
            except Exception:
                pass
            sys.__excepthook__(exc_type, exc, tb)

        sys.excepthook = hook
        handle.write("\n[%s] %s %s 启动\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), APP_NAME, APP_VERSION))
    except Exception:
        pass


def main() -> int:
    install_error_log()
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setApplicationVersion(APP_VERSION)
    app.setOrganizationName("PixivTools")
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
    app.setWindowIcon(make_icon())
    app.setQuitOnLastWindowClosed(False)

    minimized = "--minimized" in sys.argv
    window = MainWindow(minimized=minimized)
    window.show()
    if minimized and window.tray.isVisible():
        window.hide()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
