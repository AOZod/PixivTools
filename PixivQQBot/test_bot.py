"""PixivQQBot 自动化测试：抽牌、占牌、命令、私信与回退。"""

from __future__ import annotations

import json
import shutil
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

from bot import DailyBotService, extract_text, is_mentioned, parse_command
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
from onebot import OneBotClient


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


class FakeOneBot:
    """记录请求的本地 OneBot 服务，可模拟好友私信失败。"""

    def __init__(self):
        self.calls: list[tuple[str, dict, str | None]] = []
        self.fail_private = False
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
                status, retcode, data = "ok", 0, {"message_id": 1}
                if action == "get_login_info":
                    data = {"user_id": 10000, "nickname": "测试机器人"}
                elif action == "send_private_msg" and outer.fail_private and not payload.get("group_id"):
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

    def test_draw_ten_unique_and_filtered(self):
        day = self.store.ensure_day(
            self.works, "2026-12-19", slot_count=10, cooldown_days=30,
            exclude_favorites=True, blocked_tags=["block"],
        )
        cards = day["cards"]
        self.assertEqual(len(cards), 10)
        self.assertEqual(len({card["key"] for card in cards}), 10)
        favorite_keys = {work.key for work in self.works if work.favorite}
        for card in cards:
            self.assertNotIn(card["key"], favorite_keys)
            self.assertNotIn("BLOCK", card["tags"])
        for card in cards:
            self.assertTrue((Path(card["folder"]) / card["media"][0]["name"]).is_file())

    def test_claim_rules_and_persistence(self):
        self.store.ensure_day(self.works, "2026-12-19", slot_count=10)
        first = self.store.claim("2026-12-19", 1001, "甲", 3)
        self.assertEqual(first.status, STATUS_OK)
        self.assertEqual(first.slot, 3)
        self.assertEqual(first.remaining, 9)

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

        reloaded = DailyStore(self.tmp / "daily.json")
        reloaded.reload()
        self.assertEqual(reloaded.summary("2026-12-19"), (10, 10))
        slot, work = reloaded.claim_of("2026-12-19", 1001)
        self.assertEqual(slot, 3)
        self.assertIsNotNone(work)

    def test_cooldown_avoids_recent_works(self):
        day1 = self.store.ensure_day(self.works, "2026-12-19", slot_count=10, cooldown_days=30)
        day2 = self.store.ensure_day(self.works, "2026-12-20", slot_count=10, cooldown_days=30)
        keys1 = {card["key"] for card in day1["cards"]}
        keys2 = {card["key"] for card in day2["cards"]}
        self.assertEqual(len(keys2), 10)
        self.assertFalse(keys1 & keys2)

    def test_small_library_falls_back(self):
        small = DailyStore(self.tmp / "small.json")
        works = self.works[:18]
        day1 = small.ensure_day(works, "2026-12-19", slot_count=10, cooldown_days=30)
        day2 = small.ensure_day(works, "2026-12-20", slot_count=10, cooldown_days=30)
        self.assertEqual(len(day1["cards"]), 10)
        self.assertEqual(len(day2["cards"]), 10)
        self.assertEqual(len({card["key"] for card in day2["cards"]}), 10)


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
        }
        for text, expected in cases.items():
            self.assertEqual(parse_command(text), expected, text)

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
            client=OneBotClient(self.fake.base_url, "secret-token"),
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

    def test_flip_sends_group_notice_and_private_work(self):
        self.service.handle_event(self.event("/flip 3"))
        group_calls = self.fake.actions("send_group_msg")
        self.assertEqual(len(group_calls), 1)
        notice = message_text(group_calls[0])
        self.assertIn("翻开了 3 号牌", notice)
        self.assertIn("还剩 9 个名额", notice)
        work = self.store.work_at(today_text(), 3)
        self.assertIsNotNone(work)
        self.assertNotIn(work.title, notice)

        private_calls = self.fake.actions("send_private_msg")
        self.assertGreaterEqual(len(private_calls), 4)  # 信息 + 图片（视频作品会更多）
        self.assertIn("每日随机作品", message_text(private_calls[0]))
        image_segments = [
            call
            for call in private_calls[1:]
            if call[1]["message"][0]["type"] == "image"
        ]
        self.assertEqual(len(image_segments), 3)
        self.assertTrue(image_segments[0][1]["message"][0]["data"]["file"].startswith("file://"))
        self.assertEqual(private_calls[0][1]["user_id"], 1001)
        self.assertEqual(private_calls[0][2], "Bearer secret-token")

    def test_duplicate_message_ignored(self):
        event = self.event("翻", message_id=777)
        self.service.handle_event(event)
        self.service.handle_event(event)
        self.assertEqual(len(self.fake.actions("send_group_msg")), 1)
        self.assertGreaterEqual(len(self.fake.actions("send_private_msg")), 4)

    def test_other_group_and_self_ignored(self):
        self.service.handle_event(self.event("翻", group=999999))
        self.service.handle_event(self.event("翻", qq=10000))
        self.assertEqual(self.fake.calls, [])

    def test_ten_people_then_full_and_board(self):
        self.service.handle_event(self.event("翻 1", qq=1001))
        for offset in range(2, 11):
            self.service.handle_event(self.event("翻", qq=1000 + offset))
        self.assertEqual(self.store.summary(), (10, 10))
        self.assertGreaterEqual(
            len([c for c in self.fake.actions("send_private_msg") if "user_id" in c[1]]), 40
        )

        self.service.handle_event(self.event("翻", qq=3001))
        last_group = message_text(self.fake.actions("send_group_msg")[-1])
        self.assertIn("名额已经翻完", last_group)

        self.fake.reset()
        self.service.handle_event(self.event("牌面"))
        board = message_text(self.fake.actions("send_group_msg")[0])
        self.assertIn("已翻 10/10", board)
        self.assertIn("1. 已翻", board)

    def test_resend_rate_limit_and_success(self):
        self.service.handle_event(self.event("翻 2", qq=1001))
        self.fake.reset()
        self.service.handle_event(self.event("重发", qq=1001))
        limited = message_text(self.fake.actions("send_group_msg")[0])
        self.assertIn("刚刚已经发过一次", limited)
        self.assertEqual(self.fake.actions("send_private_msg"), [])

        self.service._resend_at[1001] = 0
        self.service.handle_event(self.event("重发", qq=1001))
        self.assertGreaterEqual(len(self.fake.actions("send_private_msg")), 4)
        self.assertIn("已重新私信 2 号牌", message_text(self.fake.actions("send_group_msg")[-1]))

    def test_private_fallback_to_group_temp_session(self):
        self.fake.fail_private = True
        self.service.handle_event(self.event("翻 4", qq=1001))
        private_calls = self.fake.actions("send_private_msg")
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

        self.fake.reset()
        self.service.handle_event(self.event("今天天气不错"))
        self.assertIn("未识别指令", message_text(self.fake.actions("send_group_msg")[0]))

        self.fake.reset()
        self.service.handle_event(self.event("今天天气不错", mention=False))
        self.assertEqual(self.fake.calls, [])

    def test_requires_at_mention(self):
        self.service.handle_event(self.event("/flip 3", mention=False))
        self.assertEqual(self.fake.calls, [])
        self.assertEqual(self.store.summary(), (0, 0))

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
        self.assertIn("已翻 1/10", board)
        self.assertIn("2. 已翻", board)

        self.fake.reset()
        self.service.handle_event(self.event("/mine", qq=1001))
        self.assertIn("刚刚已经发过一次", message_text(self.fake.actions("send_group_msg")[0]))
        self.assertEqual(self.fake.actions("send_private_msg"), [])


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
                group_ids=["123"],
                slot_count=99,
                cooldown_days=-1,
                blocked_tags=["x", "X"],
            )
            config.save(path)
            loaded = AppConfig.load(path)
            self.assertEqual(loaded.api_base, "http://127.0.0.1:3000")
            self.assertEqual(loaded.group_ids, [123])
            self.assertEqual(loaded.slot_count, 30)
            self.assertEqual(loaded.cooldown_days, 0)
            self.assertEqual(loaded.blocked_tags, ["x"])
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main(verbosity=2)
