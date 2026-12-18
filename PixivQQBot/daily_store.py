"""每日牌库与占牌记录：当天 10 张作品，前 10 位群友各占一张。"""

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

STATE_VERSION = 1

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
    mode: str = "private"


def normalize_mode(mode: str) -> str:
    return "group" if str(mode or "").strip().casefold() in ("group", "群发", "public") else "private"


def today_text() -> str:
    return datetime.now().strftime("%Y-%m-%d")


def _clean_name(name: str) -> str:
    text = " ".join(str(name or "").split())[:32]
    return text or "群友"


class DailyStore:
    def __init__(self, path: Path = DAILY_FILE):
        self.path = Path(path)
        self._lock = threading.RLock()
        self.state = self._load()

    # ------------------------------------------------------------ 读写

    def _load(self) -> dict:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = {}
        if not isinstance(data, dict) or int(data.get("version") or 0) != STATE_VERSION:
            data = {"version": STATE_VERSION, "days": {}, "history": {}}
        if not isinstance(data.get("days"), dict):
            data["days"] = {}
        if not isinstance(data.get("history"), dict):
            data["history"] = {}
        return data

    def reload(self) -> None:
        with self._lock:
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

    # ------------------------------------------------------------ 查询

    def day(self, today: str | None = None) -> dict:
        today = today or today_text()
        with self._lock:
            day = self.state["days"].get(today)
            if not isinstance(day, dict):
                day = {"cards": [], "claims": {}, "users": {}}
                self.state["days"][today] = day
            if not isinstance(day.get("cards"), list):
                day["cards"] = []
            if not isinstance(day.get("claims"), dict):
                day["claims"] = {}
            if not isinstance(day.get("users"), dict):
                day["users"] = {}
            return day

    def summary(self, today: str | None = None) -> tuple[int, int]:
        with self._lock:
            day = self.state["days"].get(today or today_text()) or {}
            cards = day.get("cards") if isinstance(day.get("cards"), list) else []
            claims = day.get("claims") if isinstance(day.get("claims"), dict) else {}
            return len(claims), len(cards)

    def work_at(self, today: str, slot: int) -> Work | None:
        with self._lock:
            day = self.day(today)
            cards = day["cards"]
            if 1 <= slot <= len(cards):
                return Work.from_dict(cards[slot - 1])
            return None

    def claim_of(self, today: str, qq: int) -> tuple[int, Work | None]:
        with self._lock:
            day = self.day(today)
            slot = day["users"].get(str(qq))
            try:
                slot_number = int(slot)
            except (TypeError, ValueError):
                return 0, None
            return slot_number, self.work_at(today, slot_number)

    def claimed_by(self, today: str, slot: int) -> dict | None:
        with self._lock:
            claim = self.day(today)["claims"].get(str(slot))
            return claim if isinstance(claim, dict) else None

    def claim_mode(self, today: str, qq: int) -> str:
        with self._lock:
            slot, _work = self.claim_of(today, qq)
            if not slot:
                return "private"
            claim = self.claimed_by(today, slot) or {}
            return normalize_mode(claim.get("mode") or "private")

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
        """获取当天牌面；不足时从图库补足，并记录作品避免近期重复。"""
        today = today or today_text()
        slot_count = max(1, min(30, int(slot_count)))
        with self._lock:
            day = self.day(today)
            cards = [card for card in day["cards"] if isinstance(card, dict) and card.get("key")]
            day["cards"] = cards
            self._prune(today)
            if len(cards) >= slot_count:
                return day

            have = {str(card.get("key")) for card in cards}
            pool = candidates(works, blocked_tags, exclude_favorites)
            recent = self._recent_keys(today, cooldown_days)
            fresh = [work for work in pool if work.key not in have and work.key not in recent]
            fallback = [work for work in pool if work.key not in have]
            random.shuffle(fresh)
            random.shuffle(fallback)

            added = 0
            for work in fresh:
                if len(cards) >= slot_count:
                    break
                if check_exists and not self._usable(work):
                    continue
                cards.append(work.to_dict())
                have.add(work.key)
                self.state["history"][work.key] = today
                added += 1
            if len(cards) < slot_count:
                for work in fallback:
                    if len(cards) >= slot_count:
                        break
                    if work.key in have:
                        continue
                    if check_exists and not self._usable(work):
                        continue
                    cards.append(work.to_dict())
                    have.add(work.key)
                    self.state["history"][work.key] = today
                    added += 1
            day["cards"] = cards
            if added or not self.path.exists():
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
        for key, stamp in self.state.get("history", {}).items():
            try:
                if date.fromisoformat(str(stamp)) >= cutoff:
                    recent.add(str(key))
            except ValueError:
                continue
        return recent

    def _prune(self, today: str) -> None:
        try:
            cutoff_day = date.fromisoformat(today) - timedelta(days=400)
        except ValueError:
            return
        days = self.state.get("days", {})
        for stamp in list(days):
            try:
                if date.fromisoformat(stamp) < cutoff_day:
                    days.pop(stamp, None)
            except ValueError:
                days.pop(stamp, None)
        history = self.state.get("history", {})
        for key, stamp in list(history.items()):
            try:
                if date.fromisoformat(str(stamp)) < cutoff_day:
                    history.pop(key, None)
            except ValueError:
                history.pop(key, None)

    # ------------------------------------------------------------ 占牌

    def claim(
        self,
        today: str,
        qq: int,
        name: str,
        slot: int | None = None,
        mode: str = "private",
    ) -> ClaimResult:
        mode = normalize_mode(mode)
        with self._lock:
            day = self.day(today)
            cards = day["cards"]
            total = len(cards)
            claims = day["claims"]
            users = day["users"]
            qq_key = str(qq)

            if qq_key in users:
                existing = int(users[qq_key])
                existing_claim = claims.get(str(existing)) or {}
                return ClaimResult(
                    STATUS_ALREADY,
                    slot=existing,
                    work=Work.from_dict(cards[existing - 1]) if 1 <= existing <= total else None,
                    total=total,
                    claimed=len(claims),
                    remaining=max(0, total - len(claims)),
                    mode=normalize_mode(existing_claim.get("mode") or "private"),
                )
            if total <= 0:
                return ClaimResult(STATUS_EMPTY, total=0)
            if len(claims) >= total:
                return ClaimResult(STATUS_FULL, total=total, claimed=len(claims), remaining=0)

            if slot is not None:
                if slot < 1 or slot > total:
                    return ClaimResult(
                        STATUS_BAD_SLOT,
                        total=total,
                        claimed=len(claims),
                        remaining=max(0, total - len(claims)),
                    )
                if str(slot) in claims:
                    return ClaimResult(
                        STATUS_TAKEN,
                        slot=slot,
                        total=total,
                        claimed=len(claims),
                        remaining=max(0, total - len(claims)),
                    )
            else:
                free = [index for index in range(1, total + 1) if str(index) not in claims]
                if not free:
                    return ClaimResult(STATUS_FULL, total=total, claimed=len(claims), remaining=0)
                slot = random.choice(free)

            claims[str(slot)] = {
                "qq": int(qq),
                "name": _clean_name(name),
                "time": time.strftime("%H:%M:%S"),
                "mode": mode,
            }
            users[qq_key] = slot
            self._save()
            work = Work.from_dict(cards[slot - 1]) if 1 <= slot <= total else None
            return ClaimResult(
                STATUS_OK,
                slot=slot,
                work=work,
                total=total,
                claimed=len(claims),
                remaining=max(0, total - len(claims)),
                mode=mode,
            )
