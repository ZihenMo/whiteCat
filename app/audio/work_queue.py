"""Priority turn gate and short-lived working memory for full-duplex conversation."""

from __future__ import annotations

import asyncio
import heapq
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Any

# Priority levels (smaller number runs first).
PRIORITY_CONTROL = 0
PRIORITY_FAST = 1
PRIORITY_DIALOGUE = 2
PRIORITY_NOTIFICATION = 3

DEFAULT_MEDIA_MEMORY_TTL_SEC = 15 * 60
DEFAULT_PENDING_ACTION_TTL_SEC = 10 * 60


class PriorityTurnGate:
    """Single-execution gate that wakes waiters by priority while preserving FIFO per level."""

    def __init__(self) -> None:
        self._busy = False
        self._waiters: list[tuple[int, int, asyncio.Future[None]]] = []
        self._seq = 0
        self._lock = asyncio.Lock()

    @property
    def locked(self) -> bool:
        return self._busy

    @property
    def pending_count(self) -> int:
        return sum(1 for _, _, fut in self._waiters if not fut.done())

    @property
    def queue_snapshot(self) -> list[dict[str, Any]]:
        items = [
            {"priority": prio, "seq": seq}
            for prio, seq, fut in sorted(self._waiters, key=lambda x: (x[0], x[1]))
            if not fut.done()
        ]
        return items

    async def acquire(self, priority: int = PRIORITY_DIALOGUE) -> None:
        async with self._lock:
            if not self._busy and not self._waiters:
                self._busy = True
                return
            fut: asyncio.Future[None] = asyncio.get_running_loop().create_future()
            self._seq += 1
            heapq.heappush(self._waiters, (int(priority), self._seq, fut))
        try:
            await fut
        except asyncio.CancelledError:
            async with self._lock:
                if fut.done() and not fut.cancelled():
                    self._hand_off_or_release_locked()
            raise

    async def release(self) -> None:
        async with self._lock:
            self._hand_off_or_release_locked()

    def cancel_waiters(self) -> int:
        """Cancel every queued waiter; ownership of an already-running turn is unaffected."""
        cancelled = 0
        for _, _, fut in self._waiters:
            if not fut.done():
                fut.cancel()
                cancelled += 1
        self._waiters = [(prio, seq, fut) for prio, seq, fut in self._waiters if not fut.done()]
        heapq.heapify(self._waiters)
        return cancelled

    def _hand_off_or_release_locked(self) -> None:
        while self._waiters:
            _, _, fut = heapq.heappop(self._waiters)
            if fut.done():
                continue
            fut.set_result(None)
            # Ownership is transferred directly; _busy stays True.
            return
        self._busy = False


@dataclass
class SuspendedMedia:
    queue: list[dict[str, Any]] = field(default_factory=list)
    queue_index: int = 0
    repeat_mode: str = "off"
    mode: str = "audio"
    current_track: dict[str, Any] | None = None
    position_sec: float = 0.0
    duration_sec: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "queue": self.queue,
            "queue_index": self.queue_index,
            "repeat_mode": self.repeat_mode,
            "mode": self.mode,
            "current_track": self.current_track,
            "position_sec": self.position_sec,
            "duration_sec": self.duration_sec,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "SuspendedMedia":
        return cls(
            queue=list(data.get("queue") or []),
            queue_index=int(data.get("queue_index") or 0),
            repeat_mode=str(data.get("repeat_mode") or "off"),
            mode=str(data.get("mode") or "audio"),
            current_track=data.get("current_track"),
            position_sec=float(data.get("position_sec") or 0.0),
            duration_sec=float(data.get("duration_sec") or 0.0),
        )


@dataclass
class BackgroundTaskRecord:
    id: str
    label: str
    status: str = "running"  # running | done | failed | cancelled
    created_at: float = field(default_factory=time.monotonic)
    finished_at: float | None = None
    result: dict[str, Any] | None = None
    error: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "label": self.label,
            "status": self.status,
            "created_at": self.created_at,
            "finished_at": self.finished_at,
            "result": self.result,
            "error": self.error,
        }


