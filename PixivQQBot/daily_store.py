"""QQ 群每日牌库与占牌记录：非 R18 / R18 两套独立 10 张牌。

与本地图库每日随机互不互通；默认翻牌只翻非 R18，/R18 指令翻 R18 牌库。
"""

from __future__ import annotations

import json
import os
import random
import threading
import time
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path

from config import DAILY_FILE
from gallery_index import Work, candidates
from r18_rules import is_r18_work_tags

STATE_VERSION = 2
CARD_COUNT = 10
GROUP_CLAIM_LIMIT = 10
CATEGORIES = ("normal", "r18")
CATEGORY_LABELS = {"normal": "非R18", "r18": "R18"}

STATUS_OK = "ok"
STATUS_ALREADY = "already"
STATUS_FULL = "full"
STATUS_TAKEN = "taken"
STATUS_BAD_SLOT = "bad_slot"
STATUS_EMPTY = "empty"


@dataclass
class ClaimResult:
    status: str
    slot: int = 0
    work: Work | None = None
    total: int = 0
    claimed: int = 0
    remaining: int = 0
    mode: str = "group"
    card_count: int = 0
    category: str = "normal"


def normalize_mode(mode: str) -> str:
    value = str(mode or "").strip().casefold()
    if value in ("private", "私信"):
        return "private"
    return "group"


def normalize_category(category: str | None) -> str:
    value = str(category or "").strip().casefold()
    if value in ("r18", "r-18", "r18牌库"):
        return "r18"
    return "normal"


def today_text() -> str:
    return datetime.now().strftime("%Y-%m-%d")


def _clean_name(name: str) -> str:
    text = " ".join(str(name or "").split())[:32]
    return text or "群友"


def _work_category(work: Work) -> str:
    return "r18" if is_r18_work_tags(work.tags) else "normal"


def _clamp_group_limit(value, default: int = GROUP_CLAIM_LIMIT) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        return default
    return max(1, min(GROUP_CLAIM_LIMIT, number))


def _normalize_category_data(cat) -> dict:
    if not isinstance(cat, dict):
        cat = {}
    cards_raw = cat.get("cards")
    cards: list[str] = []
    for key in (cards_raw if isinstance(cards_raw, list) else []):
        if isinstance(key, str) and key and key not in cards:
            cards.append(key)
    claims_raw = cat.get("claims")
    claims: dict[str, dict] = {}
    if isinstance(claims_raw, dict):
        for key, claim in claims_raw.items():
            if isinstance(key, str) and key and isinstance(claim, dict):
                claims[key] = dict(claim)
    work_data_raw = cat.get("work_data")
    work_data = {
        str(key): dict(value)
        for key, value in (work_data_raw.items() if isinstance(work_data_raw, dict) else [])
        if isinstance(key, str) and isinstance(value, dict)
    }
    return {
        "cards": cards,
        "claims": claims,
        "work_data": work_data,
        "group_limit": _clamp_group_limit(cat.get("group_limit")),
    }


