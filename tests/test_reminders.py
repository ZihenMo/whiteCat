"""Reminder feature tests: schema, repository, planner, service, daily claims, LLM tools, API, UI."""

# ruff: noqa: E402

from __future__ import annotations

import asyncio
import sqlite3
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

import numpy as np
import pytest
from fastapi.testclient import TestClient

from app.ai.llm import LLMResponse, ToolInvocation
from app.ai.speaker_age import SpeakerProfile
from app.audio.player import AudioPlayer, NullAudioSink
from app.audio.state_machine import InteractionStateMachine
from app.config import AppConfig
from app.db.database import init_database
from app.db.models import Repository
from app.main import create_app
from app.media.fetcher import BilibiliFetcher
from app.media.library import MediaLibrary
from app.reminders.planner import is_rare_user, plan_reminder_events
from app.reminders.service import ReminderService

FIXED_NOW = datetime(2027, 1, 1, 10, 0, 0)


class _StubTTS:
    name = "stub"
    is_ready = True
    detail = "stub"

    def __init__(self) -> None:
        self.spoken: list[str] = []

    async def synthesize(self, text: str, *, speed: float | None = None, poetic: bool = False):
        self.spoken.append(text)
        return np.zeros(1600, dtype=np.float32), 16000


class _StubASR:
    is_ready = True
    detail = "stub"

    async def transcribe(self, pcm: np.ndarray, sample_rate: int = 16000) -> str:
        return ""


class _EchoLLM:
    def __init__(self, reply: str = "好的，我记住了。") -> None:
        self.reply = reply
        self.calls: list[str] = []

    async def chat_with_tools(self, user_text: str, **kwargs) -> LLMResponse:
        self.calls.append(user_text)
        return LLMResponse(reply_text=self.reply)


async def _make_repo(tmp_path: Path) -> tuple[AppConfig, Repository]:
    cfg = AppConfig()
    cfg.media.data_dir = str(tmp_path)
    cfg.ensure_directories()
    await init_database(cfg.db_path, seed_poems=False)
    return cfg, Repository(cfg.db_path)


def _service(repo: Repository, cfg: AppConfig, now_box: list[datetime]) -> ReminderService:
    return ReminderService(repo, cfg, now_fn=lambda: now_box[0])


async def _seed_adult_activity(repo: Repository, days: list[str]) -> None:
    for day in days:
        await repo.log_dialogue(
            source="ptt:adult",
            speaker_kind="adult",
            transcript="今天怎么样",
            route="llm",
            reply_text="挺好的。",
            created_at=f"{day} 09:00:00",
        )


async def _make_state_machine(
    tmp_path: Path,
    *,
    now_box: list[datetime],
    llm=None,
) -> tuple[InteractionStateMachine, Repository, _StubTTS]:
    cfg, repo = await _make_repo(tmp_path)
    tts = _StubTTS()
    sm = InteractionStateMachine(
        config=cfg,
        repo=repo,
        library=MediaLibrary(cfg, repo),
        fetcher=BilibiliFetcher(cfg, repo),
        player=AudioPlayer(cfg, sink=NullAudioSink()),
        asr=_StubASR(),  # type: ignore[arg-type]
        tts=tts,  # type: ignore[arg-type]
        llm=llm or _EchoLLM(),  # type: ignore[arg-type]
    )
    sm.reminders = _service(repo, cfg, now_box)
    return sm, repo, tts


def _tc(call_id: str, name: str, args: dict):
    from types import SimpleNamespace

    return SimpleNamespace(
        id=call_id,
        type="function",
        function=SimpleNamespace(name=name, arguments=__import__("json").dumps(args, ensure_ascii=False)),
    )


# ----------------------------------------------------------------------
# AC-1 Data layer
# ----------------------------------------------------------------------


@pytest.mark.asyncio
async def test_init_database_creates_reminder_tables_and_preserves_legacy_tables(tmp_path: Path):
    cfg = AppConfig()
    cfg.media.data_dir = str(tmp_path)
    cfg.db_path.parent.mkdir(parents=True, exist_ok=True)
    legacy = sqlite3.connect(cfg.db_path)
    legacy.execute("CREATE TABLE legacy_marker (id INTEGER PRIMARY KEY, note TEXT)")
    legacy.execute("INSERT INTO legacy_marker (note) VALUES ('keep-me')")
    legacy.commit()
    legacy.close()

    await init_database(cfg.db_path, seed_poems=False)

    conn = sqlite3.connect(cfg.db_path)
    tables = {
        row[0]
        for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
    }
    assert {"reminders", "reminder_events", "tracks", "dialogue_logs"} <= tables
    assert conn.execute("SELECT note FROM legacy_marker").fetchone()[0] == "keep-me"
    reminder_cols = {row[1] for row in conn.execute("PRAGMA table_info(reminders)").fetchall()}
    event_cols = {row[1] for row in conn.execute("PRAGMA table_info(reminder_events)").fetchall()}
    conn.close()
    assert {
        "id",
        "title",
        "location",
        "notes",
        "due_date",
        "due_time",
        "importance",
        "status",
        "source",
        "created_at",
        "updated_at",
        "completed_at",
    } <= reminder_cols
    assert {
        "id",
        "reminder_id",
        "planned_at",
        "kind",
        "status",
        "sent_at",
        "acknowledged_at",
    } <= event_cols


