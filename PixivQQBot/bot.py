"""群每日翻牌：命令解析、占牌、群内公告与私信发牌。"""

from __future__ import annotations

import re
import threading
import time

from config import AppConfig
from daily_store import (
    CATEGORY_LABELS,
    STATUS_ALREADY,
    STATUS_BAD_SLOT,
    STATUS_EMPTY,
    STATUS_FULL,
    STATUS_OK,
    STATUS_TAKEN,
    DailyStore,
    normalize_category,
    today_text,
)
from gallery_index import GalleryLibrary, Work
from onebot import EventServer, OneBotClient, OneBotError, media_segment

FLIP_RE = re.compile(r"^(翻|抽)(?:牌|卡|一张)?\s*(?:第)?\s*(\d{1,2})?\s*(?:号|张)?$")
SLASH_FLIP_RE = re.compile(r"^(?:flip|draw|f)\s*(\d{1,2})?$")
MODE_RE = re.compile(r"(群发|私信)\s*$")
CQ_RE = re.compile(r"\[CQ:[^\]]+\]")
AT_RE = re.compile(r"\[CQ:at,qq=([^,\]]+)(?:,[^\]]*)?\]")
HELP_WORDS = ("帮助", "菜单", "指令", "命令", "说明", "教程", "怎么用", "怎么玩", "怎么看", "用法", "玩法", "功能")
BOARD_WORDS = ("牌面", "牌池", "牌库", "剩余", "名额", "还剩", "剩几", "剩多少", "有什么牌", "看看牌", "今日牌", "今天牌", "列表", "状况")
RESEND_WORDS = ("我的牌", "我的作品", "我翻的", "我抽的", "重发", "补发", "重新发", "再发一次", "再发我", "发我", "mine", "resend")
CN_DIGITS = {"零": 0, "〇": 0, "一": 1, "二": 2, "两": 2, "兩": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}

HELP_TEXT = (
    "【Pixiv 群每日翻牌】\n"
    "/help            显示全部指令\n"
    "/flip            从非R18牌库随机翻一张，默认群发；已翻过则重新发送作品\n"
    "/flip 3          指定翻非R18牌库的 3 号牌（1~10）\n"
    "/R18             从 R18 牌库随机翻一张，默认群发；已翻过则重新发送作品\n"
    "/board           查看非R18今日牌面与剩余名额"
)


def clean_name(name: str) -> str:
    return " ".join(str(name or "").split())[:32] or "群友"


def mask_name(name: str) -> str:
    """群友昵称脱敏：三字及以上保留前两字，其余替换为星号；两字保留首字加星号。"""
    text = clean_name(name)
    chars = list(text)
    if len(chars) <= 1:
        return text
    if len(chars) == 2:
        return chars[0] + "*"
    return chars[0] + chars[1] + "*" * (len(chars) - 2)


def extract_text(payload: dict) -> str:
    message = payload.get("message")
    if isinstance(message, str):
        text = message
    elif isinstance(message, list):
        parts: list[str] = []
        for segment in message:
            if not isinstance(segment, dict) or segment.get("type") != "text":
                continue
            data = segment.get("data") or {}
            parts.append(str(data.get("text") or ""))
        text = "".join(parts)
    else:
        text = str(payload.get("raw_message") or "")
    text = CQ_RE.sub("", text)
    return " ".join(text.split()).strip("。.!！?？ ")


def is_mentioned(payload: dict, self_id: int) -> bool:
    """判断群消息是否直接 @ 了机器人；@全体成员不算。"""
    target = str(self_id or payload.get("self_id") or "").strip()
    if not target:
        return False
    message = payload.get("message")
    if isinstance(message, list):
        for segment in message:
            if not isinstance(segment, dict) or segment.get("type") != "at":
                continue
            data = segment.get("data") or {}
            if str(data.get("qq") or "").strip() == target:
                return True
        return False
    if isinstance(message, str):
        return any(qq.strip().strip('"') == target for qq in AT_RE.findall(message))
    raw = payload.get("raw_message")
    if isinstance(raw, str):
        return any(qq.strip().strip('"') == target for qq in AT_RE.findall(raw))
    return False