class DailyStore:
    def __init__(self, path: Path | None = None):
        self.path = Path(path) if path is not None else Path(DAILY_FILE)
        self._lock = threading.RLock()
        self._works_by_key: dict[str, Work] = {}
        self._needs_save = False
        self.state = self._load()
        if self._needs_save:
            self._save()

    # ------------------------------------------------------------ 读写

    def _empty_state(self) -> dict:
        return {"version": STATE_VERSION, "days": {}, "history": {}}

    def _load(self) -> dict:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = {}
        if not isinstance(data, dict):
            data = {}
        version = int(data.get("version") or 0)
        if version == STATE_VERSION:
            return self._normalize_state(data)
        if isinstance(data.get("days"), dict):
            migrated = self._migrate_v1(data)
            if migrated is not None:
                self._needs_save = True
                return migrated
        return self._empty_state()

    def _normalize_state(self, data: dict) -> dict:
        state = {
            "version": STATE_VERSION,
            "days": {},
            "history": {},
        }
        history_raw = data.get("history")
        if isinstance(history_raw, dict):
            state["history"] = {
                str(key): str(stamp)
                for key, stamp in history_raw.items()
                if isinstance(key, str) and key and isinstance(stamp, str) and stamp
            }
        days_raw = data.get("days")
        if isinstance(days_raw, dict):
            for stamp, day in days_raw.items():
                if not isinstance(stamp, str) or not isinstance(day, dict):
                    continue
                cats_raw = day.get("categories")
                if not isinstance(cats_raw, dict):
                    continue
                state["days"][stamp] = {
                    "categories": {
                        category: _normalize_category_data(cats_raw.get(category))
                        for category in CATEGORIES
                    }
                }
        return state

    def _migrate_v1(self, data: dict) -> dict | None:
        """把旧版单牌库 daily.json 拆分为非 R18 / R18 两套独立牌库。"""
        old_days = data.get("days")
        if not isinstance(old_days, dict):
            return None
        state = self._empty_state()
        history_raw = data.get("history")
        if isinstance(history_raw, dict):
            state["history"] = {
                str(key): str(stamp)
                for key, stamp in history_raw.items()
                if isinstance(key, str) and key and isinstance(stamp, str) and stamp
            }
        for stamp, old_day in old_days.items():
            if not isinstance(stamp, str) or not isinstance(old_day, dict):
                continue
            old_cards = old_day.get("cards") if isinstance(old_day.get("cards"), list) else []
            cards_by_key: dict[str, dict] = {}
            keys: list[str] = []
            for card in old_cards:
                if not isinstance(card, dict):
                    continue
                key = str(card.get("key") or "").strip()
                work_id = str(card.get("work_id") or "").strip()
                folder = str(card.get("folder") or "").strip()
                if not key:
                    key = "id:%s" % work_id if work_id else ("dir:%s" % folder.casefold() if folder else "")
                if not key or key in cards_by_key:
                    continue
                item = dict(card)
                item.setdefault("key", key)
                cards_by_key[key] = item
                keys.append(key)
            if not keys:
                continue
            categories = {
                category: {"cards": [], "claims": {}, "work_data": {}, "group_limit": GROUP_CLAIM_LIMIT}
                for category in CATEGORIES
            }
            key_category: dict[str, str] = {}
            for key in keys:
                item = cards_by_key[key]
                category = "r18" if is_r18_work_tags(item.get("tags") or []) else "normal"
                key_category[key] = category
                categories[category]["cards"].append(key)
                categories[category]["work_data"][key] = item

            slot_to_key = {index + 1: key for index, key in enumerate(keys)}
            old_users = old_day.get("users") if isinstance(old_day.get("users"), dict) else {}
            qq_slot: dict[str, int] = {}
            for qq_text, slot_value in old_users.items():
                try:
                    qq_slot[str(int(qq_text))] = int(slot_value)
                except (TypeError, ValueError):
                    continue
            old_claims = old_day.get("claims") if isinstance(old_day.get("claims"), dict) else {}
            for slot_text, info in old_claims.items():
                if not isinstance(info, dict):
                    continue
                try:
                    slot = int(info.get("slot") or slot_text)
                except (TypeError, ValueError):
                    continue
                key = slot_to_key.get(slot)
                if not key:
                    continue
                category = key_category[key]
                qq = int(info.get("qq") or 0)
                if not qq:
                    for qq_text, mapped_slot in qq_slot.items():
                        if mapped_slot == slot:
                            qq = int(qq_text)
                            break
                claim = {
                    "qq": qq,
                    "name": _clean_name(info.get("name")),
                    "slot": categories[category]["cards"].index(key) + 1,
                    "work": key,
                    "time": str(info.get("time") or ""),
                    "mode": normalize_mode(info.get("mode") or "group"),
                }
                categories[category]["claims"][key] = claim
            state["days"][stamp] = {"categories": categories}
        return state

    def _save(self) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            payload = dict(self.state)
            payload["version"] = STATE_VERSION
            tmp = self.path.with_name(self.path.name + ".tmp")
            tmp.write_text(json.dumps(payload, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
            os.replace(tmp, self.path)
            self._needs_save = False
        except OSError:
            pass

    def reload(self) -> None:
        with self._lock:
            self._reload_locked()

    def _reload_locked(self) -> None:
        self.state = self._load()

    def _get_day_locked(self, today: str) -> dict:
        day = self.state["days"].get(today)
        if not isinstance(day, dict):
            day = {"categories": {category: _normalize_category_data({}) for category in CATEGORIES}}
            self.state["days"][today] = day
        else:
            cats = day.get("categories")
            if not isinstance(cats, dict):
                cats = {}
            day["categories"] = {
                category: _normalize_category_data(cats.get(category))
                for category in CATEGORIES
            }
            self.state["days"][today] = day
        return day

    def _get_category_locked(self, today: str, category: str) -> dict:
        day = self._get_day_locked(today)
        return day["categories"][normalize_category(category)]

    # ------------------------------------------------------------ 查询

    def day(self, today: str | None = None, category: str = "normal") -> dict:
        today = today or today_text()
        with self._lock:
            self._reload_locked()
            cat = self._get_category_locked(today, category)
            self.state["days"][today]["categories"][normalize_category(category)] = cat
            return cat

    def summary(self, today: str | None = None, category: str = "normal") -> tuple[int, int]:
        today = today or today_text()
        with self._lock:
            self._reload_locked()
            raw = self.state["days"].get(today)
            if not isinstance(raw, dict):
                return 0, GROUP_CLAIM_LIMIT
            cats = raw.get("categories") if isinstance(raw.get("categories"), dict) else {}
            cat = _normalize_category_data(cats.get(normalize_category(category)))
            return len(cat["claims"]), int(cat["group_limit"])

    def _work_from_cat(self, cat: dict, key: str, slot: int = 0) -> Work | None:
        data = cat.get("work_data", {}).get(key)
        if isinstance(data, dict):
            try:
                return Work.from_dict(data)
            except Exception:
                pass
        return self._works_by_key.get(key)

    def work_at(self, today: str, slot: int, category: str = "normal") -> Work | None:
        with self._lock:
            self._reload_locked()
            cat = self._get_category_locked(today, category)
            cards = cat["cards"]
            if 1 <= slot <= len(cards):
                return self._work_from_cat(cat, cards[slot - 1], slot)
            return None

    def claim_of(self, today: str, qq: int, category: str = "normal") -> tuple[int, Work | None]:
        with self._lock:
            self._reload_locked()
            cat = self._get_category_locked(today, category)
            qq_text = str(int(qq))
            cards = cat["cards"]
            for key, claim in cat["claims"].items():
                if str(claim.get("qq")) != qq_text:
                    continue
                try:
                    slot = int(claim.get("slot") or 0)
                except (TypeError, ValueError):
                    slot = 0
                if not slot:
                    slot = cards.index(key) + 1 if key in cards else 0
                return slot, self._work_from_cat(cat, key, slot)
            return 0, None

    def claimed_by(self, today: str, slot: int, category: str = "normal") -> dict | None:
        with self._lock:
            self._reload_locked()
            cat = self._get_category_locked(today, category)
            cards = cat["cards"]
            if not (1 <= slot <= len(cards)):
                return None
            key = cards[slot - 1]
            claim = cat["claims"].get(key)
            if isinstance(claim, dict):
                return claim
            for value in cat["claims"].values():
                if isinstance(value, dict) and int(value.get("slot") or 0) == slot:
                    return value
            return None

    def claim_mode(self, today: str, qq: int, category: str = "normal") -> str:
        with self._lock:
            self._reload_locked()
            cat = self._get_category_locked(today, category)
            qq_text = str(int(qq))
            for claim in cat["claims"].values():
                if str(claim.get("qq")) == qq_text:
                    return normalize_mode(claim.get("mode") or "group")
            return "group"

    # ------------------------------------------------------------ 抽牌

    def ensure_day(
        self,
        works: list[Work],
        today: str | None = None,
        slot_count: int = 10,
        cooldown_days: int = 30,
        exclude_favorites: bool = True,
        blocked_tags=None,
        check_exists: bool = True,
        category: str = "normal",
    ) -> dict:
        """准备指定分类当天的 10 张牌；不足时按分类、收藏/屏蔽与冷却补足。"""
        today = today or today_text()
        category = normalize_category(category)
        work_map = {work.key: work for work in works if work.key}
        self._works_by_key.update(work_map)
        group_limit = _clamp_group_limit(slot_count)
        with self._lock:
            self._reload_locked()
            cat = self._get_category_locked(today, category)
            cat["group_limit"] = group_limit
            changed = False

            cards = [key for key in cat["cards"] if key in work_map]
            if len(cards) != len(cat["cards"]):
                changed = True
            if len(cards) < CARD_COUNT:
                have = set(cards)
                pool = [
                    work for work in candidates(works, blocked_tags, exclude_favorites)
                    if _work_category(work) == category
                ]
                recent = self._recent_keys(today, cooldown_days)
                fresh = [
                    work for work in pool
                    if work.key not in have and work.key not in recent
                ]
                fallback = [work for work in pool if work.key not in have]
                random.shuffle(fresh)
                random.shuffle(fallback)
                added = 0
                for source in (fresh, fallback):
                    for work in source:
                        if len(cards) >= CARD_COUNT:
                            break
                        key = work.key
                        if not key or key in have:
                            continue
                        if check_exists and not self._usable(work):
                            continue
                        cards.append(key)
                        have.add(key)
                        added += 1
                    if len(cards) >= CARD_COUNT:
                        break
                if added:
                    changed = True

            work_data = cat.get("work_data") or {}
            for key in list(work_data.keys()):
                if key not in cards:
                    work_data.pop(key, None)
                    changed = True
            for key in cards:
                work = work_map.get(key)
                if work is not None:
                    data = work.to_dict()
                    if work_data.get(key) != data:
                        work_data[key] = data
                        changed = True
            for key in cards:
                if self.state["history"].get(key) != today:
                    changed = True
                self.state["history"][key] = today
            cat["cards"] = cards
            cat["work_data"] = work_data
            self.state["days"][today]["categories"][category] = cat
            if changed or not self.path.exists():
                self._save()
            return cat

    @staticmethod
    def _usable(work: Work) -> bool:
        try:
            return work.folder.is_dir()
        except OSError:
            return False

    def _recent_keys(self, today: str, cooldown_days: int) -> set[str]:
        if cooldown_days <= 0:
            return set()
        try:
            cutoff = date.fromisoformat(today) - timedelta(days=int(cooldown_days))
        except ValueError:
            return set()
        recent: set[str] = set()
        for key, stamp in self.state.get("history", {}).items():
            try:
                if date.fromisoformat(str(stamp)) >= cutoff:
                    recent.add(str(key))
            except ValueError:
                continue
        return recent

    # ------------------------------------------------------------ 占牌

    def claim(
        self,
        today: str,
        qq: int,
        name: str,
        slot: int | None = None,
        mode: str = "group",
        category: str = "normal",
    ) -> ClaimResult:
        mode = normalize_mode(mode)
        category = normalize_category(category)
        with self._lock:
            self._reload_locked()
            cat = self._get_category_locked(today, category)
            cards = cat["cards"]
            total_cards = len(cards)
            claims = cat["claims"]
            group_limit = int(cat["group_limit"])
            qq_text = str(int(qq))

            for key, claim in claims.items():
                if str(claim.get("qq")) != qq_text:
                    continue
                try:
                    existing_slot = int(claim.get("slot") or 0)
                except (TypeError, ValueError):
                    existing_slot = 0
                if not existing_slot:
                    existing_slot = cards.index(key) + 1 if key in cards else 0
                return ClaimResult(
                    STATUS_ALREADY,
                    slot=existing_slot,
                    work=self._work_from_cat(cat, key, existing_slot),
                    total=group_limit,
                    claimed=len(claims),
                    remaining=max(0, group_limit - len(claims)),
                    mode=normalize_mode(claim.get("mode") or "group"),
                    card_count=total_cards,
                    category=category,
                )
            if total_cards <= 0:
                return ClaimResult(
                    STATUS_EMPTY, total=group_limit, card_count=0, category=category
                )
            if len(claims) >= group_limit:
                return ClaimResult(
                    STATUS_FULL,
                    total=group_limit,
                    claimed=len(claims),
                    remaining=0,
                    card_count=total_cards,
                    category=category,
                )

            if slot is not None:
                if slot < 1 or slot > total_cards:
                    return ClaimResult(
                        STATUS_BAD_SLOT,
                        total=group_limit,
                        claimed=len(claims),
                        remaining=max(0, group_limit - len(claims)),
                        card_count=total_cards,
                        category=category,
                    )
                key = cards[slot - 1]
                if key in claims:
                    return ClaimResult(
                        STATUS_TAKEN,
                        slot=slot,
                        total=group_limit,
                        claimed=len(claims),
                        remaining=max(0, group_limit - len(claims)),
                        card_count=total_cards,
                        category=category,
                    )
            else:
                free = [
                    index for index in range(1, total_cards + 1)
                    if cards[index - 1] not in claims
                ]
                if not free:
                    return ClaimResult(
                        STATUS_FULL,
                        total=group_limit,
                        claimed=len(claims),
                        remaining=max(0, group_limit - len(claims)),
                        card_count=total_cards,
                        category=category,
                    )
                slot = random.choice(free)
                key = cards[slot - 1]

            claims[key] = {
                "qq": int(qq),
                "name": _clean_name(name),
                "slot": slot,
                "work": key,
                "time": time.strftime("%H:%M:%S"),
                "mode": mode,
            }
            cat["claims"] = claims
            cat["cards"] = cards
            self.state["days"][today]["categories"][category] = cat
            self._save()
            return ClaimResult(
                STATUS_OK,
                slot=slot,
                work=self._work_from_cat(cat, key, slot),
                total=group_limit,
                claimed=len(claims),
                remaining=max(0, group_limit - len(claims)),
                mode=mode,
                card_count=total_cards,
                category=category,
            )
