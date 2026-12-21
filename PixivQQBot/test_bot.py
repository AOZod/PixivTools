"""PixivQQBot 自动化测试：抽牌、占牌、命令、私信与回退。"""

from __future__ import annotations

import json
import http.client
import shutil
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

from bot import DailyBotService, extract_text, is_mentioned, mask_name, parse_command, split_mode
from config import AppConfig, parse_group_ids, parse_tags
from daily_store import (
    STATUS_ALREADY,
    STATUS_FULL,
    STATUS_OK,
    STATUS_TAKEN,
    DailyStore,
    today_text,
)
from gallery_index import GalleryLibrary, candidates
from onebot import EventServer, OneBotClient, OneBotError


def build_library(root: Path, total: int = 40, favorites: int = 5, blocked: int = 3) -> Path:
    works = []
    favorite_map = {}
    for index in range(total):
        author = "author%02d" % (index % 5)
        author_dir = root / ("%s-%d" % (author, index % 5))
        folder = author_dir / ("2026-12-%02d-work%02d" % (index % 28 + 1, index))
        folder.mkdir(parents=True, exist_ok=True)
        media = []
        for page in range(3):
            name = "P%d.jpg" % page
            (folder / name).write_bytes(b"image")
            media.append({"name": name, "kind": "image"})
        if index == 8:
            (folder / "ugoira.mp4").write_bytes(b"video")
            media.append({"name": "ugoira.mp4", "kind": "video"})
        rel = "%s/%s" % (author_dir.name, folder.name)
        tags = ["测试"]
        if favorites <= index < favorites + blocked:
            tags.append("BLOCK")
        works.append(
            {
                "folder": str(folder),
                "root": str(root),
                "rel": rel,
                "title": "作品%02d" % index,
                "author": author,
                "date": "2026-12-%02d" % (index % 28 + 1),
                "tags": tags,
                "work_id": str(900000 + index),
                "author_id": str(1000 + index % 5),
                "media": media,
            }
        )
        if index < favorites:
            favorite_map[rel] = ["P0.jpg"]
    data = {
        "version": 1,
        "library_roots": [str(root)],
        "favorites_root": str(root / "favorites"),
        "saved_at": "2026-12-19 10:00:00",
        "works": works,
        "favorites": favorite_map,
    }
    path = root / "library_index.json"
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return path


def gm_key(work) -> str:
    return work.work_id or str(work.folder)


