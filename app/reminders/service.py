"""Reminder application service: validation, confirm/update/snooze/cancel, daily delivery claims."""

from __future__ import annotations

import re
from datetime import date, datetime, time
from typing import Any, Callable

from app.ai.time_context import local_now
from app.config import AppConfig
from app.db.models import Repository
from app.reminders.planner import ReminderPlanner, parse_due_time

_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_VALID_IMPORTANCE = ("low", "normal", "high")


def _naive(dt: datetime) -> datetime:
    return dt.replace(tzinfo=None) if dt.tzinfo is not None else dt


def _time_label(due_time: str) -> str:
    raw = (due_time or "").strip()
    if not raw:
        return ""
    try:
        clock = parse_due_time(raw)
    except ValueError:
        return ""
    assert clock is not None
    if clock.minute:
        return f"{clock.hour}点{clock.minute}分"
    return f"{clock.hour}点"


def _relative_day_label(due_day: date, today: date) -> str:
    delta = (due_day - today).days
    if delta == 0:
        return "今天"
    if delta == 1:
        return "明天"
    if delta == 2:
        return "后天"
    return f"{due_day.month}月{due_day.day}日"


def _absolute_day_label(due_day: date) -> str:
    return f"{due_day.month}月{due_day.day}日"


class ReminderService:
    """Stateless-per-call service backed by SQLite Repository and injectable clock."""

    def __init__(
        self,
        repo: Repository,
        config: AppConfig | None = None,
        *,
        now_fn: Callable[[], datetime] | None = None,
    ) -> None:
        self.repo = repo
        self.config = config
        self.now_fn = now_fn or local_now

    def now(self) -> datetime:
        return self.now_fn()

    # ------------------------------------------------------------------
    # Validation & formatting helpers
    # ------------------------------------------------------------------

    def _planner_thresholds(self) -> dict[str, int]:
        cfg = getattr(self.config, "reminders", None) if self.config is not None else None
        max_active = int(getattr(cfg, "rare_active_days_7d", 2)) if cfg is not None else 2
        min_days = int(getattr(cfg, "rare_days_since_last", 3)) if cfg is not None else 3
        return {"max_active_days": max_active, "min_days_since_last": min_days}

    def _validate_fields(
        self,
        *,
        title: Any,
        due_date: Any,
        due_time: Any,
        importance: Any,
        now: datetime,
        check_past: bool = True,
    ) -> tuple[dict[str, str], dict[str, Any] | None]:
        title_s = str(title or "").strip()
        due_s = str(due_date or "").strip()
        time_s = str(due_time or "").strip()
        imp_s = str(importance or "normal").strip().lower() or "normal"

        missing: list[str] = []
        if not title_s:
            missing.append("title")
        if not due_s:
            missing.append("due_date")
        if missing:
            if missing == ["title"]:
                msg = "要提醒你什么事呢？"
            elif missing == ["due_date"]:
                msg = "要哪一天提醒你呢？"
            else:
                msg = "要提醒你什么事、哪一天呢？"
            return {}, {
                "ok": False,
                "needs_clarification": True,
                "missing_fields": missing,
                "error": "missing_fields",
                "message": msg,
                "speak_text": msg,
            }

        if not _DATE_RE.match(due_s):
            msg = "日期格式不对，请说清楚是哪一天，比如1月15日。"
            return {}, {
                "ok": False,
                "needs_clarification": True,
                "missing_fields": ["due_date"],
                "error": "invalid_date",
                "message": msg,
                "speak_text": msg,
            }
        try:
            due_day = date.fromisoformat(due_s)
        except ValueError:
            msg = "日期格式不对，请说清楚是哪一天，比如1月15日。"
            return {}, {
                "ok": False,
                "needs_clarification": True,
                "missing_fields": ["due_date"],
                "error": "invalid_date",
                "message": msg,
                "speak_text": msg,
            }

        normalized_time = ""
        clock: time | None = None
        if time_s:
            try:
                clock = parse_due_time(time_s)
            except ValueError:
                clock = None
            if clock is None:
                msg = "时间格式不对，请说清楚几点，比如下午三点。"
                return {}, {
                    "ok": False,
                    "needs_clarification": True,
                    "missing_fields": ["due_time"],
                    "error": "invalid_time",
                    "message": msg,
                    "speak_text": msg,
                }
            normalized_time = f"{clock.hour:02d}:{clock.minute:02d}"

        if imp_s not in _VALID_IMPORTANCE:
            msg = "重要程度只能是 low、normal 或 high。"
            return {}, {
                "ok": False,
                "needs_clarification": False,
                "missing_fields": [],
                "error": "invalid_importance",
                "message": msg,
                "speak_text": msg,
            }

        now_naive = _naive(now)
        if check_past:
            if due_day < now_naive.date():
                msg = "这个日期已经过去了，请告诉我一个还没到的日期。"
                return {}, {
                    "ok": False,
                    "needs_clarification": True,
                    "missing_fields": ["due_date"],
                    "error": "past_time",
                    "message": msg,
                    "speak_text": msg,
                }
            if clock is not None:
                due_dt = datetime.combine(due_day, clock)
                if due_dt <= now_naive:
                    msg = "这个时间已经过去了，请说一个还没到的时间。"
                    return {}, {
                        "ok": False,
                        "needs_clarification": True,
                        "missing_fields": ["due_time"],
                        "error": "past_time",
                        "message": msg,
                        "speak_text": msg,
                    }

        return {
            "title": title_s,
            "due_date": due_day.isoformat(),
            "due_time": normalized_time,
            "importance": imp_s,
        }, None

    def format_confirmation_readback(self, reminder: dict[str, Any]) -> str:
        due_day = date.fromisoformat(str(reminder["due_date"]))
        time_part = _time_label(str(reminder.get("due_time") or ""))
        title = str(reminder.get("title") or "").strip()
        loc = str(reminder.get("location") or "").strip()
        loc_part = f"，地点{loc}" if loc else ""
        return f"好的，{_absolute_day_label(due_day)}{time_part}要{title}{loc_part}，对吗？"

    def describe_reminder(self, reminder: dict[str, Any]) -> str:
        due_day = date.fromisoformat(str(reminder["due_date"]))
        time_part = _time_label(str(reminder.get("due_time") or ""))
        return f"{_absolute_day_label(due_day)}{time_part}的{reminder.get('title', '')}"

    def format_reminder_text(
        self,
        reminder: dict[str, Any],
        kind: str = "advance",
        *,
        now: datetime | None = None,
        overdue: bool = False,
    ) -> str:
        now_dt = _naive(now or self.now())
        today = now_dt.date()
        due_day = date.fromisoformat(str(reminder["due_date"]))
        due_time = str(reminder.get("due_time") or "").strip()
        title = str(reminder.get("title") or "").strip()
        loc = str(reminder.get("location") or "").strip()
        time_part = _time_label(due_time)
        loc_part = f"（地点：{loc}）" if loc else ""

        if kind == "snooze":
            abs_label = _absolute_day_label(due_day)
            due_dt = datetime.combine(due_day, parse_due_time(due_time) or time(0, 0))
            if overdue or due_day < today or (due_time and now_dt > due_dt):
                return f"提醒一下，{abs_label}{time_part}的{title}还没完成哦。{loc_part}"
            return f"提醒一下：{abs_label}{time_part}要{title}。{loc_part}"

        if overdue:
            abs_label = _absolute_day_label(due_day)
            return f"提醒一下，{abs_label}{time_part}的{title}已经过了哦。{loc_part}"

        label = _relative_day_label(due_day, today)
        return f"提醒一下：{label}{time_part}要{title}。{loc_part}"

    def format_claims_text(self, claims: list[dict[str, Any]], *, now: datetime | None = None) -> str:
        return "".join(str(c.get("text") or "") for c in claims if c.get("text"))

    # ------------------------------------------------------------------
    # CRUD / lifecycle
    # ------------------------------------------------------------------

    async def _enrich(self, reminder: dict[str, Any]) -> dict[str, Any]:
        item = dict(reminder)
        events = await self.repo.list_reminder_events(int(reminder["id"]))
        item["events"] = events
        pending = [e for e in events if e.get("status") == "pending"]
        item["next_remind_at"] = min((str(e["planned_at"]) for e in pending), default="")
        return item

    async def get_reminder_detail(self, reminder_id: Any) -> dict[str, Any] | None:
        try:
            rid = int(reminder_id)
        except (TypeError, ValueError):
            return None
        reminder = await self.repo.get_reminder(rid)
        if reminder is None:
            return None
        return await self._enrich(reminder)

    async def list_reminders(
        self,
        *,
        status: str | list[str] | None = None,
        date_filter: str | None = None,
        date: str | None = None,
    ) -> list[dict[str, Any]]:
        effective_date = date_filter if date_filter is not None else date
        reminders = await self.repo.list_reminders(status=status, date=effective_date)
        return [await self._enrich(r) for r in reminders]

    async def get_pending_reminder(self, reminder_id: Any = None) -> dict[str, Any] | None:
        if reminder_id is not None:
            return await self.get_reminder_detail(reminder_id)
        pending = await self.repo.get_latest_pending_reminder()
        if pending is None:
            return None
        return await self._enrich(pending)

    async def create_reminder(
        self,
        *,
        title: Any = "",
        due_date: Any = "",
        due_time: Any = "",
        location: Any = "",
        notes: Any = "",
        importance: Any = "normal",
        source: str = "voice",
        activate: bool = False,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        now_dt = now or self.now()
        cleaned, error = self._validate_fields(
            title=title,
            due_date=due_date,
            due_time=due_time,
            importance=importance,
            now=now_dt,
        )
        if error is not None:
            return error

        reminder = await self.repo.create_reminder(
            title=cleaned["title"],
            due_date=cleaned["due_date"],
            due_time=cleaned["due_time"],
            location=str(location or ""),
            notes=str(notes or ""),
            importance=cleaned["importance"],
            status="active" if activate else "pending_confirmation",
            source=source if source in ("voice", "web") else "voice",
        )
        if activate:
            await self._replace_pending_events(reminder, now_dt)
            reminder = await self.repo.get_reminder(int(reminder["id"])) or reminder
        detail = await self._enrich(reminder)
        if activate:
            speak_text = f"已创建提醒：{self.describe_reminder(reminder)}。"
            needs_confirmation = False
        else:
            speak_text = self.format_confirmation_readback(reminder)
            needs_confirmation = True
        return {
            "ok": True,
            "reminder": detail,
            "reminder_id": int(reminder["id"]),
            "status": reminder["status"],
            "needs_confirmation": needs_confirmation,
            "missing_fields": [],
            "events": detail.get("events", []),
            "speak_text": speak_text,
        }

    async def _replace_pending_events(
        self,
        reminder: dict[str, Any],
        now: datetime,
    ) -> list[dict[str, Any]]:
        reminder_id = int(reminder["id"])
        await self.repo.cancel_pending_reminder_events(reminder_id)
        activity = await self.repo.get_adult_activity(now)
        thresholds = self._planner_thresholds()
        planner = ReminderPlanner(**thresholds)
        planned = planner.plan(
            now=now,
            due_date=str(reminder["due_date"]),
            due_time=str(reminder.get("due_time") or ""),
            importance=str(reminder.get("importance") or "normal"),
            active_days_7d=int(activity.get("active_days_7d") or 0),
            days_since_last=int(activity.get("days_since_last") or 0),
        )
        if not planned:
            return []
        return await self.repo.create_reminder_events(
            reminder_id,
            [{"planned_at": p.planned_at, "kind": p.kind} for p in planned],
        )

    async def confirm_reminder(
        self,
        reminder_id: Any,
        *,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        now_dt = now or self.now()
        try:
            rid = int(reminder_id)
        except (TypeError, ValueError):
            return {"ok": False, "error": "not_found", "message": "没有找到这条提醒。"}
        reminder = await self.repo.get_reminder(rid)
        if reminder is None:
            return {"ok": False, "error": "not_found", "message": "没有找到这条提醒。"}
        if reminder["status"] in ("completed", "cancelled"):
            return {
                "ok": False,
                "error": "invalid_status",
                "message": "这条提醒已经完成或取消了，不能再确认。",
            }
        if reminder["status"] != "active":
            updated = await self.repo.update_reminder(rid, {"status": "active"})
            reminder = updated or reminder
        await self._replace_pending_events(reminder, now_dt)
        detail = await self.get_reminder_detail(rid)
        assert detail is not None
        return {
            "ok": True,
            "reminder": detail,
            "events": detail.get("events", []),
            "planned_events": [e for e in detail.get("events", []) if e.get("status") == "pending"],
            "speak_text": f"好的，记下了：{self.describe_reminder(detail)}。",
        }

    async def update_reminder(
        self,
        reminder_id: Any,
        *,
        title: Any = None,
        due_date: Any = None,
        due_time: Any = None,
        location: Any = None,
        notes: Any = None,
        importance: Any = None,
        status: Any = None,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        now_dt = now or self.now()
        try:
            rid = int(reminder_id)
        except (TypeError, ValueError):
            return {"ok": False, "error": "not_found", "message": "没有找到这条提醒。"}
        existing = await self.repo.get_reminder(rid)
        if existing is None:
            return {"ok": False, "error": "not_found", "message": "没有找到这条提醒。"}
        if existing["status"] == "completed" and any(
            v is not None for v in (title, due_date, due_time, location, notes, importance, status)
        ):
            return {
                "ok": False,
                "error": "invalid_status",
                "message": "这条提醒已经完成，不能再修改。",
            }

        target_status = existing["status"]
        if status is not None:
            status_s = str(status).strip().lower()
            if status_s not in ("active", "cancelled"):
                return {
                    "ok": False,
                    "error": "invalid_status",
                    "message": "提醒状态只能设置为 active（启用）或 cancelled（暂停）。",
                }
            if existing["status"] == "completed":
                return {
                    "ok": False,
                    "error": "invalid_status",
                    "message": "已完成的提醒不能再启用或暂停。",
                }
            target_status = status_s

        candidate_title = title if title is not None else existing["title"]
        candidate_due_date = due_date if due_date is not None else existing["due_date"]
        candidate_due_time = due_time if due_time is not None else existing.get("due_time", "")
        candidate_importance = importance if importance is not None else existing["importance"]
        due_changed = due_date is not None or due_time is not None
        should_validate_schedule = due_changed or title is not None or importance is not None
        if should_validate_schedule:
            cleaned, error = self._validate_fields(
                title=candidate_title,
                due_date=candidate_due_date,
                due_time=candidate_due_time,
                importance=candidate_importance,
                now=now_dt,
                check_past=due_changed,
            )
            if error is not None:
                if error.get("error") == "invalid_importance":
                    error["error"] = "invalid_importance"
                return error
        else:
            cleaned = {}

        updates: dict[str, Any] = {}
        if title is not None:
            updates["title"] = cleaned["title"]
        if due_date is not None:
            updates["due_date"] = cleaned["due_date"]
        if due_time is not None:
            updates["due_time"] = cleaned["due_time"]
        if importance is not None:
            updates["importance"] = cleaned["importance"]
        if location is not None:
            updates["location"] = str(location).strip()
        if notes is not None:
            updates["notes"] = str(notes).strip()
        if status is not None:
            updates["status"] = target_status

        if not updates:
            detail = await self._enrich(existing)
            return {"ok": True, "reminder": detail, "events": detail.get("events", []), "speak_text": ""}

        updated = await self.repo.update_reminder(rid, updates)
        if updated is None:
            return {"ok": False, "error": "not_found", "message": "没有找到这条提醒。"}

        schedule_changed = due_changed or importance is not None or status is not None
        if updated["status"] == "active":
            if schedule_changed:
                await self._replace_pending_events(updated, now_dt)
            elif not await self.repo.list_reminder_events(rid, status="pending"):
                # An active reminder that lost its plan (e.g. legacy row) gets a fresh schedule.
                await self._replace_pending_events(updated, now_dt)
        elif updated["status"] == "cancelled":
            await self.repo.cancel_pending_reminder_events(rid)

        detail = await self.get_reminder_detail(rid)
        assert detail is not None
        return {
            "ok": True,
            "reminder": detail,
            "events": detail.get("events", []),
            "planned_events": [e for e in detail.get("events", []) if e.get("status") == "pending"],
            "speak_text": f"好的，提醒已更新：{self.describe_reminder(detail)}。",
        }

    async def cancel_reminder(self, reminder_id: Any) -> dict[str, Any]:
        try:
            rid = int(reminder_id)
        except (TypeError, ValueError):
            return {"ok": False, "error": "not_found", "message": "没有找到这条提醒。"}
        reminder = await self.repo.get_reminder(rid)
        if reminder is None:
            return {"ok": False, "error": "not_found", "message": "没有找到这条提醒。"}
        if reminder["status"] == "completed":
            return {
                "ok": False,
                "error": "invalid_status",
                "message": "这条提醒已经完成了，不能再取消。",
            }
        await self.repo.update_reminder(rid, {"status": "cancelled"})
        await self.repo.cancel_pending_reminder_events(rid)
        detail = await self.get_reminder_detail(rid)
        assert detail is not None
        return {
            "ok": True,
            "reminder": detail,
            "events": detail.get("events", []),
            "speak_text": "好的，这条提醒已经取消了。",
        }

    async def complete_reminder(
        self,
        reminder_id: Any,
        *,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        now_dt = now or self.now()
        try:
            rid = int(reminder_id)
        except (TypeError, ValueError):
            return {"ok": False, "error": "not_found", "message": "没有找到这条提醒。"}
        reminder = await self.repo.get_reminder(rid)
        if reminder is None:
            return {"ok": False, "error": "not_found", "message": "没有找到这条提醒。"}
        if reminder["status"] == "cancelled":
            return {
                "ok": False,
                "error": "invalid_status",
                "message": "这条提醒已经取消了，不能标记完成。",
            }
        if reminder["status"] != "completed":
            await self.repo.complete_reminder(
                rid,
                completed_at=_naive(now_dt).strftime("%Y-%m-%dT%H:%M:%S"),
            )
        detail = await self.get_reminder_detail(rid)
        assert detail is not None
        return {
            "ok": True,
            "reminder": detail,
            "events": detail.get("events", []),
            "speak_text": "好的，这件事已经完成了，后面不再提醒。",
        }

    async def delete_reminder(self, reminder_id: Any) -> dict[str, Any]:
        try:
            rid = int(reminder_id)
        except (TypeError, ValueError):
            return {"ok": False, "error": "not_found", "message": "没有找到这条提醒。"}
        reminder = await self.repo.get_reminder(rid)
        if reminder is None:
            return {"ok": False, "error": "not_found", "message": "没有找到这条提醒。"}
        deleted = await self.repo.delete_reminder(rid)
        if not deleted:
            return {"ok": False, "error": "not_found", "message": "没有找到这条提醒。"}
        return {"ok": True, "deleted": True, "id": rid, "speak_text": "好的，提醒已删除。"}

    @staticmethod
    def parse_snooze_until(value: Any) -> datetime | None:
        raw = str(value or "").strip()
        if not raw:
            return None
        normalized = raw.replace("/", "-")
        for fmt in (
            "%Y-%m-%dT%H:%M:%S",
            "%Y-%m-%dT%H:%M",
            "%Y-%m-%d %H:%M:%S",
            "%Y-%m-%d %H:%M",
            "%Y-%m-%d",
        ):
            try:
                parsed = datetime.strptime(normalized, fmt)
            except ValueError:
                continue
            if fmt == "%Y-%m-%d":
                parsed = datetime.combine(parsed.date(), time(9, 0))
            return parsed
        try:
            parsed = datetime.fromisoformat(normalized)
        except ValueError:
            return None
        return _naive(parsed)

    async def snooze_reminder(
        self,
        reminder_id: Any,
        until: Any,
        *,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        now_dt = now or self.now()
        try:
            rid = int(reminder_id)
        except (TypeError, ValueError):
            return {"ok": False, "error": "not_found", "message": "没有找到这条提醒。"}
        reminder = await self.repo.get_reminder(rid)
        if reminder is None:
            return {"ok": False, "error": "not_found", "message": "没有找到这条提醒。"}
        if reminder["status"] not in ("active",):
            return {
                "ok": False,
                "error": "invalid_status",
                "message": "只有进行中的提醒才能推迟。",
            }
        until_dt = self.parse_snooze_until(until)
        if until_dt is None:
            msg = "推迟时间格式不对，请说清楚什么时候再提醒你。"
            return {
                "ok": False,
                "error": "invalid_time",
                "message": msg,
                "needs_clarification": True,
                "speak_text": msg,
            }
        if until_dt <= _naive(now_dt):
            msg = "推迟的时间已经过去了，请说一个还没到的时间。"
            return {
                "ok": False,
                "error": "past_time",
                "message": msg,
                "needs_clarification": True,
                "speak_text": msg,
            }
        await self.repo.cancel_pending_reminder_events(rid)
        await self.repo.create_reminder_events(
            rid,
            [
                {
                    "planned_at": until_dt.strftime("%Y-%m-%dT%H:%M:%S"),
                    "kind": "snooze",
                    "status": "pending",
                }
            ],
        )
        detail = await self.get_reminder_detail(rid)
        assert detail is not None
        label = _relative_day_label(until_dt.date(), _naive(now_dt).date())
        time_part = f"{until_dt.hour}点" + (f"{until_dt.minute}分" if until_dt.minute else "")
        return {
            "ok": True,
            "reminder": detail,
            "events": detail.get("events", []),
            "planned_events": [e for e in detail.get("events", []) if e.get("status") == "pending"],
            "speak_text": f"好的，{label}{time_part}再提醒你{detail.get('title', '')}。",
        }

    # ------------------------------------------------------------------
    # Daily adult-turn delivery
    # ------------------------------------------------------------------

    @staticmethod
    def _planned_is_due(planned_at: str, now_naive: datetime, today_date: date) -> bool:
        raw = str(planned_at or "").strip()
        if not raw:
            return False
        if len(raw) == 10:
            try:
                planned_day = date.fromisoformat(raw)
            except ValueError:
                return False
            return planned_day <= today_date
        try:
            planned_dt = datetime.fromisoformat(raw)
        except ValueError:
            return False
        if planned_dt.tzinfo is not None:
            planned_dt = planned_dt.replace(tzinfo=None)
        return planned_dt <= now_naive

    @staticmethod
    def _due_arrived(reminder: dict[str, Any], now_naive: datetime, today_date: date) -> bool:
        due_day = date.fromisoformat(str(reminder["due_date"]))
        due_time = str(reminder.get("due_time") or "").strip()
        if due_time:
            due_dt = datetime.combine(due_day, parse_due_time(due_time) or time(0, 0))
            return now_naive >= due_dt
        return today_date >= due_day

    @staticmethod
    def _is_overdue(reminder: dict[str, Any], now_naive: datetime, today_date: date) -> bool:
        due_day = date.fromisoformat(str(reminder["due_date"]))
        if due_day < today_date:
            return True
        due_time = str(reminder.get("due_time") or "").strip()
        if due_time:
            due_dt = datetime.combine(due_day, parse_due_time(due_time) or time(0, 0))
            return now_naive > due_dt
        return False

    async def claim_due_reminders_for_adult_turn(
        self,
        *,
        now: datetime | None = None,
        today_key: str | None = None,
    ) -> list[dict[str, Any]]:
        """Return reminders to announce on an adult turn and mark their events as sent.

        Same reminder is delivered at most once per calendar day unless an explicit
        snooze event became due. Missed advance/final events collapse into a single
        due-day/overdue fallback announcement.
        """
        now_dt = now or self.now()
        now_naive = _naive(now_dt)
        today_str = today_key or now_dt.strftime("%Y-%m-%d")
        today_date = date.fromisoformat(today_str)
        reminders = await self.repo.list_reminders(status="active")
        claims: list[dict[str, Any]] = []
        stamp = now_naive.strftime("%Y-%m-%dT%H:%M:%S")

        for reminder in reminders:
            rid = int(reminder["id"])
            events = await self.repo.list_reminder_events(rid)
            sent_today = any(
                e.get("status") == "sent" and str(e.get("sent_at") or "")[:10] == today_str
                for e in events
            ) or any(
                e.get("status") == "acknowledged" and str(e.get("sent_at") or "")[:10] == today_str
                for e in events
            )
            sent_any = any(
                e.get("status") in ("sent", "acknowledged") or str(e.get("sent_at") or "")
                for e in events
            )
            pending = [e for e in events if e.get("status") == "pending"]

            snooze_due = [
                e
                for e in pending
                if e.get("kind") == "snooze"
                and self._planned_is_due(str(e.get("planned_at") or ""), now_naive, today_date)
            ]
            if snooze_due:
                for event in snooze_due:
                    await self.repo.mark_reminder_event_sent(int(event["id"]), sent_at=stamp)
                overdue = self._is_overdue(reminder, now_naive, today_date)
                claims.append(
                    {
                        "reminder": reminder,
                        "kind": "snooze",
                        "event_ids": [int(e["id"]) for e in snooze_due],
                        "created_event": False,
                        "text": self.format_reminder_text(
                            reminder, "snooze", now=now_dt, overdue=overdue
                        ),
                    }
                )
                continue

            if sent_today:
                continue

            due_arrived = self._due_arrived(reminder, now_naive, today_date)
            if due_arrived:
                overdue = self._is_overdue(reminder, now_naive, today_date)
                has_due_time = bool(str(reminder.get("due_time") or "").strip())
                if sent_any and not has_due_time and today_date == date.fromisoformat(
                    str(reminder["due_date"])
                ):
                    # Already announced earlier; never add a third due-day announcement.
                    await self.repo.cancel_pending_reminder_events(rid)
                    continue
                await self.repo.cancel_pending_reminder_events(rid)
                created = await self.repo.create_reminder_events(
                    rid,
                    [{"planned_at": stamp, "kind": "due_fallback", "status": "pending"}],
                )
                event = created[0]
                await self.repo.mark_reminder_event_sent(int(event["id"]), sent_at=stamp)
                claims.append(
                    {
                        "reminder": reminder,
                        "kind": "due_fallback",
                        "event_ids": [int(event["id"])],
                        "created_event": True,
                        "text": self.format_reminder_text(
                            reminder, "due_fallback", now=now_dt, overdue=overdue
                        ),
                    }
                )
                continue

            pending_due = [
                e
                for e in pending
                if self._planned_is_due(str(e.get("planned_at") or ""), now_naive, today_date)
            ]
            if not pending_due:
                continue
            kind = "final" if any(e.get("kind") == "final" for e in pending_due) else "advance"
            for event in pending_due:
                await self.repo.mark_reminder_event_sent(int(event["id"]), sent_at=stamp)
            overdue = self._is_overdue(reminder, now_naive, today_date)
            claims.append(
                {
                    "reminder": reminder,
                    "kind": kind,
                    "event_ids": [int(e["id"]) for e in pending_due],
                    "created_event": False,
                    "text": self.format_reminder_text(
                        reminder, kind, now=now_dt, overdue=overdue
                    ),
                }
            )
        return claims

    async def rollback_reminder_claims(self, claims: list[dict[str, Any]]) -> None:
        """Revert sent markers when an announcement failed or was cancelled before completion."""
        for claim in claims or []:
            for event_id in claim.get("event_ids") or []:
                try:
                    await self.repo.revert_reminder_event_to_pending(int(event_id))
                except (TypeError, ValueError):
                    continue

    async def acknowledge_reminder_event(self, event_id: int, *, now: datetime | None = None) -> dict[str, Any] | None:
        stamp = _naive(now or self.now()).strftime("%Y-%m-%dT%H:%M:%S")
        return await self.repo.mark_reminder_event_acknowledged(int(event_id), acknowledged_at=stamp)