@pytest.mark.asyncio
async def test_repository_reminder_crud_events_and_adult_activity(tmp_path: Path):
    cfg, repo = await _make_repo(tmp_path)

    created = await repo.create_reminder(
        title="洗车",
        due_date="2027-01-15",
        location="小区门口",
        notes="带上水桶",
        importance="high",
        status="pending_confirmation",
        source="voice",
    )
    assert created["id"] > 0
    assert created["title"] == "洗车"
    assert created["status"] == "pending_confirmation"
    assert created["importance"] == "high"

    fetched = await repo.get_reminder(created["id"])
    assert fetched is not None and fetched["location"] == "小区门口"

    updated = await repo.update_reminder(created["id"], {"title": "洗车打蜡", "status": "active"})
    assert updated is not None
    assert updated["title"] == "洗车打蜡"
    assert updated["status"] == "active"

    events = await repo.create_reminder_events(
        created["id"],
        [
            {"planned_at": "2027-01-13", "kind": "advance"},
            {"planned_at": "2027-01-14", "kind": "final"},
        ],
    )
    assert [e["kind"] for e in events] == ["advance", "final"]
    assert [e["status"] for e in events] == ["pending", "pending"]

    sent = await repo.mark_reminder_event_sent(events[0]["id"], sent_at="2027-01-13T09:00:00")
    assert sent is not None and sent["status"] == "sent" and sent["sent_at"] == "2027-01-13T09:00:00"
    acked = await repo.mark_reminder_event_acknowledged(events[0]["id"], acknowledged_at="2027-01-13T09:05:00")
    assert acked is not None and acked["status"] == "acknowledged"

    cancelled_count = await repo.cancel_pending_reminder_events(created["id"])
    assert cancelled_count == 1
    listed = await repo.list_reminder_events(created["id"])
    assert listed[1]["status"] == "cancelled"
    pending = await repo.list_reminder_events(created["id"], status="pending")
    assert pending == []

    active_only = await repo.list_reminders(status="active")
    assert [r["id"] for r in active_only] == [created["id"]]
    by_date = await repo.list_reminders(date="2027-01-15")
    assert len(by_date) == 1
    by_other_date = await repo.list_reminders(date="2027-01-16")
    assert by_other_date == []

    completed = await repo.complete_reminder(created["id"], completed_at="2027-01-15T10:00:00")
    assert completed is not None
    assert completed["status"] == "completed"
    assert completed["completed_at"] == "2027-01-15T10:00:00"

    assert await repo.delete_reminder(created["id"]) is True
    assert await repo.get_reminder(created["id"]) is None
    assert await repo.list_reminder_events(created["id"]) == []
    assert await repo.delete_reminder(created["id"]) is False

    await _seed_adult_activity(repo, ["2027-01-10", "2027-01-14"])
    await repo.log_dialogue(
        source="ptt:toddler",
        speaker_kind="toddler",
        transcript="鹅鹅鹅",
        route="llm",
        reply_text="真棒",
        created_at="2027-01-15 08:00:00",
    )
    activity = await repo.get_adult_activity(datetime(2027, 1, 15, 12, 0))
    assert activity["active_days_7d"] == 2
    assert activity["days_since_last"] == 1
    assert activity["last_adult_date"] == "2027-01-14"

    empty_cfg = AppConfig()
    empty_cfg.media.data_dir = str(tmp_path / "empty")
    empty_cfg.ensure_directories()
    await init_database(empty_cfg.db_path, seed_poems=False)
    empty_activity = await Repository(empty_cfg.db_path).get_adult_activity(datetime(2027, 1, 15))
    assert empty_activity["days_since_last"] == 999
    assert empty_activity["active_days_7d"] == 0


# ----------------------------------------------------------------------
# AC-3 Planner
# ----------------------------------------------------------------------


def test_planner_long_lead_normal_and_rare_users():
    normal = plan_reminder_events(
        now=FIXED_NOW,
        due_date="2027-01-15",
        importance="normal",
        active_days_7d=5,
        days_since_last=0,
    )
    assert [(e.planned_at, e.kind) for e in normal] == [
        ("2027-01-13", "advance"),
        ("2027-01-14", "final"),
    ]

    rare_by_days = plan_reminder_events(
        now=FIXED_NOW,
        due_date="2027-01-15",
        importance="normal",
        active_days_7d=2,
        days_since_last=0,
    )
    assert [(e.planned_at, e.kind) for e in rare_by_days] == [
        ("2027-01-10", "advance"),
        ("2027-01-14", "final"),
    ]
    rare_by_gap = plan_reminder_events(
        now=FIXED_NOW,
        due_date="2027-01-15",
        importance="normal",
        active_days_7d=7,
        days_since_last=3,
    )
    assert [e.planned_at for e in rare_by_gap] == ["2027-01-10", "2027-01-14"]

    high_normal = plan_reminder_events(
        now=FIXED_NOW,
        due_date="2027-01-15",
        importance="high",
        active_days_7d=5,
        days_since_last=0,
    )
    assert [e.planned_at for e in high_normal] == ["2027-01-12", "2027-01-14"]
    high_rare = plan_reminder_events(
        now=FIXED_NOW,
        due_date="2027-01-15",
        importance="high",
        active_days_7d=1,
        days_since_last=0,
    )
    assert [e.planned_at for e in high_rare] == ["2027-01-10", "2027-01-14"]
    low = plan_reminder_events(
        now=FIXED_NOW,
        due_date="2027-01-15",
        importance="low",
        active_days_7d=5,
        days_since_last=0,
    )
    assert [(e.planned_at, e.kind) for e in low] == [("2027-01-14", "final")]

    assert is_rare_user(2, 0) is True
    assert is_rare_user(3, 0) is False
    assert is_rare_user(3, 3) is True

    # Only future events retained and deduplicated.
    near_day = plan_reminder_events(
        now=datetime(2027, 1, 13, 18, 0),
        due_date="2027-01-15",
        importance="high",
        active_days_7d=5,
        days_since_last=0,
    )
    assert [e.planned_at for e in near_day] == ["2027-01-14"]
    assert near_day[0].kind == "final"