class WorkingMemory:
    """Short-lived per-companion memory surviving page refreshes and WS reconnects."""

    def __init__(
        self,
        *,
        media_ttl_sec: float = DEFAULT_MEDIA_MEMORY_TTL_SEC,
        pending_ttl_sec: float = DEFAULT_PENDING_ACTION_TTL_SEC,
        max_turns: int = 6,
    ) -> None:
        self.media_ttl_sec = media_ttl_sec
        self.pending_ttl_sec = pending_ttl_sec
        self._suspended: dict[str, Any] | None = None
        self._suspended_at = 0.0
        self._pending_action: dict[str, Any] | None = None
        self._pending_at = 0.0
        self._recent_turns: deque[dict[str, Any]] = deque(maxlen=max_turns)
        self._last_reply: str = ""
        self._last_reply_at = 0.0
        self._notifications: deque[dict[str, Any]] = deque(maxlen=10)
        self._queued_turns: list[dict[str, Any]] = []
        self._queued_turns_at = 0.0
        self._queued_ttl_sec = DEFAULT_MEDIA_MEMORY_TTL_SEC
        self.background_tasks: dict[str, BackgroundTaskRecord] = {}
        self._background_ttl_sec = DEFAULT_MEDIA_MEMORY_TTL_SEC
        self._pending_reminder_id: int | None = None
        self._pending_reminder_at = 0.0
        self._last_reminded_ids: list[int] = []
        self._last_reminded_at = 0.0

    # -- suspended media -------------------------------------------------
    def set_suspended_media(self, media: dict[str, Any] | None) -> None:
        if not media or not (media.get("queue") or media.get("current_track")):
            self.clear_suspended_media()
            return
        self._suspended = dict(media)
        self._suspended_at = time.monotonic()

    def get_suspended_media(self) -> dict[str, Any] | None:
        if not self._suspended:
            return None
        if time.monotonic() - self._suspended_at > self.media_ttl_sec:
            self.clear_suspended_media()
            return None
        return dict(self._suspended)

    def clear_suspended_media(self) -> None:
        self._suspended = None
        self._suspended_at = 0.0

    # -- pending background action --------------------------------------
    def set_pending_action(self, action: dict[str, Any] | None) -> None:
        if not action:
            self.clear_pending_action()
            return
        self._pending_action = dict(action)
        self._pending_at = time.monotonic()

    def get_pending_action(self) -> dict[str, Any] | None:
        if not self._pending_action:
            return None
        if time.monotonic() - self._pending_at > self.pending_ttl_sec:
            self.clear_pending_action()
            return None
        return dict(self._pending_action)

    def clear_pending_action(self) -> None:
        self._pending_action = None
        self._pending_at = 0.0

    # -- reminder conversation context ----------------------------------
    def set_pending_reminder(self, reminder_id: int | None) -> None:
        if reminder_id is None:
            self.clear_pending_reminder()
            return
        self._pending_reminder_id = int(reminder_id)
        self._pending_reminder_at = time.monotonic()

    def get_pending_reminder(self) -> int | None:
        if self._pending_reminder_id is None:
            return None
        if time.monotonic() - self._pending_reminder_at > self.pending_ttl_sec:
            self.clear_pending_reminder()
            return None
        return int(self._pending_reminder_id)

    def clear_pending_reminder(self) -> None:
        self._pending_reminder_id = None
        self._pending_reminder_at = 0.0

    def set_last_reminded_reminders(self, reminder_ids: list[int]) -> None:
        self._last_reminded_ids = [int(rid) for rid in reminder_ids]
        self._last_reminded_at = time.monotonic()

    def get_last_reminded_reminder_ids(self) -> list[int]:
        if not self._last_reminded_ids:
            return []
        if time.monotonic() - self._last_reminded_at > self.pending_ttl_sec:
            self._last_reminded_ids = []
            return []
        return list(self._last_reminded_ids)

    # -- dialogue / notifications ---------------------------------------
    def remember_turn(self, transcript: str, reply: str, *, source: str = "") -> None:
        self._recent_turns.append(
            {
                "transcript": transcript,
                "reply": reply,
                "source": source,
                "at": time.monotonic(),
            }
        )
        if reply:
            self._last_reply = reply
            self._last_reply_at = time.monotonic()

    @property
    def recent_turns(self) -> list[dict[str, Any]]:
        cutoff = time.monotonic() - self.media_ttl_sec
        fresh = [dict(item) for item in self._recent_turns if item.get("at", 0.0) >= cutoff]
        if len(fresh) != len(self._recent_turns):
            self._recent_turns = deque(fresh, maxlen=self._recent_turns.maxlen)
        return fresh

    @property
    def last_reply(self) -> str:
        return self._last_reply

    @property
    def last_reply_age_sec(self) -> float:
        if not self._last_reply:
            return float("inf")
        return time.monotonic() - self._last_reply_at

    def add_notification(self, event: dict[str, Any]) -> None:
        entry = dict(event)
        entry.setdefault("at", time.time())
        self._notifications.append(entry)

    def peek_notifications(self) -> list[dict[str, Any]]:
        return [dict(item) for item in self._notifications]

    def pop_notifications(self) -> list[dict[str, Any]]:
        items = [dict(item) for item in self._notifications]
        self._notifications.clear()
        return items

    # -- pending turn queue snapshot ------------------------------------
    def set_pending_turns(self, turns: list[dict[str, Any]]) -> None:
        self._queued_turns = [dict(t) for t in turns]
        self._queued_turns_at = time.monotonic()

    def get_pending_turns(self) -> list[dict[str, Any]]:
        if not self._queued_turns:
            return []
        if time.monotonic() - self._queued_turns_at > self._queued_ttl_sec:
            self._queued_turns = []
            return []
        return [dict(t) for t in self._queued_turns]

    # -- background task lifecycle --------------------------------------
    def prune_background_tasks(self) -> None:
        now = time.monotonic()
        stale: list[str] = []
        for task_id, rec in self.background_tasks.items():
            if rec.status == "running":
                continue
            ref = rec.finished_at or rec.created_at
            if now - ref > self._background_ttl_sec:
                stale.append(task_id)
        for task_id in stale:
            self.background_tasks.pop(task_id, None)

    def to_public_dict(self) -> dict[str, Any]:
        self.prune_background_tasks()
        return {
            "suspended_media": self.get_suspended_media(),
            "pending_action": self.get_pending_action(),
            "recent_turns": self.recent_turns,
            "queued_turns": self.get_pending_turns(),
            "background_tasks": {
                tid: rec.to_dict() for tid, rec in self.background_tasks.items()
            },
            "notifications": self.peek_notifications(),
            "pending_reminder_id": self.get_pending_reminder(),
            "last_reminded_reminder_ids": self.get_last_reminded_reminder_ids(),
        }
