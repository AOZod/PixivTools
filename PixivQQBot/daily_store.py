"""每日共享牌库与占牌记录：与本地图库 daily_random.json 同步。

共享牌库每天 15 张牌；本地图库最多翻开 5 张，QQ 机器人服务群合计最多占 10 张。
任一边翻过的牌另一边视为已翻；群友翻牌记录 QQ/昵称，本地翻牌只标记已翻。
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

from config import DAILY_FILE, GALLERY_DAILY_FILE
from gallery_index import Work, candidates

STATE_VERSION = 1
SHARED_CARD_COUNT = 15
GROUP_CLAIM_LIMIT = 10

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


def normalize_mode(mode: str) -> str:
    value = str(mode or "").strip().casefold()
    if value in ("private", "私信"):
        return "private"
    return "group"


def today_text() -> str:
    return datetime.now().strftime("%Y-%m-%d")


def _clean_name(name: str) -> str:
    text = " ".join(str(name or "").split())[:32]
    return text or "群友"


def shared_key(work: Work) -> str:
    """与 PixivGallery 的 daily_key 保持一致。"""
    return work.work_id or str(work.folder)


def _clamp_group_limit(value, default: int = GROUP_CLAIM_LIMIT) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        return default
    return max(1, min(GROUP_CLAIM_LIMIT, number))


def _normalize_day(day) -> dict:
    if not isinstance(day, dict):
        day = {}
    cards_raw = day.get("cards")
    cards = [
        key for key in (cards_raw if isinstance(cards_raw, list) else [])
        if isinstance(key, str) and key
    ]
    flipped_raw = day.get("flipped")
    flipped: list[str] = []
    for key in (flipped_raw if isinstance(flipped_raw, list) else []):
        if isinstance(key, str) and key and key not in flipped:
            flipped.append(key)
    local_raw = day.get("local_flipped")
    if isinstance(local_raw, list):
        local_flipped: list[str] = []
        for key in local_raw:
            if isinstance(key, str) and key and key not in local_flipped:
                local_flipped.append(key)
    else:
        local_flipped = list(flipped)
    claims_raw = day.get("claims")
    claims: dict[str, dict] = {}
    if isinstance(claims_raw, dict):
        for key, claim in claims_raw.items():
            if isinstance(key, str) and isinstance(claim, dict):
                claims[key] = dict(claim)
    work_data_raw = day.get("work_data")
    work_data = {
        str(key): dict(value)
        for key, value in (work_data_raw.items() if isinstance(work_data_raw, dict) else [])
        if isinstance(key, str) and isinstance(value, dict)
    }
    for key in local_flipped:
        if key not in flipped:
            flipped.append(key)
    for key in claims:
        if key not in flipped:
            flipped.append(key)
    day["cards"] = cards
    day["flipped"] = flipped
    day["local_flipped"] = local_flipped
    day["claims"] = claims
    day["work_data"] = work_data
    day["group_limit"] = _clamp_group_limit(day.get("group_limit"))
    return day


class DailyStore:
    def __init__(
        self,
        path: Path | None = None,
        legacy_path: Path | None = None,
    ):
        if path is None:
            self.path = Path(GALLERY_DAILY_FILE)
            self._legacy_path = Path(DAILY_FILE) if legacy_path is None else Path(legacy_path)
        else:
            self.path = Path(path)
            self._legacy_path = Path(legacy_path) if legacy_path is not None else None
        self._lock = threading.RLock()
        self._works_by_key: dict[str, Work] = {}
        self.state = self._load()
        self._migrate_legacy()
        self.reload()

    # ------------------------------------------------------------ 读写

    def _load(self) -> dict:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = {}
        if not isinstance(data, dict) or int(data.get("version") or 0) != STATE_VERSION:
            data = {"version": STATE_VERSION, "days": {}, "opened": {}, "last_auto_open": ""}
        if not isinstance(data.get("days"), dict):
            data["days"] = {}
        if not isinstance(data.get("opened"), dict):
            data["opened"] = {}
        if not isinstance(data.get("last_auto_open"), str):
            data["last_auto_open"] = ""
        return data

    def reload(self) -> None:
        with self._lock:
            self._reload_locked()

    def _reload_locked(self) -> None:
        self.state = self._load()

    def _save(self) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            payload = dict(self.state)
            payload["version"] = STATE_VERSION
            tmp = self.path.with_name(self.path.name + ".tmp")
            tmp.write_text(json.dumps(payload, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
            os.replace(tmp, self.path)
        except OSError:
            pass

    def _migrate_legacy(self) -> None:
        """把旧版机器人独立的 daily.json 合并到共享图库每日状态。"""
        legacy_path = self._legacy_path
        if legacy_path is None or not legacy_path.is_file():
            return
        try:
            legacy = json.loads(legacy_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        if not isinstance(legacy, dict):
            return
        legacy_days = legacy.get("days")
        if not isinstance(legacy_days, dict) or not legacy_days:
            return
        changed = False
        with self._lock:
            self._reload_locked()
            for stamp, old_day in legacy_days.items():
                if not isinstance(stamp, str) or not isinstance(old_day, dict):
                    continue
                shared_day = self.state["days"].get(stamp)
                if isinstance(shared_day, dict) and shared_day.get("cards"):
                    continue
                old_cards = old_day.get("cards") if isinstance(old_day.get("cards"), list) else []
                cards: list[str] = []
                work_data: dict[str, dict] = {}
                for card in old_cards:
                    if not isinstance(card, dict):
                        continue
                    key = str(card.get("work_id") or card.get("folder") or "").strip()
                    if not key or key in cards:
                        continue
                    cards.append(key)
                    work_data[key] = card
                if not cards:
                    continue
                old_claims = old_day.get("claims") if isinstance(old_day.get("claims"), dict) else {}
                old_users = old_day.get("users") if isinstance(old_day.get("users"), dict) else {}
                qq_slot: dict[str, int] = {}
                for qq_text, slot_value in old_users.items():
                    try:
                        qq_slot[str(int(qq_text))] = int(slot_value)
                    except (TypeError, ValueError):
                        continue
                claims: dict[str, dict] = {}
                for slot_text, info in old_claims.items():
                    if not isinstance(info, dict):
                        continue
                    try:
                        slot = int(slot_text)
                    except (TypeError, ValueError):
                        continue
                    if not (1 <= slot <= len(cards)):
                        continue
                    key = cards[slot - 1]
                    qq = int(info.get("qq") or 0)
                    if not qq:
                        for qq_text, mapped_slot in qq_slot.items():
                            if mapped_slot == slot:
                                qq = int(qq_text)
                                break
                    claim = {
                        "qq": qq,
                        "name": _clean_name(info.get("name")),
                        "slot": slot,
                        "work": key,
                        "time": str(info.get("time") or ""),
                        "mode": normalize_mode(info.get("mode") or "group"),
                    }
                    claims[key] = claim
                    self.state["opened"].setdefault(key, stamp)
                day = _normalize_day({
                    "cards": cards,
                    "flipped": list(claims.keys()),
                    "local_flipped": [],
                    "claims": claims,
                    "work_data": work_data,
                    "group_limit": GROUP_CLAIM_LIMIT,
                })
                self.state["days"][stamp] = day
                changed = True
            if changed:
                self._save()

    def _get_day(self, today: str) -> dict:
        day = self.state["days"].get(today)
        if not isinstance(day, dict):
            day = _normalize_day({})
            self.state["days"][today] = day
        else:
            day = _normalize_day(day)
            self.state["days"][today] = day
        return day

    # ------------------------------------------------------------ 查询

    def day(self, today: str | None = None) -> dict:
        today = today or today_text()
        with self._lock:
            self._reload_locked()
            day = self._get_day(today)
            self.state["days"][today] = day
            return day

    def summary(self, today: str | None = None) -> tuple[int, int]:
        today = today or today_text()
        with self._lock:
            self._reload_locked()
            raw = self.state["days"].get(today)
            if not isinstance(raw, dict):
                return 0, GROUP_CLAIM_LIMIT
            day = _normalize_day(raw)
            return len(day["claims"]), int(day["group_limit"])

    def _work_from_day(self, day: dict, key: str, slot: int = 0) -> Work | None:
        data = day.get("work_data", {}).get(key)
        if isinstance(data, dict):
            try:
                return Work.from_dict(data)
            except Exception:
                pass
        return self._works_by_key.get(key)

    def work_at(self, today: str, slot: int) -> Work | None:
        with self._lock:
            self._reload_locked()
            day = self._get_day(today)
            cards = day["cards"]
            if 1 <= slot <= len(cards):
                return self._work_from_day(day, cards[slot - 1], slot)
            return None

    def claim_of(self, today: str, qq: int) -> tuple[int, Work | None]:
        with self._lock:
            self._reload_locked()
            day = self._get_day(today)
            qq_text = str(int(qq))
            for key, claim in day["claims"].items():
                if str(claim.get("qq")) != qq_text:
                    continue
                try:
                    slot = int(claim.get("slot") or 0)
                except (TypeError, ValueError):
                    slot = 0
                if not slot:
                    slot = day["cards"].index(key) + 1 if key in day["cards"] else 0
                return slot, self._work_from_day(day, key, slot)
            return 0, None

    def claimed_by(self, today: str, slot: int) -> dict | None:
        with self._lock:
            self._reload_locked()
            day = self._get_day(today)
            cards = day["cards"]
            if not (1 <= slot <= len(cards)):
                return None
            key = cards[slot - 1]
            claim = day["claims"].get(key)
            if isinstance(claim, dict):
                return claim
            for value in day["claims"].values():
                if isinstance(value, dict) and int(value.get("slot") or 0) == slot:
                    return value
            return None

    def claim_mode(self, today: str, qq: int) -> str:
        with self._lock:
            self._reload_locked()
            day = self._get_day(today)
            qq_text = str(int(qq))
            for claim in day["claims"].values():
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
    ) -> dict:
        """读取并同步本地图库的共享牌库；不足 15 张时补足。"""
        today = today or today_text()
        work_map = {shared_key(work): work for work in works if shared_key(work)}
        self._works_by_key.update(work_map)
        group_limit = _clamp_group_limit(slot_count)
        with self._lock:
            self._reload_locked()
            day = self._get_day(today)
            day["group_limit"] = group_limit
            cards = day["cards"]
            changed = False
            if len(cards) < SHARED_CARD_COUNT:
                have = set(cards)
                pool = candidates(works, blocked_tags, exclude_favorites)
                recent = self._recent_keys(today, cooldown_days)
                fresh = [
                    work for work in pool
                    if shared_key(work) not in have and shared_key(work) not in recent
                ]
                fallback = [work for work in pool if shared_key(work) not in have]
                random.shuffle(fresh)
                random.shuffle(fallback)
                added = 0
                for source in (fresh, fallback):
                    for work in source:
                        if len(cards) >= SHARED_CARD_COUNT:
                            break
                        key = shared_key(work)
                        if not key or key in have:
                            continue
                        if check_exists and not self._usable(work):
                            continue
                        cards.append(key)
                        have.add(key)
                        added += 1
                    if len(cards) >= SHARED_CARD_COUNT:
                        break
                if added:
                    changed = True
            work_data = day.get("work_data") or {}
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
            day["work_data"] = work_data
            day["cards"] = cards
            day = _normalize_day(day)
            self.state["days"][today] = day
            if changed or not self.path.exists():
                self._save()
            return day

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
        for key, stamp in self.state.get("opened", {}).items():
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
    ) -> ClaimResult:
        mode = normalize_mode(mode)
        with self._lock:
            self._reload_locked()
            day = self._get_day(today)
            cards = day["cards"]
            total_cards = len(cards)
            claims = day["claims"]
            group_limit = int(day["group_limit"])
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
                    work=self._work_from_day(day, key, existing_slot),
                    total=group_limit,
                    claimed=len(claims),
                    remaining=max(0, group_limit - len(claims)),
                    mode=normalize_mode(claim.get("mode") or "group"),
                    card_count=total_cards,
                )
            if total_cards <= 0:
                return ClaimResult(STATUS_EMPTY, total=group_limit, card_count=0)
            if len(claims) >= group_limit:
                return ClaimResult(
                    STATUS_FULL,
                    total=group_limit,
                    claimed=len(claims),
                    remaining=0,
                    card_count=total_cards,
                )

            if slot is not None:
                if slot < 1 or slot > total_cards:
                    return ClaimResult(
                        STATUS_BAD_SLOT,
                        total=group_limit,
                        claimed=len(claims),
                        remaining=max(0, group_limit - len(claims)),
                        card_count=total_cards,
                    )
                key = cards[slot - 1]
                if key in claims or key in day["flipped"]:
                    return ClaimResult(
                        STATUS_TAKEN,
                        slot=slot,
                        total=group_limit,
                        claimed=len(claims),
                        remaining=max(0, group_limit - len(claims)),
                        card_count=total_cards,
                    )
            else:
                free = [
                    index for index in range(1, total_cards + 1)
                    if cards[index - 1] not in claims and cards[index - 1] not in day["flipped"]
                ]
                if not free:
                    return ClaimResult(
                        STATUS_FULL,
                        total=group_limit,
                        claimed=len(claims),
                        remaining=max(0, group_limit - len(claims)),
                        card_count=total_cards,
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
            if key not in day["flipped"]:
                day["flipped"].append(key)
            self.state["opened"].setdefault(key, today)
            self.state["days"][today] = day
            self._save()
            return ClaimResult(
                STATUS_OK,
                slot=slot,
                work=self._work_from_day(day, key, slot),
                total=group_limit,
                claimed=len(claims),
                remaining=max(0, group_limit - len(claims)),
                mode=mode,
                card_count=total_cards,
            )