def test_planner_short_interval_time_tasks_only_future_points():
    now = datetime(2027, 1, 1, 10, 0, 0)
    due_time = "15:00"

    high = plan_reminder_events(
        now=now, due_date="2027-01-01", due_time=due_time, importance="high"
    )
    assert [(e.planned_at, e.kind) for e in high] == [
        ("2027-01-01T13:00:00", "advance"),
        ("2027-01-01T14:30:00", "final"),
    ]
    normal = plan_reminder_events(
        now=now, due_date="2027-01-01", due_time=due_time, importance="normal"
    )
    assert [(e.planned_at, e.kind) for e in normal] == [("2027-01-01T14:15:00", "final")]
    low = plan_reminder_events(
        now=now, due_date="2027-01-01", due_time=due_time, importance="low"
    )
    assert [(e.planned_at, e.kind) for e in low] == [("2027-01-01T14:45:00", "final")]

    # Past short-interval points are dropped (due/overdue fallback handles them later).
    assert plan_reminder_events(
        now=datetime(2027, 1, 1, 14, 40, 0),
        due_date="2027-01-01",
        due_time=due_time,
        importance="high",
    ) == []
    assert plan_reminder_events(
        now=datetime(2027, 1, 1, 14, 20, 0),
        due_date="2027-01-01",
        due_time=due_time,
        importance="normal",
    ) == []
    assert plan_reminder_events(
        now=datetime(2027, 1, 1, 14, 50, 0),
        due_date="2027-01-01",
        due_time=due_time,
        importance="low",
    ) == []

    # All-day reminders never generate minute-level points.
    all_day = plan_reminder_events(
        now=datetime(2027, 1, 1, 8, 0, 0),
        due_date="2027-01-02",
        due_time="",
        importance="high",
    )
    assert all(e.planned_at == "2027-01-02" for e in all_day) or all_day == []


# ----------------------------------------------------------------------
# AC-2 Service create/confirm/update/cancel
# ----------------------------------------------------------------------


@pytest.mark.asyncio
async def test_service_create_validation_readback_and_confirmation_flow(tmp_path: Path):
    cfg, repo = await _make_repo(tmp_path)
    now_box = [FIXED_NOW]
    service = _service(repo, cfg, now_box)

    missing_title = await service.create_reminder(title="", due_date="2027-01-15")
    assert missing_title["ok"] is False
    assert missing_title["needs_clarification"] is True
    assert missing_title["missing_fields"] == ["title"]
    assert "什么事" in missing_title["speak_text"]

    missing_date = await service.create_reminder(title="洗车", due_date="")
    assert missing_date["missing_fields"] == ["due_date"]
    assert "哪一天" in missing_date["message"]

    invalid_date = await service.create_reminder(title="洗车", due_date="15号")
    assert invalid_date["ok"] is False and invalid_date["missing_fields"] == ["due_date"]
    invalid_time = await service.create_reminder(title="洗车", due_date="2027-01-15", due_time="25:99")
    assert invalid_time["missing_fields"] == ["due_time"]
    invalid_imp = await service.create_reminder(
        title="洗车", due_date="2027-01-15", importance="urgent"
    )
    assert invalid_imp["ok"] is False and "重要程度" in invalid_imp["message"]

    past_date = await service.create_reminder(title="洗车", due_date="2026-12-31")
    assert past_date["ok"] is False and past_date["error"] == "past_time"
    now_box[0] = datetime(2027, 1, 15, 10, 0)
    past_time = await service.create_reminder(
        title="洗车", due_date="2027-01-15", due_time="09:00"
    )
    assert past_time["ok"] is False and past_time["error"] == "past_time"
    now_box[0] = FIXED_NOW

    assert await repo.list_reminders() == []

    created = await service.create_reminder(
        title="洗车",
        due_date="2027-01-15",
        importance="normal",
        source="voice",
    )
    assert created["ok"] is True
    assert created["needs_confirmation"] is True
    reminder = created["reminder"]
    assert reminder["status"] == "pending_confirmation"
    assert reminder["location"] == ""
    assert reminder["events"] == []
    assert "1月15日" in created["speak_text"]
    assert "洗车" in created["speak_text"]
    assert "对吗" in created["speak_text"]

    with_location = await service.create_reminder(
        title="交水费",
        due_date="2027-01-20",
        due_time="09:30",
        location="物业大厅",
    )
    assert with_location["reminder"]["location"] == "物业大厅"
    assert with_location["reminder"]["due_time"] == "09:30"

    # Normal active user (3 days in last 7 days) -> Jan 13/14 for Jan 15 reminder.
    await _seed_adult_activity(repo, ["2027-01-01", "2026-12-31", "2026-12-30"])
    confirmed = await service.confirm_reminder(reminder["id"])
    assert confirmed["ok"] is True
    assert confirmed["reminder"]["status"] == "active"
    pending = [e for e in confirmed["events"] if e["status"] == "pending"]
    assert [(e["planned_at"], e["kind"]) for e in pending] == [
        ("2027-01-13", "advance"),
        ("2027-01-14", "final"),
    ]
    assert confirmed["reminder"]["next_remind_at"] == "2027-01-13"
    assert "记下了" in confirmed["speak_text"]

    # Re-confirming an already active reminder is idempotent (still two future pending events).
    reconfirmed = await service.confirm_reminder(reminder["id"])
    assert reconfirmed["ok"] is True
    pending2 = [e for e in reconfirmed["events"] if e["status"] == "pending"]
    assert len(pending2) == 2

    # Cancel cancels pending events; completed/cancelled cannot be confirmed/edited.
    cancelled = await service.cancel_reminder(reminder["id"])
    assert cancelled["ok"] is True
    assert cancelled["reminder"]["status"] == "cancelled"
    assert all(e["status"] != "pending" for e in cancelled["events"])
    assert (await service.confirm_reminder(reminder["id"]))["ok"] is False

    # Re-enable via update regenerates future events.
    reenabled = await service.update_reminder(reminder["id"], status="active")
    assert reenabled["ok"] is True
    assert reenabled["reminder"]["status"] == "active"
    assert len(reenabled["planned_events"]) == 2

    completed = await service.complete_reminder(reminder["id"])
    assert completed["ok"] is True
    assert completed["reminder"]["status"] == "completed"
    assert all(e["status"] != "pending" for e in completed["events"])
    assert (await service.update_reminder(reminder["id"], title="新事项"))["ok"] is False


