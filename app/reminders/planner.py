"""Deterministic reminder scheduling policy (advance / final / short-interval points)."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta

_TIME_RE = re.compile(r"^(\d{1,2}):(\d{2})$")

ADVANCE_DAYS_LONG = {
    "low": (1,),
    "normal": (2, 1),
    "high": (3, 1),
}
ADVANCE_DAYS_LONG_RARE = {
    "low": (1,),
    "normal": (5, 1),
    "high": (5, 1),
}
ADVANCE_DAYS_SHORT = {
    "low": (1,),
    "normal": (1,),
    "high": (2, 1),
}
MINUTES_BEFORE_DUE = {
    "high": (120, 30),
    "normal": (45,),
    "low": (15,),
}


@dataclass(frozen=True)
class PlannedEvent:
    planned_at: str
    kind: str  # "advance" | "final"


def _naive(dt: datetime) -> datetime:
    return dt.replace(tzinfo=None) if dt.tzinfo is not None else dt


def parse_due_time(value: str) -> time | None:
    raw = (value or "").strip()
    if not raw:
        return None
    match = _TIME_RE.match(raw)
    if not match:
        raise ValueError(f"invalid due_time: {value!r}")
    hour, minute = int(match.group(1)), int(match.group(2))
    if hour > 23 or minute > 59:
        raise ValueError(f"invalid due_time: {value!r}")
    return time(hour, minute)


def due_datetime(due_date: str, due_time: str = "") -> datetime:
    day = date.fromisoformat(due_date)
    clock = parse_due_time(due_time)
    return datetime.combine(day, clock or time(0, 0))


def is_rare_user(
    active_days_7d: int,
    days_since_last: int,
    *,
    max_active_days: int = 2,
    min_days_since_last: int = 3,
) -> bool:
    """Rare-user heuristic: <=2 active days in 7 days, or >=3 days since last adult turn."""
    return int(active_days_7d) <= int(max_active_days) or int(days_since_last) >= int(min_days_since_last)


def plan_reminder_events(
    *,
    now: datetime,
    due_date: str,
    due_time: str = "",
    importance: str = "normal",
    active_days_7d: int = 7,
    days_since_last: int = 0,
    max_active_days: int = 2,
    min_days_since_last: int = 3,
) -> list[PlannedEvent]:
    """Compute future reminder events for a confirmed/active reminder.

    Only events strictly later than ``now`` are returned. The closest event to the
    due moment is marked ``final``; earlier ones are ``advance``.
    """
    level = (importance or "normal").strip().lower()
    if level not in ("low", "normal", "high"):
        level = "normal"
    now_naive = _naive(now)
    due_day = date.fromisoformat(due_date)
    clock = parse_due_time(due_time)
    due_dt = due_datetime(due_date, due_time)
    rare = is_rare_user(
        active_days_7d,
        days_since_last,
        max_active_days=max_active_days,
        min_days_since_last=min_days_since_last,
    )

    planned: list[PlannedEvent] = []
    interval = due_dt - now_naive

    if clock is not None and timedelta(0) < interval <= timedelta(hours=24):
        # Case C: time-specific task within 24 hours.
        minutes_list = MINUTES_BEFORE_DUE[level]
        points: list[str] = []
        for minutes in minutes_list:
            point = due_dt - timedelta(minutes=minutes)
            if point > now_naive:
                points.append(point.strftime("%Y-%m-%dT%H:%M:%S"))
        planned = _finalize(points)
        return planned

    days_until_due = (due_day - now_naive.date()).days
    if days_until_due < 0:
        return []
    if days_until_due >= 4:
        offsets = ADVANCE_DAYS_LONG_RARE[level] if rare else ADVANCE_DAYS_LONG[level]
    else:
        offsets = ADVANCE_DAYS_SHORT[level]

    points = []
    for offset in offsets:
        target_day = due_day - timedelta(days=offset)
        if clock is not None:
            target_dt = datetime.combine(target_day, clock)
            if target_dt > now_naive:
                points.append(target_dt.strftime("%Y-%m-%dT%H:%M:%S"))
        else:
            if target_day > now_naive.date():
                points.append(target_day.isoformat())
    planned = _finalize(points)
    return planned


def _finalize(points: list[str]) -> list[PlannedEvent]:
    unique_sorted = sorted(set(points))
    events: list[PlannedEvent] = []
    for index, point in enumerate(unique_sorted):
        kind = "final" if index == len(unique_sorted) - 1 else "advance"
        events.append(PlannedEvent(planned_at=point, kind=kind))
    return events


class ReminderPlanner:
    """Stateful threshold wrapper around the pure planning policy."""

    def __init__(self, *, max_active_days: int = 2, min_days_since_last: int = 3) -> None:
        self.max_active_days = int(max_active_days)
        self.min_days_since_last = int(min_days_since_last)

    def is_rare_user(self, active_days_7d: int, days_since_last: int) -> bool:
        return is_rare_user(
            active_days_7d,
            days_since_last,
            max_active_days=self.max_active_days,
            min_days_since_last=self.min_days_since_last,
        )

    def plan(
        self,
        *,
        now: datetime,
        due_date: str,
        due_time: str = "",
        importance: str = "normal",
        active_days_7d: int = 7,
        days_since_last: int = 0,
    ) -> list[PlannedEvent]:
        return plan_reminder_events(
            now=now,
            due_date=due_date,
            due_time=due_time,
            importance=importance,
            active_days_7d=active_days_7d,
            days_since_last=days_since_last,
            max_active_days=self.max_active_days,
            min_days_since_last=self.min_days_since_last,
        )