class FakeOneBot:
    """记录请求的本地 OneBot 服务，可模拟好友私信失败。"""

    def __init__(self):
        self.calls: list[tuple[str, dict, str | None]] = []
        self.fail_private = False
        self.fail_forward = False
        self.fail_private_plain = False
        self.forbidden = False
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):  # noqa: N802
                try:
                    length = int(self.headers.get("Content-Length") or 0)
                    payload = json.loads(self.rfile.read(length) or b"{}")
                except ValueError:
                    payload = {}
                action = urlparse(self.path).path.lstrip("/")
                auth = self.headers.get("Authorization")
                outer.calls.append((action, payload, auth))
                if outer.forbidden:
                    body = json.dumps({"message": "token verify failed!"}, ensure_ascii=False).encode("utf-8")
                    self.send_response(403)
                    self.send_header("Content-Type", "application/json; charset=utf-8")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                status, retcode, data = "ok", 0, {"message_id": 1}
                if action == "get_login_info":
                    data = {"user_id": 10000, "nickname": "测试机器人"}
                elif (
                    action in ("send_private_forward_msg", "send_group_forward_msg")
                    and outer.fail_forward
                ):
                    status, retcode, data = "failed", 1200, None
                elif (
                    action == "send_private_msg"
                    and outer.fail_private_plain
                    and not payload.get("group_id")
                ):
                    status, retcode, data = "failed", 1200, None
                elif (
                    action in ("send_private_msg", "send_private_forward_msg")
                    and outer.fail_private
                    and not payload.get("group_id")
                ):
                    status, retcode, data = "failed", 1200, None
                body = json.dumps(
                    {"status": status, "retcode": retcode, "data": data}, ensure_ascii=False
                ).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, format, *args):  # noqa: A002
                return

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    @property
    def base_url(self) -> str:
        return "http://127.0.0.1:%d" % self.port

    def reset(self) -> None:
        self.calls.clear()
        self.fail_private = False
        self.fail_forward = False
        self.fail_private_plain = False
        self.forbidden = False

    def actions(self, action: str) -> list[tuple[str, dict, str | None]]:
        return [call for call in self.calls if call[0] == action]

    def close(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()


def message_text(call) -> str:
    message = call[1].get("message") or []
    if isinstance(message, str):
        return message
    return "".join(
        str((segment.get("data") or {}).get("text") or "")
        for segment in message
        if isinstance(segment, dict) and segment.get("type") == "text"
    )


def forward_nodes(call) -> list[dict]:
    return call[1].get("messages") or []


def forward_text(nodes: list[dict]) -> str:
    parts = []
    for node in nodes:
        for segment in (node.get("data") or {}).get("content") or []:
            if segment.get("type") == "text":
                parts.append(str((segment.get("data") or {}).get("text") or ""))
    return "".join(parts)


def forward_segments(nodes: list[dict], kind: str) -> list[dict]:
    result = []
    for node in nodes:
        for segment in (node.get("data") or {}).get("content") or []:
            if segment.get("type") == kind:
                result.append(segment)
    return result


class GalleryStoreTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="pixivqqbot_"))
        self.index = build_library(self.tmp / "gallery")
        self.library = GalleryLibrary(self.index)
        self.works = self.library.load()
        self.store = DailyStore(self.tmp / "daily.json")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_index_and_favorites(self):
        self.assertEqual(len(self.works), 40)
        self.assertTrue(any(work.favorite for work in self.works))
        self.assertEqual(len(candidates(self.works, ["block"], True)), 32)
        video = next(work for work in self.works if work.work_id == "900008")
        self.assertTrue(video.has_video)
        self.assertEqual(len(video.existing_media()), 4)

    def test_draw_fifteen_unique_and_filtered(self):
        day = self.store.ensure_day(
            self.works, "2026-12-19", slot_count=10, cooldown_days=30,
            exclude_favorites=True, blocked_tags=["block"],
        )
        cards = day["cards"]
        self.assertEqual(len(cards), 15)
        self.assertEqual(len(set(cards)), 15)
        self.assertEqual(day["group_limit"], 10)
        favorite_keys = {gm_key(work) for work in self.works if work.favorite}
        for key in cards:
            self.assertNotIn(key, favorite_keys)
        for slot in range(1, 16):
            work = self.store.work_at("2026-12-19", slot)
            self.assertIsNotNone(work)
            self.assertNotIn("BLOCK", work.tags)
            self.assertTrue(work.existing_media())

    def test_claim_rules_and_persistence(self):
        self.store.ensure_day(self.works, "2026-12-19", slot_count=10)
        first = self.store.claim("2026-12-19", 1001, "甲", 3)
        self.assertEqual(first.status, STATUS_OK)
        self.assertEqual(first.slot, 3)
        self.assertEqual(first.remaining, 9)
        self.assertEqual(first.mode, "group")
        self.assertEqual(first.card_count, 15)

        again = self.store.claim("2026-12-19", 1001, "甲", None)
        self.assertEqual(again.status, STATUS_ALREADY)
        self.assertEqual(again.slot, 3)

        taken = self.store.claim("2026-12-19", 1002, "乙", 3)
        self.assertEqual(taken.status, STATUS_TAKEN)

        for index in range(2, 11):
            result = self.store.claim("2026-12-19", 1000 + index, "群友%d" % index, None)
            self.assertEqual(result.status, STATUS_OK)
        full = self.store.claim("2026-12-19", 2001, "第十一人", None)
        self.assertEqual(full.status, STATUS_FULL)
        self.assertEqual(full.total, 10)

        reloaded = DailyStore(self.tmp / "daily.json")
        reloaded.reload()
        self.assertEqual(reloaded.summary("2026-12-19"), (10, 10))
        slot, work = reloaded.claim_of("2026-12-19", 1001)
        self.assertEqual(slot, 3)
        self.assertIsNotNone(work)

    def test_claim_mode_persisted(self):
        self.store.ensure_day(self.works, "2026-12-19", slot_count=10)
        result = self.store.claim("2026-12-19", 1001, "甲", 3)
        self.assertEqual(result.mode, "group")
        reloaded = DailyStore(self.tmp / "daily.json")
        reloaded.reload()
        self.assertEqual(reloaded.claim_mode("2026-12-19", 1001), "group")
        result2 = self.store.claim("2026-12-19", 1002, "乙", 4, mode="private")
        self.assertEqual(result2.mode, "private")
        self.assertEqual(reloaded.claim_mode("2026-12-19", 1002), "private")

    def test_shared_state_sync_local_flips_and_claims(self):
        path = self.tmp / "shared_daily.json"
        cards = ["900000", "900001", "900002", "900003", "900004",
                 "900005", "900006", "900007", "900008", "900009",
                 "900010", "900011", "900012", "900013", "900014"]
        state = {
            "version": 1,
            "opened": {"900000": "2026-12-19", "900001": "2026-12-19"},
            "days": {
                "2026-12-19": {
                    "cards": cards,
                    "flipped": ["900000", "900001"],
                    "local_flipped": ["900000", "900001"],
                    "claims": {},
                }
            },
            "last_auto_open": "2026-12-19",
        }
        path.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
        store = DailyStore(path)
        day = store.ensure_day(self.works, "2026-12-19", slot_count=10, exclude_favorites=False)
        self.assertEqual(day["cards"], cards)
        self.assertEqual(day["local_flipped"], ["900000", "900001"])
        # 本地已翻过的牌，群友不能再翻
        taken = store.claim("2026-12-19", 1001, "甲", 1)
        self.assertEqual(taken.status, STATUS_TAKEN)
        # 群友翻牌记录翻牌人，并同步写回共享文件
        claimed = store.claim("2026-12-19", 1001, "甲", 3)
        self.assertEqual(claimed.status, STATUS_OK)
        data = json.loads(path.read_text(encoding="utf-8"))
        shared_day = data["days"]["2026-12-19"]
        self.assertIn("900002", shared_day["flipped"])
        self.assertEqual(shared_day["local_flipped"], ["900000", "900001"])
        claim = shared_day["claims"]["900002"]
        self.assertEqual(claim["qq"], 1001)
        self.assertEqual(claim["name"], "甲")
        self.assertEqual(claim["slot"], 3)
        self.assertEqual(claim["mode"], "group")
        self.assertEqual(claim["work"], "900002")
        self.assertIn("900002", data["opened"])
        # 另一位群友能翻剩余未翻牌，本地已翻的不占群友 10 个名额
        second = store.claim("2026-12-19", 1002, "乙", None)
        self.assertEqual(second.status, STATUS_OK)
        self.assertEqual(store.summary("2026-12-19"), (2, 10))
        self.assertNotIn(second.slot, (1, 2))

    def test_legacy_bot_state_migrates_to_shared_file(self):
        shared = self.tmp / "shared_migrate.json"
        legacy = self.tmp / "legacy_daily.json"
        work = self.works[0]
        old_card = {
            "key": "id:%s" % work.work_id,
            "folder": str(work.folder),
            "root": str(work.root),
            "rel": work.rel,
            "title": work.title,
            "author": work.author,
            "author_id": work.author_id,
            "date": work.date,
            "tags": list(work.tags),
            "work_id": work.work_id,
            "media": [{"name": "P0.jpg", "kind": "image"}],
        }
        legacy.write_text(
            json.dumps(
                {
                    "version": 1,
                    "days": {
                        "2026-12-18": {
                            "cards": [old_card],
                            "claims": {"1": {"qq": 1001, "name": "甲", "time": "10:00:00", "mode": "private"}},
                            "users": {"1001": 1},
                        }
                    },
                    "history": {"id:%s" % work.work_id: "2026-12-18"},
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        store = DailyStore(shared, legacy_path=legacy)
        day = store.day("2026-12-18")
        self.assertEqual(len(day["cards"]), 1)
        self.assertEqual(len(day["local_flipped"]), 0)
        claim = day["claims"][work.work_id]
        self.assertEqual(claim["qq"], 1001)
        self.assertEqual(claim["mode"], "private")
        slot, migrated = store.claim_of("2026-12-18", 1001)
        self.assertEqual(slot, 1)
        self.assertIsNotNone(migrated)
        self.assertEqual(migrated.title, work.title)

    def test_small_library_falls_back(self):
        small = DailyStore(self.tmp / "small.json")
        works = self.works[:18]
        day1 = small.ensure_day(works, "2026-12-19", slot_count=10, cooldown_days=30, exclude_favorites=False)
        day2 = small.ensure_day(works, "2026-12-20", slot_count=10, cooldown_days=30, exclude_favorites=False)
        self.assertEqual(len(day1["cards"]), 15)
        self.assertEqual(len({key for key in day1["cards"]}), 15)
        self.assertEqual(len(day2["cards"]), 15)
        self.assertEqual(len({key for key in day2["cards"]}), 15)


class CommandTest(unittest.TestCase):
    def test_parse_commands(self):
        cases = {
            "翻": ("flip", None),
            "翻牌": ("flip", None),
            "翻 3": ("flip", 3),
            "翻牌3": ("flip", 3),
            "翻第 5 张": ("flip", 5),
            "抽一张": ("flip", None),
            "牌面": ("board", None),
            "剩余": ("board", None),
            "我的牌": ("resend", None),
            "重发": ("resend", None),
            "帮助": ("help", None),
            "/help": ("help", None),
            "/flip": ("flip", None),
            "/flip 3": ("flip", 3),
            "/flip3": ("flip", 3),
            "/board": ("board", None),
            "/mine": ("resend", None),
            "/resend": ("resend", None),
            "／帮助": ("help", None),
            "翻牌记录": ("", None),
            "今天天气不错": ("", None),
            "帮我翻第3号牌": ("flip", 3),
            "翻第三张": ("flip", 3),
            "抽3号": ("flip", 3),
            "抽第十二张": ("flip", 12),
            "翻一张牌": ("flip", None),
            "来张牌": ("flip", None),
            "来3号牌": ("flip", 3),
            "帮我看看牌面": ("board", None),
            "还剩几张": ("board", None),
            "还剩多少名额": ("board", None),
            "怎么看": ("help", None),
            "使用说明": ("help", None),
            "看看我的牌": ("resend", None),
            "我的作品": ("resend", None),
            "我翻的牌": ("resend", None),
        }
        for text, expected in cases.items():
            self.assertEqual(parse_command(text), expected, text)

    def test_split_mode(self):
        self.assertEqual(split_mode("/flip 3 群发"), ("/flip 3", "group"))
        self.assertEqual(split_mode("/flip 3 私信"), ("/flip 3", "private"))
        self.assertEqual(split_mode("/flip 3，群发"), ("/flip 3", "group"))
        self.assertEqual(split_mode("/flip 3"), ("/flip 3", None))

    def test_extract_text_from_segments_and_cq(self):
        payload = {
            "message": [
                {"type": "at", "data": {"qq": "10000"}},
                {"type": "text", "data": {"text": " 翻 3"}},
            ]
        }
        self.assertEqual(extract_text(payload), "翻 3")
        self.assertEqual(extract_text({"message": "[CQ:at,qq=10000] 牌面"}), "牌面")
        self.assertEqual(extract_text({"message": "翻牌 2"}), "翻牌 2")

    def test_is_mentioned(self):
        array_payload = {
            "message": [
                {"type": "at", "data": {"qq": "10000"}},
                {"type": "text", "data": {"text": "/help"}},
            ]
        }
        self.assertTrue(is_mentioned(array_payload, 10000))
        self.assertFalse(is_mentioned(array_payload, 99999))
        self.assertFalse(
            is_mentioned({"message": [{"type": "at", "data": {"qq": "all"}}]}, 10000)
        )
        self.assertTrue(is_mentioned({"message": "[CQ:at,qq=10000] /help"}, 10000))
        self.assertFalse(is_mentioned({"message": "/help"}, 10000))


class BotFlowTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="pixivqqbot_flow_"))
        index = build_library(self.tmp / "gallery", total=40)
        self.library = GalleryLibrary(index)
        self.store = DailyStore(self.tmp / "daily.json")
        self.fake = FakeOneBot()
        self.logs: list[str] = []
        self.config = AppConfig(
            api_base=self.fake.base_url,
            api_token="secret-token",
            group_ids=[123456],
            listen_port=5701,
            slot_count=10,
            cooldown_days=30,
            auto_start=False,
        )
        self.service = DailyBotService(
            self.config,
            store=self.store,
            library=self.library,
            logger=self.logs.append,
        )
        self.service.media_delay = 0
        self.counter = 0

    def tearDown(self):
        self.fake.close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def event(
        self,
        text: str,
        qq: int = 1001,
        group: int = 123456,
        message_id: int | None = None,
        mention: bool = True,
        mention_qq: str = "10000",
    ):
        if message_id is None:
            self.counter += 1
            message_id = self.counter
        message = []
        if mention:
            message.append({"type": "at", "data": {"qq": mention_qq}})
        message.append({"type": "text", "data": {"text": text}})
        return {
            "post_type": "message",
            "message_type": "group",
            "group_id": group,
            "user_id": qq,
            "self_id": 10000,
            "message_id": message_id,
            "sender": {"user_id": qq, "card": "群友%d" % qq, "nickname": "昵称%d" % qq},
            "message": message,
        }

    def test_flip_defaults_to_group_delivery(self):
        self.service.handle_event(self.event("/flip 3"))
        group_calls = self.fake.actions("send_group_msg")
        self.assertEqual(len(group_calls), 1)
        notice = message_text(group_calls[0])
        self.assertIn("翻开了 3 号牌", notice)
        self.assertIn("还剩 9 个名额", notice)
        self.assertIn("群友****", notice)
        self.assertNotIn("群友1001", notice)
        work = self.store.work_at(today_text(), 3)
        self.assertIsNotNone(work)
        self.assertNotIn(work.title, notice)

        self.assertEqual(self.fake.actions("send_private_forward_msg"), [])
        forwards = self.fake.actions("send_group_forward_msg")
        self.assertEqual(len(forwards), 1)
        self.assertEqual(forwards[0][1]["group_id"], 123456)
        nodes = forward_nodes(forwards[0])
        self.assertTrue(nodes)
        self.assertTrue(all(node["type"] == "node" for node in nodes))
        self.assertEqual(nodes[0]["data"]["uin"], "10000")
        self.assertIn("每日随机作品", forward_text(nodes))
        self.assertIn(work.title, forward_text(nodes))
        images = forward_segments(nodes, "image")
        self.assertEqual(len(images), 3)
        self.assertTrue(images[0]["data"]["file"].startswith("file://"))
        self.assertEqual(forwards[0][2], "Bearer secret-token")

    def test_flip_again_resends_existing_work(self):
        self.service.handle_event(self.event("/flip 2", qq=1001))
        self.assertEqual(self.store.summary(), (1, 10))
        self.fake.reset()
        self.service.handle_event(self.event("/flip", qq=1001))
        notice = message_text(self.fake.actions("send_group_msg")[0])
        self.assertIn("已经翻过 2 号牌", notice)
        self.assertIn("重新发到群里", notice)
        forwards = self.fake.actions("send_group_forward_msg")
        self.assertEqual(len(forwards), 1)
        self.assertEqual(forwards[0][1]["group_id"], 123456)
        self.assertEqual(self.store.summary(), (1, 10))
        # 也可以指定私信重新发送
        self.fake.reset()
        self.service.handle_event(self.event("/flip 2 私信", qq=1001))
        self.assertIn("重新发到私信", message_text(self.fake.actions("send_group_msg")[0]))
        self.assertEqual(len(self.fake.actions("send_private_forward_msg")), 1)
        self.assertEqual(self.store.summary(), (1, 10))

    def test_duplicate_message_ignored(self):
        event = self.event("翻", message_id=777)
        self.service.handle_event(event)
        self.service.handle_event(event)
        self.assertEqual(len(self.fake.actions("send_group_msg")), 1)
        self.assertEqual(len(self.fake.actions("send_group_forward_msg")), 1)
        self.assertEqual(self.fake.actions("send_private_forward_msg"), [])

    def test_other_group_and_self_ignored(self):
        self.service.handle_event(self.event("翻", group=999999))
        self.service.handle_event(self.event("翻", qq=10000))
        self.assertEqual(self.fake.calls, [])

    def test_ten_people_then_full_and_board(self):
        self.service.handle_event(self.event("翻 1", qq=1001))
        for offset in range(2, 11):
            self.service.handle_event(self.event("翻", qq=1000 + offset))
        self.assertEqual(self.store.summary(), (10, 10))
        self.assertEqual(len(self.fake.actions("send_group_forward_msg")), 10)
        self.assertEqual(self.fake.actions("send_private_forward_msg"), [])

        self.service.handle_event(self.event("翻", qq=3001))
        last_group = message_text(self.fake.actions("send_group_msg")[-1])
        self.assertIn("名额已经翻完", last_group)

        self.fake.reset()
        self.service.handle_event(self.event("牌面"))
        board = message_text(self.fake.actions("send_group_msg")[0])
        self.assertIn("群友已翻 10/10", board)
        self.assertIn("剩余 0 个名额", board)
        self.assertNotIn("本地已翻", board)
        self.assertIn("1. 已翻（群友", board)

    def test_resend_rate_limit_and_success(self):
        self.service.handle_event(self.event("翻 2", qq=1001))
        self.fake.reset()
        self.service.handle_event(self.event("重发", qq=1001))
        limited = message_text(self.fake.actions("send_group_msg")[0])
        self.assertIn("刚刚已经发过一次", limited)
        self.assertEqual(self.fake.actions("send_group_forward_msg"), [])

        self.service._resend_at[1001] = 0
        self.service.handle_event(self.event("重发", qq=1001))
        self.assertEqual(len(self.fake.actions("send_group_forward_msg")), 1)
        self.assertIn("已重新发到群里 2 号牌", message_text(self.fake.actions("send_group_msg")[-1]))

    def test_private_fallback_to_group_temp_session(self):
        self.fake.fail_private = True
        self.service.handle_event(self.event("翻 4 私信", qq=1001))
        private_calls = self.fake.actions("send_private_forward_msg")
        self.assertTrue(private_calls)
        self.assertTrue(any(call[1].get("group_id") == 123456 for call in private_calls))
        self.assertEqual(private_calls[-1][1].get("group_id"), 123456)
        self.assertTrue(any("临时会话" in line for line in self.logs))

    def test_help_and_unknown(self):
        self.service.handle_event(self.event("/help"))
        help_text = message_text(self.fake.actions("send_group_msg")[0])
        self.assertIn("Pixiv 群每日翻牌", help_text)
        self.assertIn("/flip 3", help_text)
        self.assertIn("/board", help_text)
        self.assertNotIn("使用方式", help_text)
        self.assertNotIn("/mine", help_text)
        self.assertNotIn("中文模糊", help_text)
        self.assertNotIn("共享每天", help_text)

        self.fake.reset()
        self.service.handle_event(self.event("今天天气不错"))
        self.assertIn("未识别指令", message_text(self.fake.actions("send_group_msg")[0]))

        self.fake.reset()
        self.service.handle_event(self.event("今天天气不错", mention=False))
        self.assertEqual(self.fake.calls, [])

    def test_requires_at_mention(self):
        self.service.handle_event(self.event("/flip 3", mention=False))
        self.assertEqual(self.fake.calls, [])
        self.assertEqual(self.store.summary(), (0, 10))

        self.service.handle_event(self.event("/flip 3", mention_qq="all"))
        self.service.handle_event(self.event("/flip 3", mention_qq="99999"))
        self.assertEqual(self.fake.calls, [])

        self.service.handle_event(self.event("/flip 3"))
        self.assertEqual(self.store.summary(), (1, 10))
        self.assertIn("翻开了 3 号牌", message_text(self.fake.actions("send_group_msg")[0]))

    def test_slash_board_and_mine(self):
        self.service.handle_event(self.event("/flip 2", qq=1001))
        self.fake.reset()
        self.service.handle_event(self.event("/board", qq=1002))
        board = message_text(self.fake.actions("send_group_msg")[0])
        self.assertIn("群友已翻 1/10", board)
        self.assertIn("2. 已翻（群友****）", board)

        self.fake.reset()
        self.service.handle_event(self.event("/mine", qq=1001))
        self.assertIn("刚刚已经发过一次", message_text(self.fake.actions("send_group_msg")[0]))
        self.assertEqual(self.fake.actions("send_group_forward_msg"), [])

    def test_group_delivery_mode_and_mine(self):
        self.service.handle_event(self.event("/flip 2 群发", qq=1001))
        self.assertEqual(self.store.claim_mode(today_text(), 1001), "group")
        self.assertEqual(self.fake.actions("send_private_forward_msg"), [])
        forwards = self.fake.actions("send_group_forward_msg")
        self.assertEqual(len(forwards), 1)
        self.assertEqual(forwards[0][1]["group_id"], 123456)
        self.assertIn("每日随机作品", forward_text(forward_nodes(forwards[0])))
        self.assertIn("发到群里", message_text(self.fake.actions("send_group_msg")[0]))

        self.fake.reset()
        self.service._resend_at[1001] = 0
        self.service.handle_event(self.event("/mine", qq=1001))
        self.assertEqual(len(self.fake.actions("send_group_forward_msg")), 1)
        self.assertEqual(self.fake.actions("send_private_forward_msg"), [])
        self.assertIn("已重新发到群里", message_text(self.fake.actions("send_group_msg")[0]))

    def test_explicit_private_suffix(self):
        self.service.handle_event(self.event("/flip 2 私信", qq=1001))
        self.assertEqual(self.store.claim_mode(today_text(), 1001), "private")
        self.assertEqual(len(self.fake.actions("send_private_forward_msg")), 1)
        self.assertEqual(self.fake.actions("send_group_forward_msg"), [])

    def private_event(self, text: str, qq: int = 1001, message_id: int | None = None):
        if message_id is None:
            self.counter += 1
            message_id = self.counter
        return {
            "post_type": "message",
            "message_type": "private",
            "user_id": qq,
            "self_id": 10000,
            "message_id": message_id,
            "sender": {"user_id": qq, "nickname": "昵称%d" % qq},
            "message": [{"type": "text", "data": {"text": text}}],
        }

    def test_private_help(self):
        self.service.handle_event(self.private_event("/help", qq=1001))
        calls = self.fake.actions("send_private_msg")
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][1]["user_id"], 1001)
        text = message_text(calls[0])
        self.assertIn("Pixiv 群每日翻牌", text)
        self.assertIn("/flip 3", text)
        self.assertIn("/board", text)
        self.assertEqual(self.fake.actions("send_group_msg"), [])
        self.assertEqual(self.store.summary(), (0, 10))

        # 重复的私信消息事件只回复一次
        self.fake.reset()
        event = self.private_event("帮助", qq=1002, message_id=5555)
        self.service.handle_event(event)
        self.service.handle_event(event)
        self.assertEqual(len(self.fake.actions("send_private_msg")), 1)

        # 私信发送翻牌命令不占牌，只提示到群内使用
        self.fake.reset()
        self.service.handle_event(self.private_event("/flip 3", qq=1003))
        calls = self.fake.actions("send_private_msg")
        self.assertEqual(len(calls), 1)
        self.assertIn("请在服务群内", message_text(calls[0]))
        self.assertEqual(self.store.summary(), (0, 10))

        # 私信普通聊天不响应
        self.fake.reset()
        self.service.handle_event(self.private_event("你好", qq=1004))
        self.assertEqual(self.fake.calls, [])

    def test_service_uses_updated_token_without_restart(self):
        self.service.handle_event(self.event("/help"))
        self.assertEqual(self.fake.actions("send_group_msg")[0][2], "Bearer secret-token")

        self.fake.reset()
        self.service.config.api_token = "new-token"
        self.service.handle_event(self.event("/help"))
        self.assertEqual(self.fake.actions("send_group_msg")[0][2], "Bearer new-token")

    def test_forward_failure_falls_back_to_plain_private(self):
        self.fake.reset()
        self.fake.fail_forward = True
        self.service.handle_event(self.event("/flip 3 私信", qq=1001, group=123456))

        forward_calls = self.fake.actions("send_private_forward_msg")
        self.assertEqual(len(forward_calls), 2)
        plain_calls = self.fake.actions("send_private_msg")
        self.assertGreaterEqual(len(plain_calls), 2)
        self.assertTrue(
            all(c[1].get("user_id") == 1001 and not c[1].get("group_id") for c in plain_calls)
        )
        self.assertIn("每日随机作品", message_text(plain_calls[0]))
        self.assertIn("后续消息", message_text(plain_calls[0]))
        images = [
            seg for call in plain_calls[1:]
            for seg in (call[1].get("message") or [])
            if isinstance(seg, dict) and seg.get("type") == "image"
        ]
        self.assertEqual(len(images), 3)
        self.assertTrue(any("好友直发" in line for line in self.logs))

    def test_forward_failure_falls_back_to_plain_temp_session(self):
        self.fake.reset()
        self.fake.fail_forward = True
        self.fake.fail_private_plain = True
        self.service.handle_event(self.event("/flip 4 私信", qq=1002, group=123456))

        plain_calls = self.fake.actions("send_private_msg")
        temp_calls = [call for call in plain_calls if call[1].get("group_id") == 123456]
        self.assertGreaterEqual(len(temp_calls), 2)
        self.assertIn("每日随机作品", message_text(temp_calls[0]))
        images = [
            seg for call in temp_calls[1:]
            for seg in (call[1].get("message") or [])
            if isinstance(seg, dict) and seg.get("type") == "image"
        ]
        self.assertEqual(len(images), 3)
        self.assertTrue(any("临时会话直发" in line for line in self.logs))

    def test_group_forward_failure_falls_back_to_plain_group(self):
        self.fake.reset()
        self.fake.fail_forward = True
        self.service.handle_event(self.event("/flip 2 群发", qq=1001, group=123456))

        self.assertEqual(len(self.fake.actions("send_group_forward_msg")), 1)
        group_calls = self.fake.actions("send_group_msg")
        self.assertTrue(all(call[1].get("group_id") == 123456 for call in group_calls))
        self.assertTrue(any("每日随机作品" in message_text(call) for call in group_calls))
        image_calls = [
            call for call in group_calls
            if any(
                isinstance(seg, dict) and seg.get("type") == "image"
                for seg in (call[1].get("message") or [])
            )
        ]
        self.assertTrue(image_calls)
        self.assertTrue(any("群聊直发" in line for line in self.logs))

    def test_board_syncs_local_gallery_flips(self):
        self.service.handle_event(self.event("翻 2", qq=1001))
        # 模拟本地图库翻开了 3 号牌（不记录是谁）
        path = self.store.path
        data = json.loads(path.read_text(encoding="utf-8"))
        day = data["days"][today_text()]
        local_key = day["cards"][2]
        day["local_flipped"].append(local_key)
        day["flipped"].append(local_key)
        data["opened"][local_key] = today_text()
        path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")

        self.fake.reset()
        self.service.handle_event(self.event("牌面", qq=1002))
        board = message_text(self.fake.actions("send_group_msg")[0])
        self.assertIn("群友已翻 1/10", board)
        self.assertNotIn("本地已翻 1 张", board)
        self.assertIn("3. 已翻（本地）", board)

        # 本地翻过的牌群友不能再翻
        self.fake.reset()
        self.service.handle_event(self.event("翻 3", qq=1003))
        taken = message_text(self.fake.actions("send_group_msg")[0])
        self.assertIn("已经被翻走了", taken)
        self.assertEqual(self.store.summary(), (1, 10))

    def test_multi_group_shared_deck(self):
        self.service.config.group_ids = [123456, 654321]

        # 在群 A 翻牌后，同一 QQ 在群 B 再发翻牌指令应重新发送作品到群 B
        self.service.handle_event(self.event("翻 2", qq=1001, group=123456))
        self.fake.reset()
        self.service.handle_event(self.event("翻", qq=1001, group=654321))
        group_calls = self.fake.actions("send_group_msg")
        self.assertEqual(len(group_calls), 1)
        self.assertEqual(group_calls[0][1]["group_id"], 654321)
        self.assertIn("已经翻过 2 号牌", message_text(group_calls[0]))
        self.assertIn("重新发到群里", message_text(group_calls[0]))
        forwards = self.fake.actions("send_group_forward_msg")
        self.assertEqual(len(forwards), 1)
        self.assertEqual(forwards[0][1]["group_id"], 654321)
        self.assertEqual(self.store.summary(), (1, 10))
        self.assertEqual(self.fake.actions("send_private_forward_msg"), [])

        # 群 B 的其他群友可以继续翻共享牌库中的牌，占牌与提示都计入共享进度
        self.fake.reset()
        self.service.handle_event(self.event("翻 3 群发", qq=1002, group=654321))
        notice = self.fake.actions("send_group_msg")
        self.assertEqual(notice[0][1]["group_id"], 654321)
        self.assertIn("还剩 8 个名额", message_text(notice[0]))
        forwards = self.fake.actions("send_group_forward_msg")
        self.assertEqual(len(forwards), 1)
        self.assertEqual(forwards[0][1]["group_id"], 654321)
        self.assertEqual(self.store.summary(), (2, 10))

        # 群 B 的 /board 看到的是多群共用牌面
        self.fake.reset()
        self.service.handle_event(self.event("牌面", qq=1003, group=654321))
        board = message_text(self.fake.actions("send_group_msg")[0])
        self.assertEqual(self.fake.actions("send_group_msg")[0][1]["group_id"], 654321)
        self.assertIn("群友已翻 2/10", board)
        self.assertIn("2. 已翻（群友****）", board)
        self.assertIn("3. 已翻（群友****）", board)

        # 未配置的群继续忽略
        self.fake.reset()
        self.service.handle_event(self.event("翻", qq=1004, group=777777))
        self.assertEqual(self.fake.calls, [])

        # 群 B 触发私信失败时，群临时会话回退应使用群 B 的群号
        self.fake.reset()
        self.fake.fail_private = True
        self.service.handle_event(self.event("翻 4 私信", qq=1005, group=654321))
        private_calls = self.fake.actions("send_private_forward_msg")
        self.assertTrue(private_calls)
        self.assertEqual(private_calls[-1][1].get("group_id"), 654321)

        # 在群 B 使用「我的牌 群发」应发到群 B
        self.fake.fail_private = False
        self.fake.reset()
        self.service._resend_at[1005] = 0
        self.service.handle_event(self.event("我的牌 群发", qq=1005, group=654321))
        forwards = self.fake.actions("send_group_forward_msg")
        self.assertEqual(len(forwards), 1)
        self.assertEqual(forwards[0][1]["group_id"], 654321)
        self.assertEqual(self.fake.actions("send_private_forward_msg"), [])

        # 不同群里相同 message_id 不应被误判为重复消息
        self.fake.reset()
        self.service.handle_event(self.event("帮助", qq=1006, group=123456, message_id=8888))
        self.service.handle_event(self.event("帮助", qq=1007, group=654321, message_id=8888))
        replies = self.fake.actions("send_group_msg")
        self.assertEqual(len(replies), 2)
        self.assertEqual({call[1]["group_id"] for call in replies}, {123456, 654321})


