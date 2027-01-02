"""Async SQLite repository for BaiMao tracks, weekly playlist, logs, moments, and settings."""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

import aiosqlite
import numpy as np

from app.ai.speaker_age import SPEAKER_ROLES, normalize_role_name
from app.ai.voiceprint import average_embeddings, normalize_embedding
from app.media.pinyin_utils import build_pinyin_index


def _row_to_dict(row: aiosqlite.Row | None) -> dict[str, Any] | None:
    return dict(row) if row is not None else None


_DIALOGUE_GATE_COLUMNS = {
    "status": "TEXT NOT NULL DEFAULT 'ok'",
    "reason": "TEXT NOT NULL DEFAULT ''",
    "speaker_id": "INTEGER",
    "speaker_role": "TEXT NOT NULL DEFAULT ''",
    "speaker_name": "TEXT NOT NULL DEFAULT ''",
}

_SPEAKER_NAME_MAX_LEN = 60


class Repository:
    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self._dialogue_gate_columns_ready = False

    def _connect(self) -> aiosqlite.Connection:
        return aiosqlite.connect(self.db_path)

    async def _ensure_dialogue_gate_columns(self, db: aiosqlite.Connection) -> None:
        """Lazily add dropped/status/reason columns so old databases stay queryable."""
        if self._dialogue_gate_columns_ready:
            return
        cur = await db.execute("PRAGMA table_info(dialogue_logs)")
        existing = {row[1] for row in await cur.fetchall()}
        if not existing:
            return
        added = False
        for column, ddl in _DIALOGUE_GATE_COLUMNS.items():
            if column not in existing:
                await db.execute(f"ALTER TABLE dialogue_logs ADD COLUMN {column} {ddl}")
                added = True
        if added:
            await db.commit()
        self._dialogue_gate_columns_ready = True

    # ------------------------------------------------------------------
    # Tracks
    # ------------------------------------------------------------------

    async def list_tracks(
        self,
        *,
        category: str | None = None,
        include_blacklisted: bool = False,
        search: str | None = None,
    ) -> list[dict[str, Any]]:
        clauses = []
        params: list[Any] = []
        if not include_blacklisted:
            clauses.append("t.is_blacklisted = 0")
        if category:
            clauses.append("t.category = ?")
            params.append(category)
        if search:
            like = f"%{search.strip()}%"
            clauses.append("(t.title LIKE ? OR t.pinyin LIKE ? OR t.lyrics_text LIKE ? OR t.author LIKE ?)")
            params.extend([like, like, like, like])

        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = f"""
            SELECT t.*,
                   EXISTS(
                       SELECT 1 FROM playlist_items pi
                       JOIN playlists p ON p.id = pi.playlist_id
                       WHERE p.slug = 'weekly_rotation' AND pi.track_id = t.id
                   ) AS in_weekly
            FROM tracks t
            {where_sql}
            ORDER BY in_weekly DESC, t.play_count DESC, t.id ASC
        """
        async with self._connect() as db:
            db.row_factory = aiosqlite.Row
            cur = await db.execute(sql, params)
            rows = await cur.fetchall()
            result = []
            for r in rows:
                item = dict(r)
                item["is_blacklisted"] = bool(item["is_blacklisted"])
                item["in_weekly"] = bool(item["in_weekly"])
                result.append(item)
            return result

    async def get_track(self, track_id: int) -> dict[str, Any] | None:
        async with self._connect() as db:
            db.row_factory = aiosqlite.Row
            cur = await db.execute(
                """
                SELECT t.*,
                       EXISTS(
                           SELECT 1 FROM playlist_items pi
                           JOIN playlists p ON p.id = pi.playlist_id
                           WHERE p.slug = 'weekly_rotation' AND pi.track_id = t.id
                       ) AS in_weekly
                FROM tracks t
                WHERE t.id = ?
                """,
                (track_id,),
            )
            row = await cur.fetchone()
            if not row:
                return None
            item = dict(row)
            item["is_blacklisted"] = bool(item["is_blacklisted"])
            item["in_weekly"] = bool(item["in_weekly"])
            return item

    async def find_track_by_audio_path(self, audio_path: str) -> dict[str, Any] | None:
        async with self._connect() as db:
            db.row_factory = aiosqlite.Row
            cur = await db.execute("SELECT * FROM tracks WHERE audio_path = ?", (audio_path,))
            return _row_to_dict(await cur.fetchone())

    async def find_track_by_source_url(self, source_url: str) -> dict[str, Any] | None:
        if not source_url:
            return None
        async with self._connect() as db:
            db.row_factory = aiosqlite.Row
            cur = await db.execute("SELECT * FROM tracks WHERE source_url = ?", (source_url,))
            return _row_to_dict(await cur.fetchone())

    async def create_track(
        self,
        *,
        title: str,
        category: str = "song",
        author: str = "",
        lyrics_text: str = "",
        imagery_note: str = "",
        audio_path: str | None = None,
        duration_sec: float = 0.0,
        source_type: str = "local",
        source_url: str = "",
        add_to_weekly: bool = False,
    ) -> dict[str, Any]:
        pinyin = build_pinyin_index(title, lyrics_text)
        async with self._connect() as db:
            cur = await db.execute(
                """
                INSERT INTO tracks (
                    title, pinyin, category, author, lyrics_text, imagery_note,
                    audio_path, duration_sec, source_type, source_url
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    title.strip(),
                    pinyin,
                    category,
                    author.strip(),
                    lyrics_text.strip(),
                    imagery_note.strip(),
                    audio_path,
                    float(duration_sec),
                    source_type,
                    source_url.strip(),
                ),
            )
            track_id = int(cur.lastrowid)
            if add_to_weekly:
                await self._add_to_weekly_conn(db, track_id)
            await db.commit()
        created = await self.get_track(track_id)
        assert created is not None
        return created

    async def update_track(self, track_id: int, updates: dict[str, Any]) -> dict[str, Any] | None:
        existing = await self.get_track(track_id)
        if existing is None:
            return None

        allowed = {
            "title",
            "category",
            "author",
            "lyrics_text",
            "imagery_note",
            "audio_path",
            "duration_sec",
            "source_type",
            "source_url",
            "is_blacklisted",
        }
        fields: dict[str, Any] = {k: v for k, v in updates.items() if k in allowed}
        if not fields:
            return existing

        if "is_blacklisted" in fields:
            fields["is_blacklisted"] = 1 if fields["is_blacklisted"] else 0

        if "title" in fields or "lyrics_text" in fields:
            new_title = fields.get("title", existing["title"])
            new_lyrics = fields.get("lyrics_text", existing["lyrics_text"])
            fields["pinyin"] = build_pinyin_index(new_title, new_lyrics)

        set_sql = ", ".join(f"{k} = ?" for k in fields)
        params = list(fields.values()) + [track_id]
        async with self._connect() as db:
            await db.execute(f"UPDATE tracks SET {set_sql} WHERE id = ?", params)
            if fields.get("is_blacklisted") == 1:
                await db.execute("DELETE FROM playlist_items WHERE track_id = ?", (track_id,))
            await db.commit()
        return await self.get_track(track_id)

    async def delete_track(self, track_id: int) -> bool:
        async with self._connect() as db:
            cur = await db.execute("DELETE FROM tracks WHERE id = ?", (track_id,))
            await db.commit()
            return cur.rowcount > 0

    # ------------------------------------------------------------------
    # Weekly Ear-Training Rotation Playlist
    # ------------------------------------------------------------------

    async def _add_to_weekly_conn(self, db: aiosqlite.Connection, track_id: int) -> None:
        cur = await db.execute("SELECT id FROM playlists WHERE slug = 'weekly_rotation'")
        row = await cur.fetchone()
        if not row:
            return
        playlist_id = row[0]
        pos_cur = await db.execute(
            "SELECT COALESCE(MAX(position), -1) + 1 FROM playlist_items WHERE playlist_id = ?",
            (playlist_id,),
        )
        pos_row = await pos_cur.fetchone()
        next_pos = pos_row[0] if pos_row else 0
        await db.execute(
            "INSERT OR IGNORE INTO playlist_items (playlist_id, track_id, position) VALUES (?, ?, ?)",
            (playlist_id, track_id, next_pos),
        )

    async def get_weekly_playlist(self) -> list[dict[str, Any]]:
        async with self._connect() as db:
            db.row_factory = aiosqlite.Row
            cur = await db.execute(
                """
                SELECT t.*, pi.position, 1 AS in_weekly
                FROM playlist_items pi
                JOIN playlists p ON p.id = pi.playlist_id
                JOIN tracks t ON t.id = pi.track_id
                WHERE p.slug = 'weekly_rotation' AND t.is_blacklisted = 0
                ORDER BY pi.position ASC, pi.id ASC
                """
            )
            rows = await cur.fetchall()
            out = []
            for r in rows:
                item = dict(r)
                item["is_blacklisted"] = bool(item["is_blacklisted"])
                item["in_weekly"] = True
                out.append(item)
            return out

    async def set_weekly_playlist(self, track_ids: list[int]) -> list[dict[str, Any]]:
        deduped: list[int] = []
        seen: set[int] = set()
        for tid in track_ids:
            if tid not in seen:
                deduped.append(tid)
                seen.add(tid)

        async with self._connect() as db:
            cur = await db.execute("SELECT id FROM playlists WHERE slug = 'weekly_rotation'")
            row = await cur.fetchone()
            if not row:
                return []
            playlist_id = row[0]
            await db.execute("DELETE FROM playlist_items WHERE playlist_id = ?", (playlist_id,))
            for pos, tid in enumerate(deduped):
                await db.execute(
                    """
                    INSERT OR IGNORE INTO playlist_items (playlist_id, track_id, position)
                    SELECT ?, id, ? FROM tracks WHERE id = ? AND is_blacklisted = 0
                    """,
                    (playlist_id, pos, tid),
                )
            await db.commit()
        return await self.get_weekly_playlist()

    async def toggle_weekly_track(self, track_id: int, in_weekly: bool) -> list[dict[str, Any]]:
        async with self._connect() as db:
            cur = await db.execute("SELECT id FROM playlists WHERE slug = 'weekly_rotation'")
            row = await cur.fetchone()
            if not row:
                return []
            playlist_id = row[0]
            if in_weekly:
                await self._add_to_weekly_conn(db, track_id)
            else:
                await db.execute(
                    "DELETE FROM playlist_items WHERE playlist_id = ? AND track_id = ?",
                    (playlist_id, track_id),
                )
            await db.commit()
        return await self.get_weekly_playlist()

    # ------------------------------------------------------------------
    # Play Logs & Effective Ear-Training Counting
    # ------------------------------------------------------------------

    @staticmethod
    def is_effective_listen(
        listened_sec: float,
        duration_sec: float,
        *,
        mode: str = "audio",
        min_ratio: float = 0.50,
        min_sec: float = 15.0,
    ) -> bool:
        """Determine whether a playback session counts as an effective ear-training listen."""
        if listened_sec <= 0:
            return False
        if mode == "tts_recite":
            # Poem TTS recitation is typically 8-20s; >= 4s or >= 50% counts
            return listened_sec >= 4.0 or (duration_sec > 0 and listened_sec >= duration_sec * min_ratio)
        if duration_sec > 0 and duration_sec < min_sec:
            return listened_sec >= max(3.0, duration_sec * min_ratio)
        if listened_sec >= min_sec:
            return True
        if duration_sec > 0 and listened_sec >= duration_sec * min_ratio:
            return True
        return False

    async def record_play_log(
        self,
        *,
        track_id: int,
        mode: str,
        listened_sec: float,
        duration_sec: float = 0.0,
        min_ratio: float = 0.50,
        min_sec: float = 15.0,
    ) -> dict[str, Any]:
        completed = self.is_effective_listen(
            listened_sec,
            duration_sec,
            mode=mode,
            min_ratio=min_ratio,
            min_sec=min_sec,
        )
        async with self._connect() as db:
            cur = await db.execute(
                """
                INSERT INTO play_logs (track_id, mode, listened_sec, completed)
                VALUES (?, ?, ?, ?)
                """,
                (track_id, mode, float(listened_sec), 1 if completed else 0),
            )
            log_id = int(cur.lastrowid)
            if completed:
                await db.execute(
                    """
                    UPDATE tracks
                    SET play_count = play_count + 1,
                        last_played_at = datetime('now', 'localtime')
                    WHERE id = ?
                    """,
                    (track_id,),
                )
            await db.commit()
        return {
            "id": log_id,
            "track_id": track_id,
            "mode": mode,
            "listened_sec": round(listened_sec, 1),
            "completed": completed,
        }

    # ------------------------------------------------------------------
    # Toddler Moments (Auto Utterances & Manual Recordings)
    # ------------------------------------------------------------------

    async def create_moment(
        self,
        *,
        moment_type: str,
        transcript: str = "",
        track_id: int | None = None,
        audio_clip_path: str | None = None,
        duration_sec: float = 0.0,
        note: str = "",
    ) -> dict[str, Any]:
        async with self._connect() as db:
            cur = await db.execute(
                """
                INSERT INTO toddler_moments (
                    track_id, moment_type, transcript, audio_clip_path, duration_sec, note
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    track_id,
                    moment_type,
                    transcript.strip(),
                    audio_clip_path,
                    float(duration_sec),
                    note.strip(),
                ),
            )
            moment_id = int(cur.lastrowid)
            if track_id is not None:
                await db.execute(
                    "UPDATE tracks SET utterance_count = utterance_count + 1 WHERE id = ?",
                    (track_id,),
                )
            await db.commit()
        moment = await self.get_moment(moment_id)
        assert moment is not None
        return moment

    async def get_moment(self, moment_id: int) -> dict[str, Any] | None:
        async with self._connect() as db:
            db.row_factory = aiosqlite.Row
            cur = await db.execute(
                """
                SELECT m.*, t.title AS track_title, t.category AS track_category
                FROM toddler_moments m
                LEFT JOIN tracks t ON t.id = m.track_id
                WHERE m.id = ?
                """,
                (moment_id,),
            )
            row = await cur.fetchone()
            if not row:
                return None
            item = dict(row)
            item["is_starred"] = bool(item["is_starred"])
            return item

    async def list_moments(
        self,
        *,
        limit: int = 50,
        starred_only: bool = False,
        track_id: int | None = None,
    ) -> list[dict[str, Any]]:
        clauses = []
        params: list[Any] = []
        if starred_only:
            clauses.append("m.is_starred = 1")
        if track_id is not None:
            clauses.append("m.track_id = ?")
            params.append(track_id)
        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(limit)
        async with self._connect() as db:
            db.row_factory = aiosqlite.Row
            cur = await db.execute(
                f"""
                SELECT m.*, t.title AS track_title, t.category AS track_category
                FROM toddler_moments m
                LEFT JOIN tracks t ON t.id = m.track_id
                {where_sql}
                ORDER BY m.recorded_at DESC, m.id DESC
                LIMIT ?
                """,
                params,
            )
            rows = await cur.fetchall()
            out = []
            for r in rows:
                item = dict(r)
                item["is_starred"] = bool(item["is_starred"])
                out.append(item)
            return out

    async def update_moment(
        self,
        moment_id: int,
        *,
        note: str | None = None,
        is_starred: bool | None = None,
        track_id: int | None = None,
    ) -> dict[str, Any] | None:
        updates: dict[str, Any] = {}
        if note is not None:
            updates["note"] = note.strip()
        if is_starred is not None:
            updates["is_starred"] = 1 if is_starred else 0
        if track_id is not None:
            updates["track_id"] = track_id
        if not updates:
            return await self.get_moment(moment_id)
        set_sql = ", ".join(f"{k} = ?" for k in updates)
        params = list(updates.values()) + [moment_id]
        async with self._connect() as db:
            await db.execute(f"UPDATE toddler_moments SET {set_sql} WHERE id = ?", params)
            await db.commit()
        return await self.get_moment(moment_id)

    async def delete_moment(self, moment_id: int) -> dict[str, Any] | None:
        existing = await self.get_moment(moment_id)
        if not existing:
            return None
        async with self._connect() as db:
            await db.execute("DELETE FROM toddler_moments WHERE id = ?", (moment_id,))
            await db.commit()
        return existing

    # ------------------------------------------------------------------
    # Stats Summary
    # ------------------------------------------------------------------

    async def get_stats_summary(self, days: int = 7) -> dict[str, Any]:
        async with self._connect() as db:
            db.row_factory = aiosqlite.Row
            cur = await db.execute(
                """
                SELECT COUNT(*) AS effective_plays,
                       COALESCE(SUM(listened_sec), 0) AS total_listened_sec,
                       COUNT(DISTINCT track_id) AS unique_tracks
                FROM play_logs
                WHERE completed = 1
                  AND played_at >= datetime('now', 'localtime', ?)
                """,
                (f"-{days} days",),
            )
            week_row = dict(await cur.fetchone())

            cur_top = await db.execute(
                """
                SELECT t.id, t.title, t.category, t.play_count, t.utterance_count,
                       t.last_played_at,
                       COUNT(pl.id) AS recent_plays
                FROM tracks t
                LEFT JOIN play_logs pl
                  ON pl.track_id = t.id
                 AND pl.completed = 1
                 AND pl.played_at >= datetime('now', 'localtime', ?)
                WHERE t.is_blacklisted = 0
                  AND (t.play_count > 0 OR t.utterance_count > 0)
                GROUP BY t.id
                ORDER BY recent_plays DESC, t.play_count DESC, t.utterance_count DESC
                LIMIT 12
                """,
                (f"-{days} days",),
            )
            top_tracks = [dict(r) for r in await cur_top.fetchall()]

            cur_moments = await db.execute(
                """
                SELECT COUNT(*) AS total_moments,
                       SUM(CASE WHEN recorded_at >= datetime('now', 'localtime', ?) THEN 1 ELSE 0 END) AS recent_moments
                FROM toddler_moments
                """,
                (f"-{days} days",),
            )
            moment_row = dict(await cur_moments.fetchone())

            return {
                "window_days": days,
                "recent_effective_plays": int(week_row["effective_plays"] or 0),
                "recent_listened_minutes": round(float(week_row["total_listened_sec"] or 0.0) / 60.0, 1),
                "recent_unique_tracks": int(week_row["unique_tracks"] or 0),
                "total_moments": int(moment_row["total_moments"] or 0),
                "recent_moments": int(moment_row["recent_moments"] or 0),
                "top_tracks": top_tracks,
            }

    # ------------------------------------------------------------------
    # Persisted App Settings
    # ------------------------------------------------------------------

    async def get_all_settings(self) -> dict[str, Any]:
        async with self._connect() as db:
            db.row_factory = aiosqlite.Row
            cur = await db.execute("SELECT key, value_json FROM app_settings")
            out: dict[str, Any] = {}
            for row in await cur.fetchall():
                try:
                    out[row["key"]] = json.loads(row["value_json"])
                except json.JSONDecodeError:
                    out[row["key"]] = row["value_json"]
            return out

    async def set_settings(self, updates: dict[str, Any]) -> dict[str, Any]:
        async with self._connect() as db:
            for k, v in updates.items():
                await db.execute(
                    """
                    INSERT INTO app_settings (key, value_json, updated_at)
                    VALUES (?, ?, datetime('now', 'localtime'))
                    ON CONFLICT(key) DO UPDATE SET
                        value_json = excluded.value_json,
                        updated_at = excluded.updated_at
                    """,
                    (k, json.dumps(v, ensure_ascii=False)),
                )
            await db.commit()
        return await self.get_all_settings()

    # ------------------------------------------------------------------
    # Enrolled Family Speakers (Voiceprint Profiles)
    # ------------------------------------------------------------------

    @staticmethod
    def _encode_embedding(embedding: Any) -> bytes | None:
        if embedding is None:
            return None
        vec = normalize_embedding(embedding)
        if vec is None:
            raise ValueError("声纹向量无效（不能为空或零向量）")
        return vec.astype(np.float32).tobytes()

    @staticmethod
    def _decode_embedding(blob: Any) -> list[float] | None:
        if blob is None:
            return None
        try:
            if isinstance(blob, (bytes, bytearray, memoryview)):
                arr = np.frombuffer(bytes(blob), dtype=np.float32)
            else:
                arr = np.asarray(blob, dtype=np.float32)
            if arr.size == 0:
                return None
            return [float(x) for x in arr.ravel().tolist()]
        except Exception:
            return None

    @classmethod
    def _speaker_row_to_dict(cls, row: aiosqlite.Row | None) -> dict[str, Any] | None:
        if row is None:
            return None
        item = dict(row)
        item["id"] = int(item["id"])
        item["name"] = str(item.get("name") or "")
        item["role"] = str(item.get("role") or "")
        item["sample_count"] = int(item.get("sample_count") or 0)
        item["embedding"] = cls._decode_embedding(item.get("embedding"))
        return item

    @staticmethod
    def _validate_speaker_fields(name: str, role: str) -> tuple[str, str]:
        clean_name = str(name or "").strip()
        if not clean_name:
            raise ValueError("成员名称不能为空")
        if len(clean_name) > _SPEAKER_NAME_MAX_LEN:
            raise ValueError(f"成员名称过长（最多 {_SPEAKER_NAME_MAX_LEN} 字）")
        clean_role = normalize_role_name(role)
        if clean_role not in SPEAKER_ROLES:
            raise ValueError(f"成员角色无效，可选值：{'/'.join(SPEAKER_ROLES)}")
        return clean_name, clean_role

    async def create_speaker(
        self,
        *,
        name: str,
        role: str = "adult",
        embedding: Any = None,
    ) -> dict[str, Any]:
        clean_name, clean_role = self._validate_speaker_fields(name, role)
        blob = self._encode_embedding(embedding)
        sample_count = 1 if blob is not None else 0
        async with self._connect() as db:
            cur = await db.execute(
                """
                INSERT INTO speakers (name, role, embedding, sample_count)
                VALUES (?, ?, ?, ?)
                """,
                (clean_name, clean_role, blob, sample_count),
            )
            speaker_id = int(cur.lastrowid)
            await db.commit()
        created = await self.get_speaker(speaker_id)
        assert created is not None
        return created

    async def get_speaker(self, speaker_id: int) -> dict[str, Any] | None:
        async with self._connect() as db:
            db.row_factory = aiosqlite.Row
            cur = await db.execute("SELECT * FROM speakers WHERE id = ?", (int(speaker_id),))
            return self._speaker_row_to_dict(await cur.fetchone())

    async def list_speakers(self) -> list[dict[str, Any]]:
        async with self._connect() as db:
            db.row_factory = aiosqlite.Row
            cur = await db.execute("SELECT * FROM speakers ORDER BY id ASC")
            rows = await cur.fetchall()
        return [item for item in (self._speaker_row_to_dict(r) for r in rows) if item is not None]

    async def add_speaker_sample(self, speaker_id: int, embedding: Any) -> dict[str, Any] | None:
        """Fold a new utterance embedding into the speaker's running average template."""
        if normalize_embedding(embedding) is None:
            raise ValueError("声纹向量无效（不能为空或零向量）")
        async with self._connect() as db:
            db.row_factory = aiosqlite.Row
            cur = await db.execute("SELECT * FROM speakers WHERE id = ?", (int(speaker_id),))
            row = await cur.fetchone()
            if row is None:
                return None
            existing = self._decode_embedding(row["embedding"])
            count = int(row["sample_count"] or 0)
            blended = average_embeddings(existing, embedding, existing_count=count)
            if blended is None:
                raise ValueError("声纹向量无效（不能为空或零向量）")
            blob = blended.astype(np.float32).tobytes()
            await db.execute(
                """
                UPDATE speakers
                SET embedding = ?,
                    sample_count = ?,
                    updated_at = datetime('now', 'localtime')
                WHERE id = ?
                """,
                (blob, count + 1, int(speaker_id)),
            )
            await db.commit()
        return await self.get_speaker(speaker_id)

    async def delete_speaker(self, speaker_id: int) -> bool:
        async with self._connect() as db:
            cur = await db.execute("DELETE FROM speakers WHERE id = ?", (int(speaker_id),))
            await db.commit()
            return cur.rowcount > 0

    # ------------------------------------------------------------------
    # opencode Bridge Tasks (audit + status)
    # ------------------------------------------------------------------

    @staticmethod
    def _opencode_task_row_to_dict(row: aiosqlite.Row | None) -> dict[str, Any] | None:
        if row is None:
            return None
        item = dict(row)
        item["id"] = int(item["id"])
        item["diagnosis_only"] = bool(item.get("diagnosis_only"))
        item["no_commit"] = bool(item.get("no_commit"))
        raw_tests = item.get("tests_passed")
        try:
            tests_value = -1 if raw_tests is None else int(raw_tests)
        except (TypeError, ValueError):
            tests_value = -1
        item["tests_passed"] = None if tests_value < 0 else bool(tests_value)
        raw_changed = item.get("changed_files_json") or "[]"
        try:
            parsed = json.loads(raw_changed)
            item["changed_files"] = parsed if isinstance(parsed, list) else []
        except (TypeError, ValueError):
            item["changed_files"] = []
        item.pop("changed_files_json", None)
        if item.get("requester_speaker_id") is not None:
            try:
                item["requester_speaker_id"] = int(item["requester_speaker_id"])
            except (TypeError, ValueError):
                item["requester_speaker_id"] = None
        return item

    async def create_opencode_task(
        self,
        *,
        requester_speaker_id: int | None = None,
        requester_role: str = "",
        requester_name: str = "",
        requester_kind: str = "",
        transcript: str = "",
        task: str = "",
        confirmation_text: str = "",
        repo_key: str = "",
        repo_path: str = "",
        diagnosis_only: bool = False,
        no_commit: bool = False,
        status: str = "pending_confirmation",
    ) -> int:
        async with self._connect() as db:
            cur = await db.execute(
                """
                INSERT INTO opencode_tasks (
                    requester_speaker_id, requester_role, requester_name, requester_kind,
                    transcript, task, confirmation_text, repo_key, repo_path,
                    diagnosis_only, no_commit, status
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    requester_speaker_id,
                    requester_role,
                    requester_name,
                    requester_kind,
                    transcript,
                    task,
                    confirmation_text,
                    repo_key,
                    repo_path,
                    1 if diagnosis_only else 0,
                    1 if no_commit else 0,
                    status,
                ),
            )
            task_id = int(cur.lastrowid)
            await db.commit()
            return task_id

    async def get_opencode_task(self, task_id: int) -> dict[str, Any] | None:
        async with self._connect() as db:
            db.row_factory = aiosqlite.Row
            cur = await db.execute(
                "SELECT * FROM opencode_tasks WHERE id = ?", (int(task_id),)
            )
            return self._opencode_task_row_to_dict(await cur.fetchone())

    async def list_opencode_tasks(
        self,
        limit: int = 50,
        *,
        status: str | None = None,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if status:
            clauses.append("status = ?")
            params.append(status)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(max(1, int(limit)))
        async with self._connect() as db:
            db.row_factory = aiosqlite.Row
            cur = await db.execute(
                f"SELECT * FROM opencode_tasks {where} ORDER BY id DESC LIMIT ?",
                params,
            )
            rows = await cur.fetchall()
        return [item for item in (self._opencode_task_row_to_dict(r) for r in rows) if item is not None]

    async def get_active_opencode_task(self) -> dict[str, Any] | None:
        async with self._connect() as db:
            db.row_factory = aiosqlite.Row
            cur = await db.execute(
                """
                SELECT * FROM opencode_tasks
                WHERE status IN ('queued', 'running')
                ORDER BY id DESC LIMIT 1
                """
            )
            return self._opencode_task_row_to_dict(await cur.fetchone())

    async def update_opencode_task(
        self, task_id: int, **updates: Any
    ) -> dict[str, Any] | None:
        allowed = {
            "status",
            "result_summary",
            "error",
            "log_path",
            "confirmation_text",
            "confirmed_at",
            "finished_at",
            "task",
            "repo_path",
        }
        sets: list[str] = []
        params: list[Any] = []
        for key, value in updates.items():
            if key == "changed_files":
                sets.append("changed_files_json = ?")
                params.append(json.dumps(list(value or []), ensure_ascii=False))
            elif key == "tests_passed":
                sets.append("tests_passed = ?")
                params.append(-1 if value is None else (1 if value else 0))
            elif key in allowed:
                sets.append(f"{key} = ?")
                params.append(value)
        if not sets:
            return await self.get_opencode_task(task_id)
        sets.append("updated_at = datetime('now', 'localtime')")
        params.append(int(task_id))
        async with self._connect() as db:
            await db.execute(
                f"UPDATE opencode_tasks SET {', '.join(sets)} WHERE id = ?", params
            )
            await db.commit()
        return await self.get_opencode_task(task_id)

    # ------------------------------------------------------------------
    # Dialogue Logs (Full traceability for adult & toddler Q&A)
    # ------------------------------------------------------------------

    async def log_dialogue(
        self,
        *,
        source: str,
        transcript: str,
        route: str,
        reply_text: str = "",
        tool_calls: list[dict[str, Any]] | None = None,
        latency_ms: int = 0,
        speaker_kind: str = "",
        model_id: str = "",
        used_fallback: bool = False,
        error: str = "",
        meta: dict[str, Any] | None = None,
        created_at: str | None = None,
        status: str = "ok",
        reason: str = "",
        speaker_id: int | None = None,
        speaker_role: str = "",
        speaker_name: str = "",
    ) -> int:
        if not speaker_kind and ":" in source:
            speaker_kind = source.rsplit(":", 1)[-1]
        async with self._connect() as db:
            await self._ensure_dialogue_gate_columns(db)
            cur = await db.execute(
                """
                INSERT INTO dialogue_logs (
                    source, speaker_kind, transcript, route, reply_text, tool_calls_json,
                    model_id, used_fallback, error, meta_json, latency_ms, status, reason,
                    speaker_id, speaker_role, speaker_name
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    source,
                    speaker_kind,
                    transcript,
                    route,
                    reply_text,
                    json.dumps(tool_calls or [], ensure_ascii=False, default=str),
                    model_id,
                    1 if used_fallback else 0,
                    error,
                    json.dumps(meta or {}, ensure_ascii=False, default=str),
                    int(latency_ms),
                    status,
                    reason,
                    speaker_id,
                    speaker_role,
                    speaker_name,
                ),
            )
            log_id = int(cur.lastrowid)
            if created_at:
                await db.execute(
                    "UPDATE dialogue_logs SET created_at = ? WHERE id = ?",
                    (created_at, log_id),
                )
            await db.commit()
            return log_id

    async def list_dialogues(
        self,
        limit: int = 50,
        *,
        speaker_kind: str | None = None,
        route: str | None = None,
        search: str | None = None,
        status: str | None = None,
        reason: str | None = None,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if speaker_kind:
            clauses.append("speaker_kind = ?")
            params.append(speaker_kind)
        if route:
            clauses.append("route = ?")
            params.append(route)
        if search:
            like = f"%{search.strip()}%"
            clauses.append("(transcript LIKE ? OR reply_text LIKE ?)")
            params.extend([like, like])
        if status:
            clauses.append("status = ?")
            params.append(status)
        if reason:
            clauses.append("reason = ?")
            params.append(reason)
        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(max(1, min(200, limit)))
        async with self._connect() as db:
            await self._ensure_dialogue_gate_columns(db)
            db.row_factory = aiosqlite.Row
            cur = await db.execute(
                f"SELECT * FROM dialogue_logs {where_sql} ORDER BY id DESC LIMIT ?",
                params,
            )
            rows = await cur.fetchall()
            out = []
            for r in rows:
                item = dict(r)
                try:
                    item["tool_calls"] = json.loads(item.pop("tool_calls_json", "[]"))
                except (json.JSONDecodeError, TypeError):
                    item["tool_calls"] = []
                try:
                    item["meta"] = json.loads(item.pop("meta_json", "{}"))
                except (json.JSONDecodeError, TypeError):
                    item["meta"] = {}
                item["used_fallback"] = bool(item.get("used_fallback"))
                out.append(item)
            return out

    async def list_dialogue_history(
        self,
        *,
        speaker_kind: str | None = None,
        limit_turns: int = 3,
        max_age_hours: int = 24,
    ) -> list[dict[str, str]]:
        """Return recent LLM/date/play turns in chronological order (optionally filtered by speaker_kind)."""
        if limit_turns <= 0:
            return []
        clauses = [
            "transcript != ''",
            "reply_text != ''",
            "used_fallback = 0",
            "status != 'dropped'",
            "route IN ('llm', 'fast:datetime', 'fast:play_track', 'fast:play_artist_queue')",
        ]
        params: list[Any] = []
        if speaker_kind:
            clauses.append("speaker_kind = ?")
            params.append(speaker_kind)
        if max_age_hours > 0:
            clauses.append("created_at >= datetime('now', 'localtime', ?)")
            params.append(f"-{int(max_age_hours)} hours")
        params.append(max(1, min(20, int(limit_turns))))
        sql = (
            "SELECT transcript, reply_text FROM dialogue_logs "
            f"WHERE {' AND '.join(clauses)} ORDER BY id DESC LIMIT ?"
        )
        async with self._connect() as db:
            await self._ensure_dialogue_gate_columns(db)
            db.row_factory = aiosqlite.Row
            cur = await db.execute(sql, params)
            rows = await cur.fetchall()
        turns = [
            {
                "transcript": str(r["transcript"] or "")[:500],
                "reply_text": str(r["reply_text"] or "")[:500],
            }
            for r in reversed(rows)
        ]
        return turns

    # ------------------------------------------------------------------
    # Reminders & Reminder Events
    # ------------------------------------------------------------------

    async def create_reminder(
        self,
        *,
        title: str,
        due_date: str,
        due_time: str = "",
        location: str = "",
        notes: str = "",
        importance: str = "normal",
        status: str = "pending_confirmation",
        source: str = "voice",
    ) -> dict[str, Any]:
        async with self._connect() as db:
            cur = await db.execute(
                """
                INSERT INTO reminders (
                    title, location, notes, due_date, due_time, importance, status, source
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    title.strip(),
                    location.strip(),
                    notes.strip(),
                    due_date.strip(),
                    due_time.strip(),
                    importance,
                    status,
                    source,
                ),
            )
            reminder_id = int(cur.lastrowid)
            await db.commit()
        created = await self.get_reminder(reminder_id)
        assert created is not None
        return created

    async def get_reminder(self, reminder_id: int) -> dict[str, Any] | None:
        async with self._connect() as db:
            db.row_factory = aiosqlite.Row
            cur = await db.execute("SELECT * FROM reminders WHERE id = ?", (reminder_id,))
            return _row_to_dict(await cur.fetchone())

    async def get_latest_pending_reminder(self) -> dict[str, Any] | None:
        async with self._connect() as db:
            db.row_factory = aiosqlite.Row
            cur = await db.execute(
                "SELECT * FROM reminders WHERE status = 'pending_confirmation' ORDER BY id DESC LIMIT 1"
            )
            return _row_to_dict(await cur.fetchone())

    async def list_reminders(
        self,
        *,
        status: str | list[str] | tuple[str, ...] | None = None,
        date: str | None = None,
        limit: int = 200,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if status:
            if isinstance(status, (list, tuple, set)):
                statuses = list(status)
                placeholders = ",".join("?" for _ in statuses)
                clauses.append(f"status IN ({placeholders})")
                params.extend(statuses)
            else:
                clauses.append("status = ?")
                params.append(status)
        if date:
            clauses.append("due_date = ?")
            params.append(date)
        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(max(1, min(500, int(limit))))
        async with self._connect() as db:
            db.row_factory = aiosqlite.Row
            cur = await db.execute(
                f"""
                SELECT * FROM reminders
                {where_sql}
                ORDER BY due_date ASC,
                         CASE WHEN due_time = '' THEN 1 ELSE 0 END ASC,
                         due_time ASC,
                         id ASC
                LIMIT ?
                """,
                params,
            )
            rows = await cur.fetchall()
            return [dict(r) for r in rows]

    async def update_reminder(self, reminder_id: int, updates: dict[str, Any]) -> dict[str, Any] | None:
        existing = await self.get_reminder(reminder_id)
        if existing is None:
            return None
        allowed = {
            "title",
            "location",
            "notes",
            "due_date",
            "due_time",
            "importance",
            "status",
            "source",
            "completed_at",
        }
        fields = {k: v for k, v in updates.items() if k in allowed and v is not None}
        if not fields:
            return existing
        if "title" in fields:
            fields["title"] = str(fields["title"]).strip()
        if "location" in fields:
            fields["location"] = str(fields["location"]).strip()
        if "notes" in fields:
            fields["notes"] = str(fields["notes"]).strip()
        if "due_date" in fields:
            fields["due_date"] = str(fields["due_date"]).strip()
        if "due_time" in fields:
            fields["due_time"] = str(fields["due_time"]).strip()
        set_sql = ", ".join(f"{k} = ?" for k in fields)
        params = list(fields.values()) + [reminder_id]
        async with self._connect() as db:
            await db.execute(
                f"UPDATE reminders SET {set_sql}, updated_at = datetime('now', 'localtime') WHERE id = ?",
                params,
            )
            await db.commit()
        return await self.get_reminder(reminder_id)

    async def delete_reminder(self, reminder_id: int) -> bool:
        async with self._connect() as db:
            await db.execute("DELETE FROM reminder_events WHERE reminder_id = ?", (reminder_id,))
            cur = await db.execute("DELETE FROM reminders WHERE id = ?", (reminder_id,))
            await db.commit()
            return cur.rowcount > 0

    async def complete_reminder(
        self,
        reminder_id: int,
        *,
        completed_at: str | None = None,
    ) -> dict[str, Any] | None:
        existing = await self.get_reminder(reminder_id)
        if existing is None:
            return None
        stamp = completed_at or datetime.now().astimezone().strftime("%Y-%m-%dT%H:%M:%S")
        async with self._connect() as db:
            await db.execute(
                """
                UPDATE reminders
                SET status = 'completed',
                    completed_at = ?,
                    updated_at = datetime('now', 'localtime')
                WHERE id = ?
                """,
                (stamp, reminder_id),
            )
            await db.execute(
                """
                UPDATE reminder_events
                SET status = 'cancelled'
                WHERE reminder_id = ? AND status = 'pending'
                """,
                (reminder_id,),
            )
            await db.commit()
        return await self.get_reminder(reminder_id)

    async def list_reminder_events(
        self,
        reminder_id: int,
        *,
        status: str | None = None,
    ) -> list[dict[str, Any]]:
        clauses = ["reminder_id = ?"]
        params: list[Any] = [reminder_id]
        if status:
            clauses.append("status = ?")
            params.append(status)
        async with self._connect() as db:
            db.row_factory = aiosqlite.Row
            cur = await db.execute(
                f"""
                SELECT * FROM reminder_events
                WHERE {' AND '.join(clauses)}
                ORDER BY planned_at ASC, id ASC
                """,
                params,
            )
            rows = await cur.fetchall()
            return [dict(r) for r in rows]

    async def get_reminder_event(self, event_id: int) -> dict[str, Any] | None:
        async with self._connect() as db:
            db.row_factory = aiosqlite.Row
            cur = await db.execute("SELECT * FROM reminder_events WHERE id = ?", (event_id,))
            return _row_to_dict(await cur.fetchone())

    async def create_reminder_events(
        self,
        reminder_id: int,
        events: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        created: list[dict[str, Any]] = []
        async with self._connect() as db:
            for event in events:
                cur = await db.execute(
                    """
                    INSERT INTO reminder_events (reminder_id, planned_at, kind, status)
                    VALUES (?, ?, ?, ?)
                    """,
                    (
                        reminder_id,
                        str(event.get("planned_at") or ""),
                        str(event.get("kind") or "advance"),
                        str(event.get("status") or "pending"),
                    ),
                )
                event_id = int(cur.lastrowid)
                created.append(
                    {
                        "id": event_id,
                        "reminder_id": reminder_id,
                        "planned_at": str(event.get("planned_at") or ""),
                        "kind": str(event.get("kind") or "advance"),
                        "status": str(event.get("status") or "pending"),
                        "sent_at": "",
                        "acknowledged_at": "",
                    }
                )
            await db.commit()
        return created

    async def cancel_pending_reminder_events(self, reminder_id: int) -> int:
        async with self._connect() as db:
            cur = await db.execute(
                """
                UPDATE reminder_events
                SET status = 'cancelled'
                WHERE reminder_id = ? AND status = 'pending'
                """,
                (reminder_id,),
            )
            await db.commit()
            return int(cur.rowcount)

    async def mark_reminder_event_sent(self, event_id: int, *, sent_at: str | None = None) -> dict[str, Any] | None:
        stamp = sent_at or datetime.now().astimezone().strftime("%Y-%m-%dT%H:%M:%S")
        async with self._connect() as db:
            await db.execute(
                "UPDATE reminder_events SET status = 'sent', sent_at = ? WHERE id = ?",
                (stamp, event_id),
            )
            await db.commit()
        return await self.get_reminder_event(event_id)

    async def mark_reminder_event_acknowledged(
        self,
        event_id: int,
        *,
        acknowledged_at: str | None = None,
    ) -> dict[str, Any] | None:
        stamp = acknowledged_at or datetime.now().astimezone().strftime("%Y-%m-%dT%H:%M:%S")
        async with self._connect() as db:
            await db.execute(
                "UPDATE reminder_events SET status = 'acknowledged', acknowledged_at = ? WHERE id = ?",
                (stamp, event_id),
            )
            await db.commit()
        return await self.get_reminder_event(event_id)

    async def revert_reminder_event_to_pending(self, event_id: int) -> dict[str, Any] | None:
        async with self._connect() as db:
            await db.execute(
                "UPDATE reminder_events SET status = 'pending', sent_at = '' WHERE id = ?",
                (event_id,),
            )
            await db.commit()
        return await self.get_reminder_event(event_id)

    # ------------------------------------------------------------------
    # Adult Activity (for reminder rare-user heuristics)
    # ------------------------------------------------------------------

    async def get_adult_activity(self, now: datetime | None = None) -> dict[str, Any]:
        """Return distinct recent adult dialogue days and days since last adult turn."""
        now_dt = now or datetime.now().astimezone()
        today = now_dt.date()
        window_start = today - timedelta(days=6)
        async with self._connect() as db:
            db.row_factory = aiosqlite.Row
            cur = await db.execute(
                """
                SELECT DISTINCT substr(created_at, 1, 10) AS day
                FROM dialogue_logs
                WHERE speaker_kind = 'adult' AND created_at != ''
                """
            )
            rows = await cur.fetchall()
        days: list[date] = []
        for row in rows:
            raw = str(row["day"] or "").strip()
            if not raw:
                continue
            try:
                parsed = date.fromisoformat(raw)
            except ValueError:
                continue
            days.append(parsed)
        active_days_7d = sum(1 for d in days if window_start <= d <= today)
        past_days = [d for d in days if d <= today]
        if past_days:
            last_adult_date = max(past_days)
            days_since_last = (today - last_adult_date).days
        else:
            last_adult_date = None
            days_since_last = 999
        return {
            "active_days_7d": active_days_7d,
            "days_since_last": days_since_last,
            "last_adult_date": last_adult_date.isoformat() if last_adult_date else "",
        }
