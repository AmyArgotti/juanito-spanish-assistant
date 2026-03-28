from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any, Dict, List, Optional
import hashlib
import json
import os
import threading
import time

from config import JUANITO_DATA_FILE as DATA_FILE


@dataclass
class VocabItem:
    id: str
    src: str
    dst: str
    direction: str
    created_ts: int
    seen_in_learn: bool = False
    learned: bool = False
    correct_answers: int = 0
    wrong_answers: int = 0


@dataclass
class UserStats:
    xp: int = 0
    streak_days: int = 0
    learned_words: int = 0
    translations: int = 0
    quiz_correct: int = 0
    quiz_wrong: int = 0
    last_active_day: int = 0


@dataclass
class ReminderItem:
    id: str
    user_id: int
    text: str
    remind_at_ts: int
    created_ts: int
    sent: bool = False


class Storage:
    def __init__(self, path: str = DATA_FILE) -> None:
        self.path = path
        self.lock = threading.RLock()

        self.states: Dict[int, str] = {}
        self.stats: Dict[int, UserStats] = {}
        self.vocab: Dict[int, List[VocabItem]] = {}
        self.learn_index: Dict[int, int] = {}
        self.quiz_current: Dict[int, str] = {}
        self.quiz_options: Dict[int, List[str]] = {}
        self.reminders: Dict[int, List[ReminderItem]] = {}
        self.last_learn_item: Dict[int, str] = {}

        self._load()

    def _serialize(self) -> Dict[str, Any]:
        return {
            "states": {str(k): v for k, v in self.states.items()},
            "stats": {str(k): asdict(v) for k, v in self.stats.items()},
            "vocab": {str(k): [asdict(x) for x in v] for k, v in self.vocab.items()},
            "learn_index": {str(k): v for k, v in self.learn_index.items()},
            "quiz_current": {str(k): v for k, v in self.quiz_current.items()},
            "quiz_options": {str(k): list(v) for k, v in self.quiz_options.items()},
            "reminders": {str(k): [asdict(x) for x in v] for k, v in self.reminders.items()},
            "last_learn_item": {str(k): v for k, v in self.last_learn_item.items()},
        }

    def _save(self) -> None:
        with self.lock:
            directory = os.path.dirname(os.path.abspath(self.path))
            if directory:
                os.makedirs(directory, exist_ok=True)

            tmp_path = f"{self.path}.tmp"
            with open(tmp_path, "w", encoding="utf-8") as f:
                json.dump(self._serialize(), f, ensure_ascii=False, indent=2)
            os.replace(tmp_path, self.path)

    def _load(self) -> None:
        with self.lock:
            if not os.path.exists(self.path):
                return

            try:
                with open(self.path, "r", encoding="utf-8") as f:
                    raw = json.load(f)
            except Exception:
                return

            self.states = {int(k): v for k, v in raw.get("states", {}).items()}
            self.stats = {int(k): UserStats(**v) for k, v in raw.get("stats", {}).items()}
            self.vocab = {
                int(k): [VocabItem(**item) for item in items]
                for k, items in raw.get("vocab", {}).items()
            }
            self.learn_index = {int(k): int(v) for k, v in raw.get("learn_index", {}).items()}
            self.quiz_current = {int(k): v for k, v in raw.get("quiz_current", {}).items()}
            self.quiz_options = {int(k): list(v) for k, v in raw.get("quiz_options", {}).items()}
            self.reminders = {
                int(k): [ReminderItem(**item) for item in items]
                for k, items in raw.get("reminders", {}).items()
            }
            self.last_learn_item = {
                int(k): v for k, v in raw.get("last_learn_item", {}).items()
            }

    def _today_key(self) -> int:
        t = time.localtime()
        return t.tm_year * 10000 + t.tm_mon * 100 + t.tm_mday

    def _make_vocab_id(self, src: str, dst: str, direction: str) -> str:
        base = f"{direction.strip().upper()}|{src.strip().lower()}|{dst.strip().lower()}"
        return hashlib.sha256(base.encode("utf-8")).hexdigest()[:24]

    def _make_reminder_id(self, user_id: int, text: str, remind_at_ts: int) -> str:
        base = f"{int(user_id)}|{text.strip()}|{int(remind_at_ts)}"
        return hashlib.sha256(base.encode("utf-8")).hexdigest()[:24]

    def _ensure_user_stats(self, user_id: int) -> UserStats:
        uid = int(user_id)
        if uid not in self.stats:
            self.stats[uid] = UserStats()
        return self.stats[uid]

    def _ensure_vocab_bucket(self, user_id: int) -> List[VocabItem]:
        uid = int(user_id)
        if uid not in self.vocab:
            self.vocab[uid] = []
        return self.vocab[uid]

    def _ensure_reminder_bucket(self, user_id: int) -> List[ReminderItem]:
        uid = int(user_id)
        if uid not in self.reminders:
            self.reminders[uid] = []
        return self.reminders[uid]

    def _find_vocab_item_nolock(self, user_id: int, vocab_id: str) -> Optional[VocabItem]:
        items = self.vocab.get(int(user_id), [])
        for item in items:
            if item.id == vocab_id:
                return item
        return None

    def _recount_learned_words_nolock(self, user_id: int) -> None:
        uid = int(user_id)
        stats = self._ensure_user_stats(uid)
        stats.learned_words = sum(1 for x in self.vocab.get(uid, []) if x.learned)

    def _touch_activity_nolock(self, user_id: int) -> None:
        stats = self._ensure_user_stats(user_id)
        today = self._today_key()

        if stats.last_active_day == 0:
            stats.streak_days = 1
        elif stats.last_active_day == today:
            pass
        else:
            try:
                prev_struct = time.strptime(str(stats.last_active_day), "%Y%m%d")
                now_struct = time.strptime(str(today), "%Y%m%d")
                prev_ts = int(time.mktime(prev_struct))
                now_ts = int(time.mktime(now_struct))
                day_diff = (now_ts - prev_ts) // 86400
            except Exception:
                day_diff = 999

            if day_diff == 1:
                stats.streak_days += 1
            else:
                stats.streak_days = 1

        stats.last_active_day = today

    def set_state(self, user_id: int, state: str) -> None:
        with self.lock:
            self.states[int(user_id)] = state
            self._save()

    def get_state(self, user_id: int) -> Optional[str]:
        with self.lock:
            return self.states.get(int(user_id))

    def clear_state(self, user_id: int) -> None:
        with self.lock:
            self.states.pop(int(user_id), None)
            self._save()

    def get_stats(self, user_id: int) -> UserStats:
        with self.lock:
            stats = self._ensure_user_stats(user_id)
            self._save()
            return stats

    def touch_activity(self, user_id: int) -> None:
        with self.lock:
            self._touch_activity_nolock(user_id)
            self._save()

    def add_xp(self, user_id: int, delta: int) -> None:
        with self.lock:
            stats = self._ensure_user_stats(user_id)
            stats.xp += int(delta)
            self._touch_activity_nolock(user_id)
            self._save()

    def increment_translations(self, user_id: int, delta: int = 1) -> None:
        with self.lock:
            stats = self._ensure_user_stats(user_id)
            stats.translations += int(delta)
            self._touch_activity_nolock(user_id)
            self._save()

    def get_vocab_items(self, user_id: int) -> List[VocabItem]:
        with self.lock:
            return list(self.vocab.get(int(user_id), []))

    def find_vocab_item(self, user_id: int, vocab_id: str) -> Optional[VocabItem]:
        with self.lock:
            return self._find_vocab_item_nolock(user_id, vocab_id)

    def add_vocab(self, user_id: int, src: str, dst: str, direction: str) -> VocabItem:
        with self.lock:
            uid = int(user_id)
            items = self._ensure_vocab_bucket(uid)

            src_clean = src.strip()
            dst_clean = dst.strip()
            direction_clean = direction.strip().upper()

            vocab_id = self._make_vocab_id(src_clean, dst_clean, direction_clean)
            existing = self._find_vocab_item_nolock(uid, vocab_id)
            if existing:
                return existing

            item = VocabItem(
                id=vocab_id,
                src=src_clean,
                dst=dst_clean,
                direction=direction_clean,
                created_ts=int(time.time()),
            )
            items.append(item)
            self._recount_learned_words_nolock(uid)
            self._save()
            return item

    def mark_seen_in_learn(self, user_id: int, vocab_id: str) -> None:
        with self.lock:
            item = self._find_vocab_item_nolock(user_id, vocab_id)
            if item and not item.seen_in_learn:
                item.seen_in_learn = True
                self._save()

    def mark_learned(self, user_id: int, vocab_id: str) -> None:
        with self.lock:
            item = self._find_vocab_item_nolock(user_id, vocab_id)
            if item and not item.learned:
                item.learned = True
                item.correct_answers += 1
                self._recount_learned_words_nolock(user_id)
                self._save()

    def mark_quiz_correct(self, user_id: int, vocab_id: str) -> None:
        with self.lock:
            item = self._find_vocab_item_nolock(user_id, vocab_id)
            if item:
                item.correct_answers += 1
                item.learned = True

            stats = self._ensure_user_stats(user_id)
            stats.quiz_correct += 1
            self._recount_learned_words_nolock(user_id)
            self._touch_activity_nolock(user_id)
            self._save()

    def mark_quiz_wrong(self, user_id: int, vocab_id: str) -> None:
        with self.lock:
            item = self._find_vocab_item_nolock(user_id, vocab_id)
            if item:
                item.wrong_answers += 1

            stats = self._ensure_user_stats(user_id)
            stats.quiz_wrong += 1
            self._touch_activity_nolock(user_id)
            self._save()

    def reset_learn_pointer(self, user_id: int) -> None:
        with self.lock:
            self.learn_index[int(user_id)] = 0
            self._save()

    def next_learn_item(self, user_id: int) -> Optional[VocabItem]:
        with self.lock:
            uid = int(user_id)
            items = self.vocab.get(uid, [])
            if not items:
                return None

            idx = self.learn_index.get(uid, 0)

            while idx < len(items):
                item = items[idx]
                idx += 1
                self.learn_index[uid] = idx

                if item.learned or item.seen_in_learn:
                    continue

                self._save()
                return item

            self._save()
            return None

    def set_last_learn_item(self, user_id: int, vocab_id: str) -> None:
        with self.lock:
            self.last_learn_item[int(user_id)] = vocab_id
            self._save()

    def get_last_learn_item(self, user_id: int) -> Optional[VocabItem]:
        with self.lock:
            vocab_id = self.last_learn_item.get(int(user_id))
            if not vocab_id:
                return None
            return self._find_vocab_item_nolock(user_id, vocab_id)

    def set_current_quiz_item(self, user_id: int, vocab_id: str) -> None:
        with self.lock:
            self.quiz_current[int(user_id)] = vocab_id
            self._save()

    def get_current_quiz_item(self, user_id: int) -> Optional[VocabItem]:
        with self.lock:
            vocab_id = self.quiz_current.get(int(user_id))
            if not vocab_id:
                return None
            return self._find_vocab_item_nolock(user_id, vocab_id)

    def set_current_quiz_options(self, user_id: int, options: List[str]) -> None:
        with self.lock:
            self.quiz_options[int(user_id)] = list(options)
            self._save()

    def get_current_quiz_options(self, user_id: int) -> List[str]:
        with self.lock:
            return list(self.quiz_options.get(int(user_id), []))

    def clear_current_quiz_item(self, user_id: int) -> None:
        with self.lock:
            uid = int(user_id)
            self.quiz_current.pop(uid, None)
            self.quiz_options.pop(uid, None)
            self._save()

    def quiz_pool(self, user_id: int) -> List[VocabItem]:
        with self.lock:
            return [
                item
                for item in self.vocab.get(int(user_id), [])
                if item.seen_in_learn and not item.learned
            ]

    def add_reminder(self, user_id: int, text: str, remind_at_ts: int) -> ReminderItem:
        with self.lock:
            uid = int(user_id)
            items = self._ensure_reminder_bucket(uid)
            reminder_id = self._make_reminder_id(uid, text, int(remind_at_ts))

            for item in items:
                if item.id == reminder_id:
                    return item

            item = ReminderItem(
                id=reminder_id,
                user_id=uid,
                text=text.strip(),
                remind_at_ts=int(remind_at_ts),
                created_ts=int(time.time()),
                sent=False,
            )
            items.append(item)
            self._save()
            return item

    def get_all_pending_reminders(self) -> List[ReminderItem]:
        with self.lock:
            result: List[ReminderItem] = []
            for items in self.reminders.values():
                for item in items:
                    if not item.sent:
                        result.append(item)
            return list(result)

    def mark_reminder_sent(self, reminder_id: str) -> None:
        with self.lock:
            for items in self.reminders.values():
                for item in items:
                    if item.id == reminder_id and not item.sent:
                        item.sent = True
                        self._save()
                        return

    def clear_user_reminders(self, user_id: int) -> None:
        with self.lock:
            self.reminders[int(user_id)] = []
            self._save()

    def get_user_pending_reminders(self, user_id: int) -> List[ReminderItem]:
        with self.lock:
            return [
                item
                for item in self.reminders.get(int(user_id), [])
                if not item.sent
            ]

    def dump_debug(self) -> Dict[str, Any]:
        with self.lock:
            return self._serialize()