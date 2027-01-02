"""SQLite database initialization, schema migrations, and poem seeding."""

from __future__ import annotations

import json
from pathlib import Path

import aiosqlite

from app.media.pinyin_utils import build_pinyin_index

SCHEMA_SQL = """
PRAGMA journal_mode = WAL;
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS tracks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    pinyin TEXT NOT NULL DEFAULT '',
    category TEXT NOT NULL DEFAULT 'song' CHECK(category IN ('poem', 'song', 'music', 'story')),
    author TEXT NOT NULL DEFAULT '',
    lyrics_text TEXT NOT NULL DEFAULT '',
    imagery_note TEXT NOT NULL DEFAULT '',
    audio_path TEXT,
    duration_sec REAL NOT NULL DEFAULT 0.0,
    source_type TEXT NOT NULL DEFAULT 'local' CHECK(source_type IN ('local', 'bilibili_cache', 'tts_only')),
    source_url TEXT NOT NULL DEFAULT '',
    is_blacklisted INTEGER NOT NULL DEFAULT 0,
    play_count INTEGER NOT NULL DEFAULT 0,
    utterance_count INTEGER NOT NULL DEFAULT 0,
    last_played_at TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);

CREATE INDEX IF NOT EXISTS idx_tracks_category ON tracks(category);
CREATE INDEX IF NOT EXISTS idx_tracks_title ON tracks(title);

CREATE TABLE IF NOT EXISTS playlists (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    slug TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);

CREATE TABLE IF NOT EXISTS playlist_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    playlist_id INTEGER NOT NULL REFERENCES playlists(id) ON DELETE CASCADE,
    track_id INTEGER NOT NULL REFERENCES tracks(id) ON DELETE CASCADE,
    position INTEGER NOT NULL DEFAULT 0,
    added_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    UNIQUE(playlist_id, track_id)
);

CREATE TABLE IF NOT EXISTS play_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    track_id INTEGER NOT NULL REFERENCES tracks(id) ON DELETE CASCADE,
    mode TEXT NOT NULL DEFAULT 'audio' CHECK(mode IN ('audio', 'tts_recite')),
    listened_sec REAL NOT NULL DEFAULT 0.0,
    completed INTEGER NOT NULL DEFAULT 0,
    played_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);

CREATE INDEX IF NOT EXISTS idx_play_logs_played_at ON play_logs(played_at);
CREATE INDEX IF NOT EXISTS idx_play_logs_track_id ON play_logs(track_id);

CREATE TABLE IF NOT EXISTS toddler_moments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    track_id INTEGER REFERENCES tracks(id) ON DELETE SET NULL,
    moment_type TEXT NOT NULL DEFAULT 'auto_utterance' CHECK(moment_type IN ('auto_utterance', 'manual_recording')),
    transcript TEXT NOT NULL DEFAULT '',
    audio_clip_path TEXT,
    duration_sec REAL NOT NULL DEFAULT 0.0,
    note TEXT NOT NULL DEFAULT '',
    is_starred INTEGER NOT NULL DEFAULT 0,
    recorded_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);

CREATE INDEX IF NOT EXISTS idx_moments_recorded_at ON toddler_moments(recorded_at);

CREATE TABLE IF NOT EXISTS app_settings (
    key TEXT PRIMARY KEY,
    value_json TEXT NOT NULL,
    updated_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);

CREATE TABLE IF NOT EXISTS dialogue_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source TEXT NOT NULL DEFAULT 'ptt',
    speaker_kind TEXT NOT NULL DEFAULT '',
    transcript TEXT NOT NULL DEFAULT '',
    route TEXT NOT NULL DEFAULT '',
    reply_text TEXT NOT NULL DEFAULT '',
    tool_calls_json TEXT NOT NULL DEFAULT '[]',
    model_id TEXT NOT NULL DEFAULT '',
    used_fallback INTEGER NOT NULL DEFAULT 0,
    error TEXT NOT NULL DEFAULT '',
    meta_json TEXT NOT NULL DEFAULT '{}',
    latency_ms INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    status TEXT NOT NULL DEFAULT 'ok',
    reason TEXT NOT NULL DEFAULT '',
    speaker_id INTEGER,
    speaker_role TEXT NOT NULL DEFAULT '',
    speaker_name TEXT NOT NULL DEFAULT ''
);

CREATE INDEX IF NOT EXISTS idx_dialogue_logs_created_at ON dialogue_logs(created_at);

CREATE TABLE IF NOT EXISTS speakers (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    role TEXT NOT NULL DEFAULT 'adult'
        CHECK(role IN ('adult', 'adult_male', 'adult_female', 'elderly', 'child')),
    embedding BLOB,
    sample_count INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);

CREATE TABLE IF NOT EXISTS reminders (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    location TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '',
    due_date TEXT NOT NULL,
    due_time TEXT NOT NULL DEFAULT '',
    importance TEXT NOT NULL DEFAULT 'normal' CHECK(importance IN ('low', 'normal', 'high')),
    status TEXT NOT NULL DEFAULT 'pending_confirmation'
        CHECK(status IN ('pending_confirmation', 'active', 'completed', 'cancelled')),
    source TEXT NOT NULL DEFAULT 'voice' CHECK(source IN ('voice', 'web')),
    created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    completed_at TEXT NOT NULL DEFAULT ''
);

CREATE INDEX IF NOT EXISTS idx_reminders_status ON reminders(status);
CREATE INDEX IF NOT EXISTS idx_reminders_due_date ON reminders(due_date);

CREATE TABLE IF NOT EXISTS reminder_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    reminder_id INTEGER NOT NULL REFERENCES reminders(id) ON DELETE CASCADE,
    planned_at TEXT NOT NULL,
    kind TEXT NOT NULL DEFAULT 'advance'
        CHECK(kind IN ('advance', 'final', 'due_fallback', 'snooze')),
    status TEXT NOT NULL DEFAULT 'pending'
        CHECK(status IN ('pending', 'sent', 'acknowledged', 'skipped', 'cancelled')),
    sent_at TEXT NOT NULL DEFAULT '',
    acknowledged_at TEXT NOT NULL DEFAULT ''
);

CREATE INDEX IF NOT EXISTS idx_reminder_events_reminder_id ON reminder_events(reminder_id);
CREATE INDEX IF NOT EXISTS idx_reminder_events_status ON reminder_events(status);

CREATE TABLE IF NOT EXISTS opencode_tasks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    requester_speaker_id INTEGER,
    requester_role TEXT NOT NULL DEFAULT '',
    requester_name TEXT NOT NULL DEFAULT '',
    requester_kind TEXT NOT NULL DEFAULT '',
    transcript TEXT NOT NULL DEFAULT '',
    task TEXT NOT NULL DEFAULT '',
    confirmation_text TEXT NOT NULL DEFAULT '',
    repo_key TEXT NOT NULL DEFAULT '',
    repo_path TEXT NOT NULL DEFAULT '',
    diagnosis_only INTEGER NOT NULL DEFAULT 0,
    no_commit INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'pending_confirmation'
        CHECK(status IN (
            'pending_confirmation', 'queued', 'running',
            'succeeded', 'failed', 'timeout', 'cancelled'
        )),
    result_summary TEXT NOT NULL DEFAULT '',
    error TEXT NOT NULL DEFAULT '',
    changed_files_json TEXT NOT NULL DEFAULT '[]',
    tests_passed INTEGER NOT NULL DEFAULT -1,
    log_path TEXT NOT NULL DEFAULT '',
    confirmed_at TEXT NOT NULL DEFAULT '',
    finished_at TEXT NOT NULL DEFAULT ''
);

CREATE INDEX IF NOT EXISTS idx_opencode_tasks_status ON opencode_tasks(status);
CREATE INDEX IF NOT EXISTS idx_opencode_tasks_created_at ON opencode_tasks(created_at);
"""