class ClientTest(unittest.TestCase):
    def setUp(self):
        self.fake = FakeOneBot()
        self.client = OneBotClient(self.fake.base_url, "token")

    def tearDown(self):
        self.fake.close()

    def test_login_and_group_message(self):
        info = self.client.get_login_info()
        self.assertEqual(info["user_id"], 10000)
        self.client.send_group_text(123, "你好")
        call = self.fake.actions("send_group_msg")[0]
        self.assertEqual(call[1]["group_id"], 123)
        self.assertEqual(message_text(call), "你好")
        self.assertEqual(call[2], "Bearer token")

    def test_forward_actions(self):
        nodes = [
            {
                "type": "node",
                "data": {
                    "name": "测试机器人",
                    "uin": "10000",
                    "content": [{"type": "text", "data": {"text": "转发内容"}}],
                },
            }
        ]
        self.client.send_private_forward(123, nodes, summary="测试")
        private_call = self.fake.actions("send_private_forward_msg")[0]
        self.assertEqual(private_call[1]["user_id"], 123)
        self.assertEqual(private_call[1]["messages"], nodes)
        self.assertEqual(private_call[1]["summary"], "测试")

        self.client.send_group_forward(456, nodes, summary="测试")
        group_call = self.fake.actions("send_group_forward_msg")[0]
        self.assertEqual(group_call[1]["group_id"], 456)
        self.assertEqual(group_call[1]["messages"], nodes)


    def test_http_403_includes_server_message(self):
        self.fake.forbidden = True
        with self.assertRaises(OneBotError) as ctx:
            self.client.get_login_info()
        text = str(ctx.exception)
        self.assertIn("OneBot 返回 HTTP 403", text)
        self.assertIn("token verify failed", text)