@pytest.mark.asyncio
async def test_service_update_replans_pending_preserves_sent_history_and_snooze(tmp_path: Path):
    cfg, repo = await _make_repo(tmp_path)
    now_box = [FIXED_NOW]
    service = _service(repo, cfg, now_box)
    await _seed_adult_activity(repo, ["2027-01-01", "2026-12-31", "2026-12-30"])

    created = await service.create_reminder(title="洗车", due_date="2027-01-15")
    rid = created["reminder_id"]
    await service.confirm_reminder(rid)

    # Simulate 13th advance claim successfully sent; keep the user normally active on the 13th.
    await _seed_adult_activity(repo, ["2027-01-13", "2027-01-12", "2027-01-11"])
    now_box[0] = datetime(2027, 1, 13, 9, 0)
    claims = await service.claim_due_reminders_for_adult_turn()
    assert len(claims) == 1 and claims[0]["kind"] == "advance"
    assert claims[0]["reminder"]["id"] == rid

    # Update due date + importance: old pending final cancelled, new plan created, sent kept.
    updated = await service.update_reminder(rid, due_date="2027-01-17", importance="high")
    assert updated["ok"] is True
    statuses = [(e["planned_at"], e["kind"], e["status"]) for e in updated["events"]]
    assert any(status == "sent" and planned == "2027-01-13" for planned, _kind, status in statuses)
    assert any(kind == "final" and status == "cancelled" for _planned, kind, status in statuses)
    pending_new = [e for e in updated["events"] if e["status"] == "pending"]
    assert [e["planned_at"] for e in pending_new] == ["2027-01-14", "2027-01-16"]

    # Update only notes keeps the pending schedule intact.
    before_pending_ids = sorted(e["id"] for e in pending_new)
    notes_only = await service.update_reminder(rid, notes="带上水桶")
    after_pending_ids = sorted(
        e["id"] for e in notes_only["events"] if e["status"] == "pending"
    )
    assert after_pending_ids == before_pending_ids

    # Snooze cancels pending and schedules an explicit snooze event.
    snoozed = await service.snooze_reminder(rid, "2027-01-14 18:00")
    assert snoozed["ok"] is True
    pending_snooze = [e for e in snoozed["events"] if e["status"] == "pending"]
    assert len(pending_snooze) == 1
    assert pending_snooze[0]["kind"] == "snooze"
    assert pending_snooze[0]["planned_at"] == "2027-01-14T18:00:00"
    assert snoozed["reminder"]["next_remind_at"] == "2027-01-14T18:00:00"

    # Invalid snooze inputs fail cleanly.
    assert (await service.snooze_reminder(rid, "不是时间"))["error"] == "invalid_time"
    assert (await service.snooze_reminder(rid, "2027-01-01 08:00"))["error"] == "past_time"

    # Complete cancels snooze and keeps event history.
    completed = await service.complete_reminder(rid)
    assert completed["ok"] is True
    assert completed["reminder"]["status"] == "completed"
    assert all(e["status"] != "pending" for e in completed["events"])
    assert any(e["status"] == "sent" for e in completed["events"])
    assert any(e["status"] == "cancelled" for e in completed["events"])


# ----------------------------------------------------------------------
# AC-3 / AC-4 Due-day fallback, no 3rd reminder, overdue and dedupe
# ----------------------------------------------------------------------


@pytest.mark.asyncio
async def test_due_day_fallback_when_earlier_events_never_delivered(tmp_path: Path):
    cfg, repo = await _make_repo(tmp_path)
    now_box = [FIXED_NOW]
    service = _service(repo, cfg, now_box)
    await _seed_adult_activity(repo, ["2027-01-01", "2026-12-31", "2026-12-30"])

    created = await service.create_reminder(title="洗车", due_date="2027-01-15")
    rid = created["reminder_id"]
    await service.confirm_reminder(rid)

    # User never spoke on 13/14; first adult turn on 15 triggers due_fallback.
    now_box[0] = datetime(2027, 1, 15, 9, 0)
    claims = await service.claim_due_reminders_for_adult_turn()
    assert len(claims) == 1
    assert claims[0]["kind"] == "due_fallback"
    assert claims[0]["reminder"]["id"] == rid
    assert "今天" in claims[0]["text"] and "洗车" in claims[0]["text"]

    events = await repo.list_reminder_events(rid)
    assert any(e["kind"] == "due_fallback" and e["status"] == "sent" for e in events)
    assert all(e["status"] != "pending" for e in events)
    assert any(e["status"] == "cancelled" for e in events)

    # Same day second claim does not repeat.
    assert await service.claim_due_reminders_for_adult_turn() == []


