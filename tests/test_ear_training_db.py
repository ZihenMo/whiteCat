"""Verify SQLite ear-training repository contracts: seeding, rotation, play thresholds, moments."""

from __future__ import annotations

from pathlib import Path

import pytest

from app.db.database import init_database
from app.db.models import Repository


@pytest.mark.asyncio
async def test_seed_poems_and_default_weekly_rotation(tmp_path: Path):
    """Prevents regression where initial DB boot omits seeded poems or default weekly playlist."""
    db_path = tmp_path / "test.db"
    await init_database(db_path, seed_poems=True)
    # Re-running init must remain idempotent
    await init_database(db_path, seed_poems=True)

    repo = Repository(db_path)
    poems = await repo.list_tracks(category="poem")
    weekly = await repo.get_weekly_playlist()
    assert len(poems) == 20
    assert len(weekly) == 6
    assert weekly[0]["title"] == "咏鹅"


@pytest.mark.asyncio
async def test_effective_listen_threshold_guards_play_count(tmp_path: Path):
    """Prevents skipped songs (<15s on a 2-min track) from inflating ear-training play_count."""
    db_path = tmp_path / "test.db"
    await init_database(db_path, seed_poems=False)
    repo = Repository(db_path)

    song = await repo.create_track(title="小燕子", category="song", duration_sec=120.0)
    short_clip = await repo.create_track(title="短童谣", category="song", duration_sec=10.0)

    # Skipped after 8s on 120s song -> should NOT count
    log1 = await repo.record_play_log(
        track_id=song["id"], mode="audio", listened_sec=8.0, duration_sec=120.0
    )
    assert log1["completed"] is False
    assert (await repo.get_track(song["id"]))["play_count"] == 0

    # Listened 20s (>= 15s) -> MUST count
    log2 = await repo.record_play_log(
        track_id=song["id"], mode="audio", listened_sec=20.0, duration_sec=120.0
    )
    assert log2["completed"] is True
    assert (await repo.get_track(song["id"]))["play_count"] == 1

    # Short 10s clip: 6s (>= 50% and >= 3s) -> MUST count
    log3 = await repo.record_play_log(
        track_id=short_clip["id"], mode="audio", listened_sec=6.0, duration_sec=10.0
    )
    assert log3["completed"] is True
    assert (await repo.get_track(short_clip["id"]))["play_count"] == 1


@pytest.mark.asyncio
async def test_weekly_playlist_ordering_and_blacklist_eviction(tmp_path: Path):
    """Prevents regression where playlist order is lost or blacklisted tracks stay in weekly rotation."""
    db_path = tmp_path / "test.db"
    await init_database(db_path, seed_poems=False)
    repo = Repository(db_path)

    t1 = await repo.create_track(title="小燕子", category="song")
    t2 = await repo.create_track(title="两只老虎", category="song")
    t3 = await repo.create_track(title="小星星", category="song")

    ordered = await repo.set_weekly_playlist([t3["id"], t1["id"], t2["id"], t1["id"]])
    assert [t["id"] for t in ordered] == [t3["id"], t1["id"], t2["id"]]

    # Blacklisting t1 must automatically evict it from weekly rotation
    await repo.update_track(t1["id"], {"is_blacklisted": True})
    after = await repo.get_weekly_playlist()
    assert [t["id"] for t in after] == [t3["id"], t2["id"]]


@pytest.mark.asyncio
async def test_moment_creation_updates_utterance_count_and_stats(tmp_path: Path):
    """Prevents regression where toddler moments fail to increment utterance_count or weekly stats."""
    db_path = tmp_path / "test.db"
    await init_database(db_path, seed_poems=True)
    repo = Repository(db_path)
    poems = await repo.list_tracks(category="poem")
    yong_e = next(p for p in poems if p["title"] == "咏鹅")

    moment = await repo.create_moment(
        moment_type="auto_utterance",
        transcript="鹅鹅鹅",
        track_id=yong_e["id"],
        audio_clip_path=str(tmp_path / "clip.wav"),
        duration_sec=2.4,
    )
    assert moment["track_title"] == "咏鹅"
    refreshed = await repo.get_track(yong_e["id"])
    assert refreshed["utterance_count"] == 1

    await repo.record_play_log(track_id=yong_e["id"], mode="tts_recite", listened_sec=12.0, duration_sec=12.0)
    summary = await repo.get_stats_summary(days=7)
    assert summary["recent_effective_plays"] == 1
    assert summary["total_moments"] == 1
    assert any(t["title"] == "咏鹅" for t in summary["top_tracks"])