_DIALOGUE_LOG_COLUMNS = {
    "speaker_kind": "TEXT NOT NULL DEFAULT ''",
    "model_id": "TEXT NOT NULL DEFAULT ''",
    "used_fallback": "INTEGER NOT NULL DEFAULT 0",
    "error": "TEXT NOT NULL DEFAULT ''",
    "meta_json": "TEXT NOT NULL DEFAULT '{}'",
    "status": "TEXT NOT NULL DEFAULT 'ok'",
    "reason": "TEXT NOT NULL DEFAULT ''",
    "speaker_id": "INTEGER",
    "speaker_role": "TEXT NOT NULL DEFAULT ''",
    "speaker_name": "TEXT NOT NULL DEFAULT ''",
}


async def _ensure_dialogue_log_columns(db: aiosqlite.Connection) -> None:
    """Idempotently migrate existing databases created before agent trace columns were added."""
    cur = await db.execute("PRAGMA table_info(dialogue_logs)")
    existing = {row[1] for row in await cur.fetchall()}
    for column, ddl in _DIALOGUE_LOG_COLUMNS.items():
        if column not in existing:
            await db.execute(f"ALTER TABLE dialogue_logs ADD COLUMN {column} {ddl}")
    await db.execute(
        "CREATE INDEX IF NOT EXISTS idx_dialogue_logs_speaker ON dialogue_logs(speaker_kind)"
    )
    await db.execute(
        "CREATE INDEX IF NOT EXISTS idx_dialogue_logs_speaker_id ON dialogue_logs(speaker_id)"
    )
    await db.execute(
        """
        UPDATE dialogue_logs
        SET speaker_kind = substr(source, instr(source, ':') + 1)
        WHERE speaker_kind = '' AND instr(source, ':') > 0
        """
    )