@pytest.mark.asyncio
async def test_due_day_skips_third_reminder_when_already_delivered_and_overdue_persists(tmp_path: Path):
    cfg, repo = await _make_repo(tmp_path)
    now_box = [FIXED_NOW]
    service = _service(repo, cfg, now_box)
    await _seed_adult_activity(repo, ["2027-01-01", "2026-12-31", "2026-12-30"])
    created = await service.create_reminder(title="洗车", due_date="2027-01-15")
    rid = created["reminder_id"]
    await service.confirm_reminder(rid)

    now_box[0] = datetime(2027, 1, 13, 9, 0)
    first = await service.claim_due_reminders_for_adult_turn()
    assert len(first) == 1 and first[0]["kind"] == "advance"

    # On due date, because at least one sent event exists -> no extra third reminder.
    now_box[0] = datetime(2027, 1, 15, 9, 0)
    assert await service.claim_due_reminders_for_adult_turn() == []

    # After due date, overdue keeps being reminded daily until completed/cancelled.
    now_box[0] = datetime(2027, 1, 16, 9, 0)
    overdue = await service.claim_due_reminders_for_adult_turn()
    assert len(overdue) == 1
    assert "已经过了哦" in overdue[0]["text"]
    assert "洗车" in overdue[0]["text"]
    assert await service.claim_due_reminders_for_adult_turn() == []

    now_box[0] = datetime(2027, 1, 17, 9, 0)
    overdue_next_day = await service.claim_due_reminders_for_adult_turn()
    assert len(overdue_next_day) == 1 and "已经过了哦" in overdue_next_day[0]["text"]

    # Completing stops all future announcements.
    await service.complete_reminder(rid)
    now_box[0] = datetime(2027, 1, 18, 9, 0)
    assert await service.claim_due_reminders_for_adult_turn() == []


@pytest.mark.asyncio
async def test_claim_merges_multiple_reminders_dedupes_and_supports_snooze_and_rollback(tmp_path: Path):
    cfg, repo = await _make_repo(tmp_path)
    now_box = [datetime(2027, 1, 15, 9, 0)]
    service = _service(repo, cfg, now_box)

    a = await service.create_reminder(title="洗车", due_date="2027-01-15", source="web", activate=True)
    b = await service.create_reminder(title="交水费", due_date="2027-01-15", source="web", activate=True)
    assert a["ok"] and b["ok"]

    claims = await service.claim_due_reminders_for_adult_turn(now=now_box[0], today_key="2027-01-15")
    assert {c["reminder"]["id"] for c in claims} == {a["reminder_id"], b["reminder_id"]}
    merged = service.format_claims_text(claims, now=now_box[0])
    assert "洗车" in merged and "交水费" in merged
    assert await service.claim_due_reminders_for_adult_turn(now=now_box[0], today_key="2027-01-15") == []

    # Explicit snooze can fire again even on a day already announced once.
    snoozed = await service.snooze_reminder(a["reminder_id"], "2027-01-15 12:00")
    assert snoozed["ok"] is True
    now_box[0] = datetime(2027, 1, 15, 12, 1)
    snooze_claims = await service.claim_due_reminders_for_adult_turn(
        now=now_box[0], today_key="2027-01-15"
    )
    assert len(snooze_claims) == 1
    assert snooze_claims[0]["kind"] == "snooze"
    assert snooze_claims[0]["reminder"]["id"] == a["reminder_id"]
    snooze_claims_text = service.format_claims_text(snooze_claims, now=now_box[0])
    assert "洗车" in snooze_claims_text

    # Rollback reverts sent markers so the same delivery can be retried.
    rollback_target = await service.create_reminder(
        title="倒垃圾", due_date="2027-01-15", source="web", activate=True
    )
    claimed = await service.claim_due_reminders_for_adult_turn(
        now=datetime(2027, 1, 16, 9, 0), today_key="2027-01-16"
    )
    target_claim = next(c for c in claimed if c["reminder"]["id"] == rollback_target["reminder_id"])
    await service.rollback_reminder_claims([target_claim])
    events_after_rollback = await repo.list_reminder_events(rollback_target["reminder_id"])
    reverted = [
        e for e in events_after_rollback if e["id"] in target_claim["event_ids"]
    ]
    assert reverted and all(e["status"] == "pending" and e["sent_at"] == "" for e in reverted)

    retried = await service.claim_due_reminders_for_adult_turn(
        now=datetime(2027, 1, 16, 9, 5), today_key="2027-01-16"
    )
    assert any(c["reminder"]["id"] == rollback_target["reminder_id"] for c in retried)


# ----------------------------------------------------------------------
# AC-4 State machine integration (adult-only, merged text, rollback)
# ----------------------------------------------------------------------


@pytest.mark.asyncio
async def test_state_machine_delivers_reminders_only_for_adult_and_merges_once_per_day(tmp_path: Path):
    now_box = [datetime(2027, 1, 15, 9, 0)]
    sm, repo, tts = await _make_state_machine(tmp_path, now_box=now_box)
    service = sm.reminders
    await service.create_reminder(title="洗车", due_date="2027-01-15", source="web", activate=True)
    await service.create_reminder(title="交水费", due_date="2027-01-15", source="web", activate=True)

    # Toddler turns never claim/consume reminders.
    assert await sm._deliver_due_reminders(SpeakerProfile(kind="toddler")) == []
    assert tts.spoken == []
    events = await repo.list_reminder_events(1) + await repo.list_reminder_events(2)
    assert all(e["status"] != "sent" for e in events)

    # First adult turn merges both reminders into one spoken utterance before the reply.
    res = await sm.handle_text_command("今天有什么需要我处理的吗")
    assert res["route"] == "llm"
    reminder_utterances = [t for t in tts.spoken if "提醒一下" in t]
    assert len(reminder_utterances) == 1
    assert "洗车" in reminder_utterances[0] and "交水费" in reminder_utterances[0]
    assert tts.spoken[0] == reminder_utterances[0]
    assert any(e["status"] == "sent" for e in await repo.list_reminder_events(1))
    assert any(e["status"] == "sent" for e in await repo.list_reminder_events(2))

    # Same day second adult turn does not announce again.
    tts.spoken.clear()
    await sm.handle_text_command("还有别的吗")
    assert not any("提醒一下" in t for t in tts.spoken)

    # Next day overdue reminders are announced again.
    now_box[0] = datetime(2027, 1, 16, 9, 0)
    tts.spoken.clear()
    await sm.handle_text_command("今天有什么需要我处理的吗")
    assert any("已经过了哦" in t and "洗车" in t for t in tts.spoken)


