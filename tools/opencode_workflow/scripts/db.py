"""SQLite state store for the workflow controller."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

from platform_utils import now_iso

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS tickets (
    id TEXT PRIMARY KEY,
    status TEXT NOT NULL,
    autonomy_mode TEXT,
    generation INTEGER NOT NULL DEFAULT 0,
    review_round INTEGER NOT NULL DEFAULT 0,
    dev_attempts INTEGER NOT NULL DEFAULT 0,
    merge_retries INTEGER NOT NULL DEFAULT 0,
    cycle INTEGER NOT NULL DEFAULT 0,
    plan_review_level TEXT,
    redesign_strategy TEXT,
    last_verdict TEXT,
    pause_reason TEXT,
    owner_role TEXT,
    worker_pid INTEGER,
    worker_pgid INTEGER,
    lease_until TEXT,
    worktree_path TEXT,
    branch_name TEXT,
    pr_number INTEGER,
    pr_url TEXT,
    head_sha TEXT,
    merge_commit TEXT,
    spec_hash TEXT,
    worker_failures INTEGER NOT NULL DEFAULT 0,
    paused INTEGER NOT NULL DEFAULT 0,
    title TEXT,
    ticket_dir TEXT,
    version INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS events (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    ticket_id TEXT NOT NULL,
    ts TEXT NOT NULL,
    from_status TEXT,
    to_status TEXT,
    actor TEXT NOT NULL,
    event_type TEXT NOT NULL,
    detail_json TEXT
);

CREATE TABLE IF NOT EXISTS controller_state (
    key TEXT PRIMARY KEY,
    value TEXT
);
"""

TICKET_FIELDS = [
    "status",
    "autonomy_mode",
    "generation",
    "review_round",
    "dev_attempts",
    "merge_retries",
    "cycle",
    "plan_review_level",
    "redesign_strategy",
    "last_verdict",
    "pause_reason",
    "owner_role",
    "worker_pid",
    "worker_pgid",
    "lease_until",
    "worktree_path",
    "branch_name",
    "pr_number",
    "pr_url",
    "head_sha",
    "merge_commit",
    "spec_hash",
    "worker_failures",
    "paused",
    "title",
    "ticket_dir",
]


class StateDB:
    def __init__(self, path: Path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(path), timeout=5.0)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute("PRAGMA busy_timeout=5000")
        self.conn.execute("PRAGMA foreign_keys=ON")
        self.conn.executescript(SCHEMA_SQL)
        self.conn.commit()

    def close(self) -> None:
        try:
            self.conn.commit()
        finally:
            self.conn.close()

    @staticmethod
    def _row(row: sqlite3.Row | None) -> dict[str, Any] | None:
        return dict(row) if row is not None else None

    def get_ticket(self, ticket_id: str) -> dict[str, Any] | None:
        row = self.conn.execute("SELECT * FROM tickets WHERE id = ?", (ticket_id,)).fetchone()
        return self._row(row)

    def list_tickets(self) -> list[dict[str, Any]]:
        rows = self.conn.execute("SELECT * FROM tickets ORDER BY created_at, id").fetchall()
        return [dict(row) for row in rows]

    def create_ticket(self, ticket_id: str, *, title: str | None = None,
                      ticket_dir: str | None = None) -> dict[str, Any]:
        ts = now_iso()
        self.conn.execute(
            """
            INSERT INTO tickets (id, status, title, ticket_dir, created_at, updated_at)
            VALUES (?, 'draft', ?, ?, ?, ?)
            """,
            (ticket_id, title, ticket_dir, ts, ts),
        )
        self.conn.commit()
        created = self.get_ticket(ticket_id)
        assert created is not None
        return created

    def update_ticket(self, ticket_id: str, *, expected_version: int | None = None,
                      **fields: Any) -> dict[str, Any]:
        unknown = [key for key in fields if key not in TICKET_FIELDS]
        if unknown:
            raise ValueError(f"unknown ticket fields: {unknown}")
        ticket = self.get_ticket(ticket_id)
        if ticket is None:
            raise KeyError(ticket_id)
        if expected_version is not None and ticket["version"] != expected_version:
            raise RuntimeError(f"version conflict for {ticket_id}")
        if not fields:
            return ticket
        fields["version"] = ticket["version"] + 1
        fields["updated_at"] = now_iso()
        assignments = ", ".join(f"{key} = ?" for key in fields)
        params = list(fields.values()) + [ticket_id]
        self.conn.execute(f"UPDATE tickets SET {assignments} WHERE id = ?", params)
        self.conn.commit()
        updated = self.get_ticket(ticket_id)
        assert updated is not None
        return updated

    def append_event(
        self,
        ticket_id: str,
        actor: str,
        event_type: str,
        *,
        from_status: str | None = None,
        to_status: str | None = None,
        detail: Any = None,
    ) -> None:
        detail_json = None
        if detail is not None:
            detail_json = json.dumps(detail, ensure_ascii=False, sort_keys=True)
        self.conn.execute(
            """
            INSERT INTO events (ticket_id, ts, from_status, to_status, actor, event_type, detail_json)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (ticket_id, now_iso(), from_status, to_status, actor, event_type, detail_json),
        )
        self.conn.commit()

    def list_events(self, ticket_id: str | None = None, limit: int = 200) -> list[dict[str, Any]]:
        if ticket_id:
            rows = self.conn.execute(
                "SELECT * FROM events WHERE ticket_id = ? ORDER BY seq DESC LIMIT ?",
                (ticket_id, limit),
            ).fetchall()
        else:
            rows = self.conn.execute(
                "SELECT * FROM events ORDER BY seq DESC LIMIT ?", (limit,)
            ).fetchall()
        return [dict(row) for row in reversed(rows)]

    def get_kv(self, key: str, default: str | None = None) -> str | None:
        row = self.conn.execute(
            "SELECT value FROM controller_state WHERE key = ?", (key,)
        ).fetchone()
        return row["value"] if row is not None else default

    def set_kv(self, key: str, value: str | None) -> None:
        if value is None:
            self.conn.execute("DELETE FROM controller_state WHERE key = ?", (key,))
        else:
            self.conn.execute(
                """
                INSERT INTO controller_state (key, value) VALUES (?, ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value
                """,
                (key, value),
            )
        self.conn.commit()

    def delete_kv(self, key: str) -> None:
        self.set_kv(key, None)

    def export_index(self, workflow_dir: Path) -> Path:
        tickets = self.list_tickets()
        counts: dict[str, int] = {}
        summary: list[dict[str, Any]] = []
        for ticket in tickets:
            status = ticket["status"]
            counts[status] = counts.get(status, 0) + 1
            summary.append(
                {
                    "id": ticket["id"],
                    "title": ticket["title"],
                    "status": status,
                    "paused": bool(ticket["paused"]),
                    "generation": ticket["generation"],
                    "review_round": ticket["review_round"],
                    "cycle": ticket["cycle"],
                    "owner_role": ticket["owner_role"],
                    "pause_reason": ticket["pause_reason"],
                    "branch_name": ticket["branch_name"],
                    "pr_url": ticket["pr_url"],
                    "updated_at": ticket["updated_at"],
                }
            )
        payload = {
            "generated_at": now_iso(),
            "workflow_dir": str(workflow_dir),
            "counts": counts,
            "tickets": summary,
        }
        target = workflow_dir / "index.json"
        tmp = target.with_suffix(".json.tmp")
        with tmp.open("w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
        tmp.replace(target)
        return target