def split_mode(text: str) -> tuple[str, str | None]:
    """取出指令末尾的「群发/私信」，未指定时返回 None。"""
    plain = " ".join(str(text or "").split())
    matched = MODE_RE.search(plain)
    if not matched:
        return plain, None
    mode = "group" if matched.group(1) == "群发" else "private"
    plain = plain[: matched.start()].rstrip(" ，,;；")
    return plain, mode


def _cn_number(token: str) -> int | None:
    token = str(token or "").strip()
    if not token:
        return None
    if token.isdigit():
        value = int(token)
        return value if 1 <= value <= 30 else None
    if token == "十":
        return 10
    if "十" in token:
        left, _, right = token.partition("十")
        tens = CN_DIGITS.get(left, 1) if left else 1
        ones = CN_DIGITS.get(right, 0) if right else 0
        value = tens * 10 + ones
        return value if 1 <= value <= 30 else None
    if len(token) == 1 and token in CN_DIGITS:
        value = CN_DIGITS[token]
        return value if 1 <= value <= 30 else None
    return None


def _extract_slot(text: str) -> int | None:
    for matched in re.finditer(
        r"(第\s*)?(\d{1,2}|[一二两兩三四五六七八九十]{1,3})\s*(号牌|号|张|卡|牌|个|次|下)?",
        text,
    ):
        has_di = bool(matched.group(1))
        token = matched.group(2)
        suffix = matched.group(3) or ""
        value = _cn_number(token)
        if value is None:
            continue
        if not has_di and token in ("一", "1") and suffix in ("张", "卡", "牌", "个", "次", "下"):
            return None
        return value
    return None


def parse_command(text: str) -> tuple[str, int | None]:
    plain = " ".join(str(text or "").split()).strip("。.!！?？ ")
    if not plain:
        return "", None
    if plain[:1] in ("/", "／"):
        plain = plain[1:].strip()
        if not plain:
            return "", None
    lowered = plain.casefold()
    if lowered in ("帮助", "菜单", "指令", "help", "h", "?"):
        return "help", None
    if lowered in ("牌面", "剩余", "名额", "牌池", "查看牌面", "今日牌面", "board", "status"):
        return "board", None
    if lowered in ("我的牌", "重发", "我的作品", "补发", "mine", "my", "resend", "redeliver"):
        return "resend", None
    r18_matched = re.search(r"(?<![a-z0-9])r-?18(?![a-z0-9])", lowered)
    if r18_matched:
        rest = (lowered[: r18_matched.start()] + " " + lowered[r18_matched.end():]).strip()
        if any(word in rest for word in ("牌面", "牌库", "剩余", "名额", "看看", "列表")) or rest in ("board", "status"):
            return "r18_board", None
        return "r18", _extract_slot(rest)
    matched = SLASH_FLIP_RE.match(lowered)
    if matched:
        slot = int(matched.group(1)) if matched.group(1) else None
        return "flip", slot
    matched = FLIP_RE.match(plain)
    if matched:
        slot = int(matched.group(2)) if matched.group(2) else None
        return "flip", slot
    if lowered in ("我的牌", "我的作品", "重发", "补发"):
        return "resend", None
    if any(word in plain for word in HELP_WORDS) or plain in ("?", "？", "求助"):
        return "help", None
    if any(word in plain for word in BOARD_WORDS) or re.search(r"剩.{0,4}(几|多少)", plain):
        return "board", None
    if any(word in lowered for word in RESEND_WORDS):
        return "resend", None
    is_record = "记录" in plain or "历史" in plain
    looks_flip = (
        "翻" in plain
        or "抽" in plain
        or bool(re.search(r"来\s*(?:一?[张个次]|张牌|个牌|一发|一张牌|张卡|个卡)", plain))
        or bool(re.match(r"^来\s*(?:第)?\s*(?:\d{1,2}|[一二两兩三四五六七八九十]+)\s*(?:号|张|号牌)?", plain))
    )
    if looks_flip and not is_record:
        return "flip", _extract_slot(plain)
    return "", None