@pytest.mark.asyncio
async def test_state_machine_adult_fast_path_delivers_reminder_and_rolls_back_on_cancel(tmp_path: Path):
    now_box = [datetime(2027, 1, 15, 9, 0)]
    sm, repo, tts = await _make_state_machine(tmp_path, now_box=now_box)
    created = await sm.reminders.create_reminder(
        title="洗车", due_date="2027-01-15", source="web", activate=True
    )
    rid = created["reminder_id"]

    # If announcement is cancelled mid-speech, sent markers roll back for retry.
    original_speak = sm.speak

    async def _cancelled_speak(text: str, **kwargs) -> float:
        raise asyncio.CancelledError()

    sm.speak = _cancelled_speak  # type: ignore[method-assign]
    with pytest.raises(asyncio.CancelledError):
        await sm._deliver_due_reminders(SpeakerProfile(kind="adult"))
    events = await repo.list_reminder_events(rid)
    assert any(e["status"] == "pending" and e["sent_at"] == "" for e in events)

    sm.speak = original_speak  # type: ignore[method-assign]
    tts.spoken.clear()
    # Fast-path adult turn (datetime has no LLM call) still speaks the reminder first.
    res = await sm.handle_text_command("请问今天星期几")
    assert res["route"] == "fast"
    assert "提醒一下" in tts.spoken[0]
    assert "洗车" in tts.spoken[0]
    assert any(e["status"] == "sent" for e in await repo.list_reminder_events(rid))


# ----------------------------------------------------------------------
# AC-5 LLM tool integration
# ----------------------------------------------------------------------


@pytest.mark.asyncio
async def test_state_machine_llm_tools_create_and_manage_reminders(tmp_path: Path):
    now_box = [FIXED_NOW]
    sm, repo, _tts = await _make_state_machine(tmp_path, now_box=now_box)
    await _seed_adult_activity(repo, ["2027-01-01", "2026-12-31", "2026-12-30"])
    adult = SpeakerProfile(kind="adult")
    toddler = SpeakerProfile(kind="toddler")

    async def call(name: str, args: dict, speaker: SpeakerProfile = adult) -> dict:
        return await sm._execute_llm_tool(
            name,
            args,
            transcript="提醒",
            raw_pcm=None,
            sample_rate=16000,
            speaker=speaker,
        )

    missing = await call("create_reminder", {"title": "洗车"})
    assert missing["ok"] is False
    assert missing["missing_fields"] == ["due_date"]
    assert "哪一天" in missing["speak_text"]

    toddler_denied = await call(
        "create_reminder",
        {"title": "洗车", "due_date": "2027-01-15"},
        speaker=toddler,
    )
    assert toddler_denied["ok"] is False and toddler_denied["error"] == "not_adult"
    assert await repo.list_reminders() == []

    created = await call(
        "create_reminder",
        {
            "title": "洗车",
            "due_date": "2027-01-15",
            "location": "小区门口",
            "importance": "normal",
        },
    )
    assert created["ok"] is True
    assert created["needs_confirmation"] is True
    rid = created["reminder_id"]
    assert created["reminder"]["status"] == "pending_confirmation"
    assert created["reminder"]["location"] == "小区门口"
    assert "对吗" in created["speak_text"]
    assert sm.memory.get_pending_reminder() == rid

    confirmed = await call("manage_reminder", {"action": "confirm"})
    assert confirmed["ok"] is True
    assert confirmed["reminder"]["status"] == "active"
    pending = [e for e in confirmed["events"] if e["status"] == "pending"]
    assert [(e["planned_at"], e["kind"]) for e in pending] == [
        ("2027-01-13", "advance"),
        ("2027-01-14", "final"),
    ]
    assert "记下了" in confirmed["speak_text"]
    assert sm.memory.get_pending_reminder() is None

    updated = await call(
        "manage_reminder",
        {
            "action": "update",
            "due_date": "2027-01-18",
            "importance": "high",
            "location": "洗车房",
        },
    )
    assert updated["ok"] is True
    assert updated["reminder"]["due_date"] == "2027-01-18"
    assert updated["reminder"]["importance"] == "high"
    assert updated["reminder"]["location"] == "洗车房"
    pending_dates = sorted(
        e["planned_at"] for e in updated["events"] if e["status"] == "pending"
    )
    assert pending_dates == ["2027-01-15", "2027-01-17"]

    listed = await call("manage_reminder", {"action": "list"})
    assert listed["ok"] is True and listed["count"] == 1
    assert listed["reminders"][0]["id"] == rid
    assert "洗车" in listed["speak_text"]

    snoozed = await call(
        "manage_reminder",
        {"action": "snooze", "snooze_until": "2027-01-03 09:00"},
    )
    assert snoozed["ok"] is True
    pending_snooze = [e for e in snoozed["events"] if e["status"] == "pending"]
    assert len(pending_snooze) == 1 and pending_snooze[0]["kind"] == "snooze"

    completed = await call("manage_reminder", {"action": "complete", "reminder_id": rid})
    assert completed["ok"] is True
    assert completed["reminder"]["status"] == "completed"
    assert all(e["status"] != "pending" for e in completed["events"])

    # Cancelling an already completed reminder is rejected clearly.
    cancelled = await call("manage_reminder", {"action": "cancel", "reminder_id": rid})
    assert cancelled["ok"] is False
    assert cancelled["speak_text"]

    # Cancel path on a fresh reminder.
    second = await call("create_reminder", {"title": "倒垃圾", "due_date": "2027-01-10"})
    second_id = second["reminder_id"]
    await call("manage_reminder", {"action": "confirm", "reminder_id": second_id})
    cancelled2 = await call("manage_reminder", {"action": "cancel", "reminder_id": second_id})
    assert cancelled2["ok"] is True
    assert cancelled2["reminder"]["status"] == "cancelled"
    assert all(e["status"] != "pending" for e in cancelled2["events"])