class NameMaskTest(unittest.TestCase):
    def test_mask_name(self):
        self.assertEqual(mask_name("李"), "李")
        self.assertEqual(mask_name("张三"), "张*")
        self.assertEqual(mask_name("张三丰"), "张三*")
        self.assertEqual(mask_name("四个字"), "四个*")
        self.assertEqual(mask_name("欧阳娜娜"), "欧阳**")
        self.assertEqual(mask_name("Alice"), "Al***")
        self.assertEqual(mask_name("  张三  "), "张*")


class EventServerTest(unittest.TestCase):
    def setUp(self):
        self.received: list[dict] = []
        self.server = EventServer(
            "127.0.0.1",
            0,
            self.received.append,
            logger=lambda _text: None,
        )
        self.server.start()

    def tearDown(self):
        self.server.stop()

    def _post(self, body: bytes, chunked: bool) -> int:
        connection = http.client.HTTPConnection(
            "127.0.0.1", self.server.bound_port, timeout=5
        )
        connection.putrequest("POST", "/event")
        connection.putheader("Content-Type", "application/json")
        if chunked:
            connection.putheader("Transfer-Encoding", "chunked")
        else:
            connection.putheader("Content-Length", str(len(body)))
        connection.endheaders()
        if chunked:
            for part in (body[:20], body[20:]):
                connection.send(b"%x\r\n" % len(part) + part + b"\r\n")
            connection.send(b"0\r\n\r\n")
        else:
            connection.send(body)
        response = connection.getresponse()
        status = response.status
        response.read()
        connection.close()
        return status

    def _wait_received(self):
        for _ in range(100):
            if self.received:
                return
            time.sleep(0.02)

    def test_chunked_event_is_accepted(self):
        payload = {"post_type": "message", "message": "/help", "group_id": 123456}
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.assertEqual(self._post(body, chunked=True), 204)
        self._wait_received()
        self.assertEqual(self.received, [payload])

    def test_content_length_event_is_accepted(self):
        payload = {"post_type": "message", "message": "/board"}
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.assertEqual(self._post(body, chunked=False), 204)
        self._wait_received()
        self.assertEqual(self.received, [payload])


class ConfigTest(unittest.TestCase):
    def test_parse_groups_and_tags(self):
        self.assertEqual(parse_group_ids("123, 456，789 123"), [123, 456, 789])
        self.assertEqual(parse_group_ids([123, "456", "abc"]), [123, 456])
        self.assertEqual(parse_tags("A, a，B、C"), ["A", "B", "C"])

    def test_save_and_load(self):
        tmp = Path(tempfile.mkdtemp(prefix="pixivqqbot_cfg_"))
        try:
            path = tmp / "config.json"
            config = AppConfig(
                api_base="127.0.0.1:3000/",
                api_token="t",
                group_ids=["123", "456"],
                slot_count=99,
                cooldown_days=-1,
                blocked_tags=["x", "X"],
            )
            config.save(path)
            loaded = AppConfig.load(path)
            self.assertEqual(loaded.api_base, "http://127.0.0.1:3000")
            self.assertEqual(loaded.group_ids, [123, 456])
            self.assertEqual(loaded.slot_count, 10)
            self.assertEqual(loaded.cooldown_days, 0)
            self.assertEqual(loaded.blocked_tags, ["x"])
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main(verbosity=2)