class DailyBotService:
    """把 OneBot 事件接到每日牌库；GUI 只负责启动、停止与展示日志。"""

    def __init__(
        self,
        config: AppConfig,
        store: DailyStore | None = None,
        library: GalleryLibrary | None = None,
        client: OneBotClient | None = None,
        logger=None,
    ):
        self.config = config
        self.store = store or DailyStore()
        self.library = library or GalleryLibrary()
        self.logger = logger or (lambda _text: None)
        self._injected_client = client
        self.client = client or OneBotClient(config.api_base, config.api_token)
        self.server: EventServer | None = None
        self.bot_qq = 0
        self.bot_name = "PixivGallery"
        self.media_delay = 0.3
        self.resend_interval = 30.0
        self._seen: dict[str, float] = {}
        self._seen_lock = threading.Lock()
        self._resend_at: dict[int, float] = {}

    # ------------------------------------------------------------ 生命周期

    @property
    def running(self) -> bool:
        return bool(self.server and self.server.running)

    def start(self) -> None:
        if self.running:
            return
        self.config.normalize()
        if not self.config.group_ids:
            raise ValueError("请先填写至少一个群号")
        client = self._client()
        self.client = client
        server = EventServer(
            self.config.listen_host,
            self.config.listen_port,
            self.handle_event,
            self.log,
        )
        try:
            server.start()
        except OSError as exc:
            raise OSError(
                "监听 %s:%s 失败：%s" % (self.config.listen_host, self.config.listen_port, exc)
            ) from exc
        self.server = server
        try:
            info = client.get_login_info()
            self.bot_qq = int(info.get("user_id") or self.bot_qq)
            self.bot_name = str(info.get("nickname") or self.bot_name)
        except (OneBotError, TypeError, ValueError) as exc:
            self.log("获取机器人登录信息失败：%s" % self._short_error(exc))
        self.log(
            "服务已启动：监听 http://%s:%s/event，服务群 %s"
            % (
                self.config.listen_host,
                self.config.listen_port,
                "、".join(str(gid) for gid in self.config.group_ids),
            )
        )
        today = today_text()
        if not (self._ensure_cards(today, "normal") and self._ensure_cards(today, "r18")):
            self.log("今日牌面尚未生成，请检查图库索引是否存在")
        else:
            n_claimed, n_total = self.store.summary(today, "normal")
            r_claimed, r_total = self.store.summary(today, "r18")
            self.log(
                "今日牌面已就绪：非R18 %d/%d，R18 %d/%d"
                % (n_claimed, n_total, r_claimed, r_total)
            )

    def stop(self) -> None:
        if self.server is not None:
            self.server.stop()
            self.server = None
            self.log("服务已停止")

    def log(self, text: str) -> None:
        try:
            self.logger(str(text))
        except Exception:
            pass

    def _client(self) -> OneBotClient:
        """客户端随配置同步：界面修改地址或 Token 后无需重启服务即可生效。"""
        if self._injected_client is not None:
            return self._injected_client
        base = str(self.config.api_base or "").strip().rstrip("/")
        token = str(self.config.api_token or "").strip()
        if self.client is None or self.client.base_url != base or self.client.token != token:
            self.client = OneBotClient(base, token)
        return self.client

    # ------------------------------------------------------------ 事件

    def handle_event(self, payload: dict) -> None:
        try:
            self._handle_event(payload)
        except Exception as exc:  # 单条消息异常不能终止服务
            self.log("处理消息异常：%s" % exc)

    def _handle_event(self, payload: dict) -> None:
        if not isinstance(payload, dict) or payload.get("post_type") != "message":
            return
        message_type = payload.get("message_type")
        if message_type == "private":
            self._handle_private(payload)
            return
        if message_type != "group":
            return
        try:
            group_id = int(payload.get("group_id") or 0)
            sender = payload.get("sender") or {}
            qq = int(payload.get("user_id") or sender.get("user_id") or 0)
            self_id = int(payload.get("self_id") or 0)
        except (TypeError, ValueError):
            return
        if not group_id or not qq:
            return
        if self_id and qq == self_id:
            return
        if self_id and not self.bot_qq:
            self.bot_qq = self_id
        if group_id not in set(self.config.group_ids):
            return
        if not is_mentioned(payload, self_id):
            return
        message_id = payload.get("message_id")
        if message_id is not None and not self._first_time("%s:%s" % (group_id, message_id)):
            return

        text, mode = split_mode(extract_text(payload))
        command, slot = parse_command(text)
        if not command:
            if text:
                self._reply(group_id, "未识别指令。发送「@机器人 /help」查看全部可用指令。")
            else:
                self._reply(group_id, HELP_TEXT)
            return
        name = clean_name(sender.get("card") or sender.get("nickname") or str(qq))
        if command == "flip":
            self._handle_flip(group_id, qq, name, slot, mode or "group", category="normal")
        elif command == "r18":
            self._handle_flip(group_id, qq, name, slot, mode or "group", category="r18")
        elif command == "board":
            self._handle_board(group_id, category="normal")
        elif command == "r18_board":
            self._handle_board(group_id, category="r18")
        elif command == "resend":
            self._handle_resend(group_id, qq, name, mode)
        elif command == "help":
            self._reply(group_id, HELP_TEXT)

    def _handle_private(self, payload: dict) -> None:
        try:
            sender = payload.get("sender") or {}
            qq = int(payload.get("user_id") or sender.get("user_id") or 0)
            self_id = int(payload.get("self_id") or 0)
        except (TypeError, ValueError):
            return
        if not qq:
            return
        if self_id and qq == self_id:
            return
        if self_id and not self.bot_qq:
            self.bot_qq = self_id
        message_id = payload.get("message_id")
        if message_id is not None and not self._first_time("private:%s:%s" % (qq, message_id)):
            return
        text, mode = split_mode(extract_text(payload))
        command, slot = parse_command(text)
        if command == "help":
            self._reply_private(qq, HELP_TEXT)
            return
        if not self.config.debug_qq or qq != int(self.config.debug_qq):
            if command in ("flip", "r18", "board", "r18_board", "resend"):
                self._reply_private(
                    qq,
                    "翻牌、查看牌面和补发作品请在服务群内 @机器人 使用；发送 /help 查看全部说明。",
                )
            return
        # 指定调试 QQ 可以直接私信使用指令（方便调试 /r18 与合并转发）
        name = clean_name(sender.get("card") or sender.get("nickname") or str(qq))
        if command == "flip":
            self._handle_flip(
                0, qq, name, slot, mode or "private", category="normal", reply_private=True
            )
        elif command == "r18":
            self._handle_flip(
                0, qq, name, slot, mode or "private", category="r18", reply_private=True
            )
        elif command == "board":
            self._handle_board(0, category="normal", reply_private=True, qq=qq)
        elif command == "r18_board":
            self._handle_board(0, category="r18", reply_private=True, qq=qq)
        elif command == "resend":
            self._handle_resend(0, qq, name, mode, reply_private=True)
        elif text:
            self._reply_private(qq, "未识别指令。发送 /help 查看全部可用指令。")
        else:
            self._reply_private(qq, HELP_TEXT)

    def _first_time(self, message_id) -> bool:
        key = str(message_id)
        now = time.monotonic()
        with self._seen_lock:
            for old_key, stamp in list(self._seen.items()):
                if now - stamp > 300:
                    self._seen.pop(old_key, None)
            if key in self._seen:
                return False
            self._seen[key] = now
        return True

    # ------------------------------------------------------------ 命令

    def _ensure_cards(self, today: str, category: str = "normal") -> bool:
        category = normalize_category(category)
        try:
            works = self.library.load()
        except (FileNotFoundError, ValueError) as exc:
            self.log(str(exc))
            return False
        try:
            self.store.ensure_day(
                works,
                today,
                slot_count=self.config.slot_count,
                cooldown_days=self.config.cooldown_days,
                exclude_favorites=self.config.exclude_favorites,
                blocked_tags=self.config.blocked_tags,
                category=category,
            )
        except Exception as exc:
            self.log("抽取今日牌面失败：%s" % exc)
            return False
        return True

    def _handle_flip(
        self,
        group_id: int,
        qq: int,
        name: str,
        slot: int | None,
        mode: str = "group",
        category: str = "normal",
        reply_private: bool = False,
    ) -> None:
        def reply(text: str) -> None:
            if reply_private:
                self._reply_private(qq, text)
            else:
                self._reply(group_id, text)

        shown = mask_name(name)
        category = normalize_category(category)
        cat_label = CATEGORY_LABELS.get(category, category)
        deck_prefix = "R18 " if category == "r18" else ""
        command = "/R18" if category == "r18" else "/flip"
        board_hint = "/R18 牌面" if category == "r18" else "/board"
        today = today_text()
        if not self._ensure_cards(today, category):
            reply("今天的牌库还没准备好，请稍后再试或联系管理员。")
            return
        result = self.store.claim(today, qq, name, slot, mode=mode, category=category)
        if result.status == STATUS_ALREADY:
            if result.work is None:
                reply(
                    "%s，你今天已经翻过 %s%d 号牌了，但作品数据缺失。"
                    % (shown, deck_prefix, result.slot),
                )
                return
            delivery = mode
            where = "群里" if delivery == "group" else "私信"
            reply(
                "%s，你今天已经翻过 %s%d 号牌了，作品正在重新发到%s。"
                % (shown, deck_prefix, result.slot, where),
            )
            self.log(
                "%s(%s) 在群 %s 重发已翻过的 %s%d 号牌（%s）"
                % (
                    shown,
                    qq,
                    group_id,
                    deck_prefix,
                    result.slot,
                    "群发" if delivery == "group" else "私信",
                )
            )
            ok, detail = self._send_work(qq, group_id, result.slot, result.work, delivery)
            if ok:
                self.log("已向 %s 重发 %s%d 号牌（%s）" % (qq, deck_prefix, result.slot, detail))
            else:
                self.log("向 %s 重发 %s%d 号牌失败：%s" % (qq, deck_prefix, result.slot, detail))
                if delivery == "group":
                    message = "%s，作品重发到群里失败（%s）。" % (shown, detail)
                else:
                    message = (
                        "%s，作品私信重发失败（%s）。请先添加机器人为好友，"
                        "或发送「@机器人 %s 群发」改为群发。" % (shown, detail, command)
                    )
                reply(message)
            return
        if result.status == STATUS_FULL:
            reply(
                "今天的 %d 个%s名额已经翻完啦，明天再来吧。" % (result.total, cat_label),
            )
            return
        if result.status == STATUS_TAKEN:
            reply(
                "%s%d 号牌已经被翻走了，当前还剩 %d 个名额。发送「@机器人 %s」查看牌面。"
                % (deck_prefix, result.slot, result.remaining, board_hint),
            )
            return
        if result.status == STATUS_BAD_SLOT:
            reply(
                "牌面只有 1~%d 号，发送「@机器人 %s」可以查看。"
                % (result.card_count or result.total, board_hint),
            )
            return
        if result.status == STATUS_EMPTY:
            reply("今天的牌库还没准备好，请稍后再试或联系管理员。")
            return

        if result.mode == "group":
            notice = "%s 翻开了 %s%d 号牌，还剩 %d 个名额。作品聊天记录正在发到群里。"
        else:
            notice = "%s 翻开了 %s%d 号牌，还剩 %d 个名额。作品正在通过私信发送。"
        reply(notice % (shown, deck_prefix, result.slot, result.remaining))
        self._resend_at[qq] = time.monotonic()
        self.log(
            "%s(%s) 在群 %s 翻开 %s%d 号牌（%s）"
            % (
                shown,
                qq,
                group_id,
                deck_prefix,
                result.slot,
                "群发" if result.mode == "group" else "私信",
            )
        )
        ok, detail = self._send_work(qq, group_id, result.slot, result.work, result.mode)
        if ok:
            self.log("已向 %s 发送 %s%d 号牌（%s）" % (qq, deck_prefix, result.slot, detail))
        else:
            self.log("向 %s 发送 %s%d 号牌失败：%s" % (qq, deck_prefix, result.slot, detail))
            if result.mode == "group":
                message = "%s，作品发到群里失败（%s）。发送「@机器人 %s」可重试。" % (
                    shown,
                    detail,
                    command,
                )
            else:
                message = (
                    "%s，作品私信发送失败（%s）。请先添加机器人为好友，"
                    "或发送「@机器人 %s 群发」改为群发。" % (shown, detail, command)
                )
            reply(message)

    def _handle_board(
        self,
        group_id: int,
        category: str = "normal",
        reply_private: bool = False,
        qq: int = 0,
    ) -> None:
        def reply(text: str) -> None:
            if reply_private:
                self._reply_private(qq, text)
            else:
                self._reply(group_id, text)

        category = normalize_category(category)
        cat_label = CATEGORY_LABELS.get(category, category)
        today = today_text()
        if not self._ensure_cards(today, category):
            reply("今天的牌库还没准备好，请稍后再试或联系管理员。")
            return
        day = self.store.day(today, category)
        cards = day["cards"]
        claims = day["claims"]
        group_limit = int(day.get("group_limit") or 10)
        if not cards:
            reply("今天的牌库还没准备好，请稍后再试或联系管理员。")
            return
        lines = [
            "【今日牌面 · %s】%s" % (cat_label, today[5:]),
            "群友已翻 %d/%d，剩余 %d 个名额"
            % (
                len(claims),
                group_limit,
                max(0, group_limit - len(claims)),
            ),
        ]
        for index, key in enumerate(cards, 1):
            claim = claims.get(key)
            if isinstance(claim, dict):
                lines.append("%d. 已翻（%s）" % (index, mask_name(claim.get("name"))))
            else:
                lines.append("%d. 待翻" % index)
        command = "/R18" if category == "r18" else "/flip"
        lines.append(
            "发送「@机器人 %s」随机占一张（默认群发，已翻过会重发作品）；"
            "「@机器人 %s 3」指定牌号。" % (command, command)
        )
        reply("\n".join(lines))

    def _handle_resend(
        self,
        group_id: int,
        qq: int,
        name: str,
        mode: str | None = None,
        reply_private: bool = False,
    ) -> None:
        def reply(text: str) -> None:
            if reply_private:
                self._reply_private(qq, text)
            else:
                self._reply(group_id, text)

        shown = mask_name(name)
        today = today_text()
        found_category = ""
        slot = 0
        work = None
        for category in ("normal", "r18"):
            slot, work = self.store.claim_of(today, qq, category)
            if slot and work is not None:
                found_category = category
                break
        if not found_category:
            reply(
                "%s，你今天还没有翻牌，发送「@机器人 /flip」即可占一张。" % shown,
            )
            return
        delivery = mode or self.store.claim_mode(today, qq, found_category)
        now = time.monotonic()
        last = self._resend_at.get(qq, 0.0)
        if now - last < self.resend_interval:
            reply("%s，刚刚已经发过一次了，请稍后再试。" % shown)
            return
        self._resend_at[qq] = now
        ok, detail = self._send_work(qq, group_id, slot, work, delivery)
        deck_prefix = "R18 " if found_category == "r18" else ""
        if ok:
            where = "发到群里" if delivery == "group" else "私信"
            reply(
                "%s，已重新%s %s%d 号牌，请查看。" % (shown, where, deck_prefix, slot),
            )
            self.log("重发 %s 的 %s%d 号牌（%s）" % (qq, deck_prefix, slot, detail))
        else:
            reply("%s，发送失败（%s），请稍后再试。" % (shown, detail))

    # ------------------------------------------------------------ 发送

    def _reply(self, group_id: int, text: str) -> None:
        try:
            self._client().send_group_text(group_id, text)
        except OneBotError as exc:
            self.log("群消息发送失败：%s" % exc)

    def _reply_private(self, qq: int, text: str) -> None:
        try:
            self._client().send_private_text(qq, text)
        except OneBotError as exc:
            self.log("私信消息发送失败：%s" % exc)

    def _work_info(self, work: Work, slot: int, plain: bool = False) -> str:
        lines = ["【每日随机作品】第 %d 号牌" % slot, ""]
        if work.title:
            lines.append("标题：%s" % work.title)
        if work.author:
            author = work.author
            if work.author_id:
                author += "（%s）" % work.author_link
            lines.append("作者：%s" % author)
        if work.date:
            lines.append("日期：%s" % work.date)
        if work.tags:
            lines.append("标签：%s" % " / ".join(work.tags))
        if work.link:
            lines.append("作品：%s" % work.link)
        files = work.existing_media()
        if files:
            images = sum(1 for _path, kind in files if kind == "image")
            parts = ["图片 %d 张" % images] if images else []
            if any(kind == "video" for _path, kind in files):
                parts.append("动图视频 1 个")
            lines.append("文件：%s" % "，".join(parts))
        limit = self.config.max_media
        if limit and len(files) > limit:
            lines.append("说明：共 %d 个文件，本次发送前 %d 个。" % (len(files), limit))
        if plain:
            lines.extend(["", "作品文件将在后续消息中发送，请查看。"])
        else:
            lines.extend(["", "作品文件在后续聊天记录中，请查看。"])
        return "\n".join(lines)

    def _forward_node(self, content: list[dict]) -> dict:
        return {
            "type": "node",
            "data": {
                "name": self.bot_name or "PixivGallery",
                "uin": str(self.bot_qq or ""),
                "time": int(time.time()),
                "content": content,
            },
        }

    def _forward_nodes(self, work: Work, slot: int, files: list[tuple]) -> list[dict]:
        nodes = [self._forward_node([{"type": "text", "data": {"text": self._work_info(work, slot)}}])]
        for path, kind in files:
            nodes.append(self._forward_node([media_segment(path, kind)]))
        return nodes

    PLAIN_MEDIA_BATCH = 4

    def _plain_batches(self, targets: list[tuple]) -> list[list[dict]]:
        segments = [media_segment(path, kind) for path, kind in targets]
        return [
            segments[index:index + self.PLAIN_MEDIA_BATCH]
            for index in range(0, len(segments), self.PLAIN_MEDIA_BATCH)
        ]

    def _send_plain_group(
        self,
        group_id: int,
        targets: list[tuple],
    ) -> tuple[bool, str]:
        """合并转发失败时只直发原图/视频，不再发送作品信息文字消息。"""
        client = self._client()
        try:
            for batch in self._plain_batches(targets):
                client.send_group(group_id, batch)
        except OneBotError as exc:
            return False, self._short_error(exc)
        return True, "群聊直发"

    def _send_plain_private(
        self,
        qq: int,
        group_id: int,
        targets: list[tuple],
    ) -> tuple[bool, str]:
        """合并转发失败时只直发原图/视频，不再发送作品信息文字消息。"""
        client = self._client()
        try:
            for batch in self._plain_batches(targets):
                client.send_private(qq, batch)
            return True, "好友直发"
        except OneBotError as friend_exc:
            friend_error = friend_exc
        if group_id:
            try:
                for batch in self._plain_batches(targets):
                    client.send_private(qq, batch, group_id=group_id)
                return True, "临时会话直发"
            except OneBotError as exc:
                return False, self._short_error(exc)
        return False, self._short_error(friend_error)

    def _send_work(
        self,
        qq: int,
        group_id: int,
        slot: int,
        work: Work | None,
        mode: str = "private",
    ) -> tuple[bool, str]:
        if work is None:
            return False, "作品数据缺失"
        files = work.existing_media()
        if not files:
            return False, "作品文件不存在，图库盘可能未连接"
        limit = self.config.max_media
        targets = files[:limit] if limit else files
        nodes = self._forward_nodes(work, slot, targets)
        summary = "Pixiv 每日随机作品 · 第 %d 号牌" % slot

        if mode == "group":
            if not group_id:
                return False, "缺少群号"
            try:
                self._client().send_group_forward(group_id, nodes, summary=summary)
                return True, "群聊聊天记录"
            except OneBotError as forward_exc:
                # 合并转发被 QQ/NapCat 拒绝时，回退为文字与原图分条直发
                ok, detail = self._send_plain_group(group_id, targets)
                if ok:
                    return True, detail
                return False, "%s；直发失败：%s" % (self._short_error(forward_exc), detail)

        friend_error: OneBotError | None = None
        temp_error: OneBotError | None = None
        try:
            self._client().send_private_forward(qq, nodes, summary=summary)
            return True, "私信聊天记录"
        except OneBotError as exc:
            friend_error = exc
        if group_id:
            try:
                self._client().send_private_forward(qq, nodes, group_id=group_id, summary=summary)
                return True, "临时会话聊天记录"
            except OneBotError as exc:
                temp_error = exc
        ok, detail = self._send_plain_private(qq, group_id, targets)
        if ok:
            return True, detail
        primary = temp_error or friend_error or OneBotError("发送失败")
        return False, "%s；直发失败：%s" % (self._short_error(primary), detail)

    @staticmethod
    def _short_error(exc: Exception) -> str:
        text = " ".join(str(exc).split())
        return text[:120] or "未知错误"