@pytest.mark.asyncio
async def test_state_machine_uses_reminder_tool_speak_text_when_llm_reply_empty(tmp_path: Path):
    now_box = [FIXED_NOW]

    class _ToolReminderLLM:
        async def chat_with_tools(self, user_text: str, *, tool_executor=None, **kwargs) -> LLMResponse:
            result = await tool_executor(  # type: ignore[misc]
                "create_reminder",
                {"title": "洗车", "due_date": "2027-01-15"},
            )
            return LLMResponse(
                reply_text="",
                tool_calls=[
                    ToolInvocation(
                        name="create_reminder",
                        arguments={"title": "洗车", "due_date": "2027-01-15"},
                        result=result,
                        round_index=1,
                        elapsed_ms=3,
                    )
                ],
                model_id="fake-agent",
                tool_rounds=1,
            )

    sm, repo, tts = await _make_state_machine(
        tmp_path, now_box=now_box, llm=_ToolReminderLLM()
    )
    res = await sm.handle_text_command("麻烦你15号提醒我洗车")
    assert res["route"] == "llm"
    assert "洗车" in res["reply"]
    assert "对吗" in res["reply"]
    assert tts.spoken and "洗车" in tts.spoken[-1]
    rows = await repo.list_reminders(status="pending_confirmation")
    assert len(rows) == 1 and rows[0]["title"] == "洗车"


# ----------------------------------------------------------------------
# AC-6 Web API
# ----------------------------------------------------------------------


class _ApiTTS:
    name = "fake_tts"
    is_ready = True
    detail = "fake_tts"

    async def synthesize(self, text: str, *, speed: float | None = None, poetic: bool = False):
        return np.zeros(800, dtype=np.float32), 16000


class _ApiASR:
    is_ready = True
    detail = "fake_asr"

    async def transcribe(self, pcm: np.ndarray, sample_rate: int = 16000) -> str:
        return ""


class _ApiLLM:
    async def probe_models(self) -> list[str]:
        return ["qwen4-35b-a3b"]

    async def chat_with_tools(self, user_text: str, **kwargs) -> LLMResponse:
        return LLMResponse(reply_text="我在呢！")


def _build_api_client(tmp_path: Path) -> tuple[TestClient, object]:
    cfg = AppConfig()
    cfg.media.data_dir = str(tmp_path)
    cfg.audio.enable_local_mic = False
    app = create_app(
        cfg,
        audio_sink=NullAudioSink(),
        runtime_overrides={
            "asr": _ApiASR(),
            "tts": _ApiTTS(),
            "llm": _ApiLLM(),
        },
    )
    return TestClient(app), app