async def _ensure_speakers_table(db: aiosqlite.Connection) -> None:
    """Idempotently create the speakers table for databases initialized before voiceprint enrollment."""
    await db.execute(
        """
        CREATE TABLE IF NOT EXISTS speakers (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            role TEXT NOT NULL DEFAULT 'adult'
                CHECK(role IN ('adult', 'adult_male', 'adult_female', 'elderly', 'child')),
            embedding BLOB,
            sample_count INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
            updated_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
        )
        """
    )


async def _ensure_tracks_music_category(db: aiosqlite.Connection) -> None:
    """Idempotently widen legacy tracks.category CHECK constraint to include 'music'."""
    cur = await db.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='tracks'")
    row = await cur.fetchone()
    ddl = str(row[0] or "") if row else ""
    if "'music'" in ddl:
        return
    await db.execute("PRAGMA foreign_keys = OFF")
    await db.executescript(
        """
        BEGIN;
        CREATE TABLE tracks_new (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT NOT NULL,
            pinyin TEXT NOT NULL DEFAULT '',
            category TEXT NOT NULL DEFAULT 'song' CHECK(category IN ('poem', 'song', 'music', 'story')),
            author TEXT NOT NULL DEFAULT '',
            lyrics_text TEXT NOT NULL DEFAULT '',
            imagery_note TEXT NOT NULL DEFAULT '',
            audio_path TEXT,
            duration_sec REAL NOT NULL DEFAULT 0.0,
            source_type TEXT NOT NULL DEFAULT 'local' CHECK(source_type IN ('local', 'bilibili_cache', 'tts_only')),
            source_url TEXT NOT NULL DEFAULT '',
            is_blacklisted INTEGER NOT NULL DEFAULT 0,
            play_count INTEGER NOT NULL DEFAULT 0,
            utterance_count INTEGER NOT NULL DEFAULT 0,
            last_played_at TEXT,
            created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
        );
        INSERT INTO tracks_new SELECT * FROM tracks;
        DROP TABLE tracks;
        ALTER TABLE tracks_new RENAME TO tracks;
        CREATE INDEX IF NOT EXISTS idx_tracks_category ON tracks(category);
        CREATE INDEX IF NOT EXISTS idx_tracks_title ON tracks(title);
        COMMIT;
        """
    )
    await db.execute("PRAGMA foreign_keys = ON")


async def init_database(db_path: Path, seed_poems: bool = True) -> None:
    """Create schema, default weekly playlist, and initial 20 toddler poems if absent."""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    async with aiosqlite.connect(db_path) as db:
        await db.executescript(SCHEMA_SQL)
        await _ensure_tracks_music_category(db)
        await _ensure_dialogue_log_columns(db)
        await _ensure_speakers_table(db)
        # Ensure default weekly rotation playlist exists
        await db.execute(
            """
            INSERT OR IGNORE INTO playlists (slug, name, description)
            VALUES ('weekly_rotation', '本周主听清单', '2岁磨耳朵固定循环清单，窄而深地反复听')
            """
        )

        if seed_poems:
            cursor = await db.execute("SELECT COUNT(*) FROM tracks WHERE category = 'poem'")
            row = await cursor.fetchone()
            existing_poems = row[0] if row else 0
            if existing_poems == 0:
                await _seed_default_poems(db)

        await db.commit()


async def _seed_default_poems(db: aiosqlite.Connection) -> None:
    seed_file = Path(__file__).resolve().parent / "seed_poems.json"
    poems = json.loads(seed_file.read_text(encoding="utf-8"))

    cursor = await db.execute("SELECT id FROM playlists WHERE slug = 'weekly_rotation'")
    row = await cursor.fetchone()
    weekly_id = row[0] if row else None

    weekly_pos = 0
    for poem in poems:
        title = poem["title"]
        lyrics = poem.get("lyrics_text", "")
        pinyin = build_pinyin_index(title, lyrics)
        cur = await db.execute(
            """
            INSERT INTO tracks (
                title, pinyin, category, author, lyrics_text, imagery_note,
                audio_path, duration_sec, source_type, source_url
            ) VALUES (?, ?, 'poem', ?, ?, ?, NULL, 0.0, 'tts_only', '')
            """,
            (
                title,
                pinyin,
                poem.get("author", ""),
                lyrics,
                poem.get("imagery_note", ""),
            ),
        )
        track_id = cur.lastrowid
        if weekly_id is not None and poem.get("in_default_weekly"):
            await db.execute(
                """
                INSERT OR IGNORE INTO playlist_items (playlist_id, track_id, position)
                VALUES (?, ?, ?)
                """,
                (weekly_id, track_id, weekly_pos),
            )
            weekly_pos += 1