def test_reminders_api_crud_validation_and_lifecycle(tmp_path: Path):
    client, app = _build_api_client(tmp_path)
    future = (date.today() + timedelta(days=10)).isoformat()
    future_later = (date.today() + timedelta(days=12)).isoformat()
    past = (date.today() - timedelta(days=1)).isoformat()
    with client:
        empty = client.get("/api/reminders")
        assert empty.status_code == 200
        data = empty.json()
        assert data["reminders"] == [] and data["count"] == 0
        assert set(data["groups"].keys()) == {"today", "upcoming", "overdue", "completed", "cancelled"}

        bad_missing = client.post("/api/reminders", json={"title": "", "due_date": future})
        assert bad_missing.status_code == 400
        assert "什么事" in bad_missing.json()["detail"]
        bad_date = client.post("/api/reminders", json={"title": "洗车", "due_date": "15号"})
        assert bad_date.status_code == 400
        bad_past = client.post("/api/reminders", json={"title": "洗车", "due_date": past})
        assert bad_past.status_code == 400

        created = client.post(
            "/api/reminders",
            json={
                "title": "洗车",
                "due_date": future,
                "due_time": "15:00",
                "location": "洗车房",
                "notes": "带水桶",
                "importance": "normal",
            },
        )
        assert created.status_code == 200
        reminder = created.json()["reminder"]
        rid = reminder["id"]
        assert reminder["status"] == "active"
        assert reminder["source"] == "web"
        assert reminder["events"] and reminder["next_remind_at"]
        assert all(e["status"] == "pending" for e in reminder["events"])
        first_event_id = reminder["events"][0]["id"]

        # Simulate one event already sent; editing date/importance must keep sent history.
        repo = app.state.runtime.repo  # type: ignore[attr-defined]
        asyncio.run(
            repo.mark_reminder_event_sent(
                first_event_id, sent_at=f"{date.today().isoformat()}T09:00:00"
            )
        )

        patched = client.patch(
            f"/api/reminders/{rid}",
            json={"due_date": future_later, "importance": "high", "notes": "改期了"},
        )
        assert patched.status_code == 200
        patched_reminder = patched.json()["reminder"]
        assert patched_reminder["due_date"] == future_later
        assert patched_reminder["importance"] == "high"
        assert any(e["status"] == "sent" and e["id"] == first_event_id for e in patched_reminder["events"])
        assert any(e["status"] == "cancelled" for e in patched_reminder["events"])
        assert any(e["status"] == "pending" for e in patched_reminder["events"])

        by_status = client.get("/api/reminders", params={"status": "active"})
        assert by_status.json()["count"] == 1
        by_date = client.get("/api/reminders", params={"date": future_later})
        assert by_date.json()["count"] == 1
        no_match = client.get("/api/reminders", params={"date": "1999-01-01"})
        assert no_match.json()["count"] == 0

        paused = client.patch(f"/api/reminders/{rid}", json={"status": "cancelled"})
        assert paused.status_code == 200
        assert paused.json()["reminder"]["status"] == "cancelled"
        assert all(e["status"] != "pending" for e in paused.json()["reminder"]["events"])
        bad_status = client.patch(f"/api/reminders/{rid}", json={"status": "paused"})
        assert bad_status.status_code == 400
        assert "中文" not in bad_status.json()["detail"]
        assert "状态" in bad_status.json()["detail"]

        enabled = client.patch(f"/api/reminders/{rid}", json={"status": "active"})
        assert enabled.status_code == 200
        assert enabled.json()["reminder"]["status"] == "active"
        assert any(e["status"] == "pending" for e in enabled.json()["reminder"]["events"])

        missing_snooze = client.post(f"/api/reminders/{rid}/snooze", json={})
        assert missing_snooze.status_code == 400
        bad_snooze = client.post(f"/api/reminders/{rid}/snooze", json={"until": "not-a-time"})
        assert bad_snooze.status_code == 400
        snooze_until = (datetime.now() + timedelta(days=1)).strftime("%Y-%m-%d %H:%M")
        snoozed = client.post(f"/api/reminders/{rid}/snooze", json={"until": snooze_until})
        assert snoozed.status_code == 200
        snooze_events = [e for e in snoozed.json()["reminder"]["events"] if e["status"] == "pending"]
        assert len(snooze_events) == 1 and snooze_events[0]["kind"] == "snooze"

        completed = client.post(f"/api/reminders/{rid}/complete")
        assert completed.status_code == 200
        assert completed.json()["reminder"]["status"] == "completed"
        assert all(
            e["status"] != "pending" for e in completed.json()["reminder"]["events"]
        )

        # 404s have explicit Chinese detail.
        assert client.patch("/api/reminders/99999", json={"title": "x"}).status_code == 404
        assert client.delete("/api/reminders/99999").status_code == 404
        assert client.post("/api/reminders/99999/complete").status_code == 404
        assert client.post("/api/reminders/99999/snooze", json={"until": snooze_until}).status_code == 404
        assert "没有找到" in client.delete("/api/reminders/99999").json()["detail"]

        deleted = client.delete(f"/api/reminders/{rid}")
        assert deleted.status_code == 200 and deleted.json()["deleted"] is True
        assert client.get("/api/reminders").json()["count"] == 0


@pytest.mark.asyncio
async def test_reminders_api_grouping_for_today_overdue_and_completed(tmp_path: Path):
    client, app = _build_api_client(tmp_path)
    with client:
        service = ReminderService(app.state.runtime.repo, app.state.runtime.config)  # type: ignore[attr-defined]
        today = service.now().strftime("%Y-%m-%d")
        yesterday = (service.now().date() - timedelta(days=1)).isoformat()
        tomorrow = (service.now().date() + timedelta(days=1)).isoformat()
        await service.create_reminder(title="今天的事", due_date=today, source="web", activate=True)
        repo = app.state.runtime.repo  # type: ignore[attr-defined]
        await repo.create_reminder(
            title="逾期的事", due_date=yesterday, status="active", source="web"
        )
        await service.create_reminder(title="明天的事", due_date=tomorrow, source="web", activate=True)
        done = await service.create_reminder(title="完成的事", due_date=today, source="web", activate=True)
        await service.complete_reminder(done["reminder_id"])
        paused = await service.create_reminder(title="暂停的事", due_date=today, source="web", activate=True)
        await service.cancel_reminder(paused["reminder_id"])

        res = client.get("/api/reminders")
        assert res.status_code == 200
        groups = res.json()["groups"]
        assert [r["title"] for r in groups["today"]] == ["今天的事"]
        assert [r["title"] for r in groups["overdue"]] == ["逾期的事"]
        assert [r["title"] for r in groups["upcoming"]] == ["明天的事"]
        assert [r["title"] for r in groups["completed"]] == ["完成的事"]
        assert [r["title"] for r in groups["cancelled"]] == ["暂停的事"]


# ----------------------------------------------------------------------
# AC-7 Web UI static checks
# ----------------------------------------------------------------------


def test_frontend_reminder_assets_are_wired_and_ios12_compatible():
    web = Path(__file__).resolve().parents[1] / "app" / "web"
    index_html = (web / "index.html").read_text(encoding="utf-8")
    app_js = (web / "js" / "app.js").read_text(encoding="utf-8")
    reminders_js = (web / "js" / "views" / "reminders.js").read_text(encoding="utf-8")
    css = (web / "styles" / "main.css").read_text(encoding="utf-8")

    assert 'data-tab="reminders"' in index_html
    assert "提醒" in index_html
    assert "renderRemindersView" in app_js
    assert "refreshReminders" in app_js
    assert "/api/reminders" in app_js
    assert "reminders_delivered" in app_js

    for marker in ("/api/reminders", "POST", "PATCH", "DELETE", "/complete", "今天", "即将到来", "已逾期", "已完成", "已取消"):
        assert marker in reminders_js, marker
    for forbidden in ("?.", "??", ".replaceAll("):
        assert forbidden not in reminders_js, forbidden
        assert forbidden not in app_js, forbidden

    assert ".reminder-form" in css
    assert "repeat(6, 1fr)" in css
    assert "reminder-group-title" in css
