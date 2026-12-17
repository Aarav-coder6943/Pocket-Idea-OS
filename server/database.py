# ============================================================================
# Pocket Idea OS — SQLite storage
# Plain sqlite3 (stdlib) with a thread lock: zero extra dependencies.
# ============================================================================
import json
import sqlite3
import threading
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

import config

_lock = threading.Lock()
_conn: Optional[sqlite3.Connection] = None

SCHEMA = """
CREATE TABLE IF NOT EXISTS ideas (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    request_id    TEXT UNIQUE,            -- device dedupe key (NULL for manual)
    title         TEXT NOT NULL,
    transcript    TEXT NOT NULL DEFAULT '',
    tags          TEXT NOT NULL DEFAULT '[]',   -- JSON array of strings
    status        TEXT NOT NULL DEFAULT 'active', -- active | archived
    processed     INTEGER NOT NULL DEFAULT 0,    -- 0 = unprocessed, 1 = processed
    audio_file    TEXT,                   -- relative path under data/
    duration_ms   INTEGER,
    source        TEXT NOT NULL DEFAULT 'device', -- device | test
    created_at    TEXT NOT NULL,          -- local ISO datetime
    updated_at    TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_ideas_created ON ideas(created_at DESC);
CREATE INDEX IF NOT EXISTS idx_ideas_status  ON ideas(status);
"""


def now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


def init() -> None:
    """Open/create the database. Safe to call more than once."""
    global _conn
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    config.RECORDINGS_DIR.mkdir(parents=True, exist_ok=True)
    with _lock:
        if _conn is None:
            _conn = sqlite3.connect(config.DB_PATH, check_same_thread=False)
            _conn.row_factory = sqlite3.Row
            _conn.executescript(SCHEMA)
            _conn.commit()


def _rows_to_dicts(rows) -> list[dict[str, Any]]:
    out = []
    for r in rows:
        d = dict(r)
        d["tags"] = json.loads(d.get("tags") or "[]")
        d["processed"] = bool(d.get("processed"))
        out.append(d)
    return out


def find_by_request_id(request_id: str) -> Optional[dict[str, Any]]:
    with _lock:
        row = _conn.execute(
            "SELECT * FROM ideas WHERE request_id = ?", (request_id,)
        ).fetchone()
    return _rows_to_dicts([row])[0] if row else None


def create_idea(
    *,
    request_id: Optional[str],
    title: str,
    transcript: str = "",
    audio_file: Optional[str] = None,
    duration_ms: Optional[int] = None,
    source: str = "device",
    processed: bool = False,
) -> dict[str, Any]:
    ts = now_iso()
    with _lock:
        cur = _conn.execute(
            """INSERT INTO ideas
               (request_id, title, transcript, tags, audio_file, duration_ms,
                source, processed, created_at, updated_at)
               VALUES (?, ?, ?, '[]', ?, ?, ?, ?, ?, ?)""",
            (request_id, title, transcript, audio_file, duration_ms,
             source, int(processed), ts, ts),
        )
        _conn.commit()
        idea_id = cur.lastrowid
    return get_idea(idea_id)  # type: ignore[return-value]


def get_idea(idea_id: int) -> Optional[dict[str, Any]]:
    with _lock:
        row = _conn.execute("SELECT * FROM ideas WHERE id = ?", (idea_id,)).fetchone()
    return _rows_to_dicts([row])[0] if row else None


def list_ideas(
    *,
    search: str = "",
    status: str = "",          # "", "active", "archived"
    processed: Optional[bool] = None,  # None = all, False = unprocessed only
    limit: int = 100,
    offset: int = 0,
) -> list[dict[str, Any]]:
    sql = "SELECT * FROM ideas WHERE 1=1"
    args: list[Any] = []
    if status:
        sql += " AND status = ?"
        args.append(status)
    if processed is not None:
        sql += " AND processed = ?"
        args.append(int(processed))
    if search:
        sql += " AND (title LIKE ? OR transcript LIKE ? OR tags LIKE ?)"
        like = f"%{search}%"
        args += [like, like, like]
    sql += " ORDER BY created_at DESC LIMIT ? OFFSET ?"
    args += [limit, offset]
    with _lock:
        rows = _conn.execute(sql, args).fetchall()
    return _rows_to_dicts(rows)


def update_idea(idea_id: int, fields: dict[str, Any]) -> Optional[dict[str, Any]]:
    """Update editable fields. Allowed: title, transcript, tags, status, processed."""
    allowed = {"title", "transcript", "tags", "status", "processed"}
    updates = {k: v for k, v in fields.items() if k in allowed}
    if not updates:
        return get_idea(idea_id)
    if "tags" in updates:
        updates["tags"] = json.dumps(updates["tags"], ensure_ascii=False)
    if "processed" in updates:
        updates["processed"] = int(updates["processed"])
    updates["updated_at"] = now_iso()
    cols = ", ".join(f"{k} = ?" for k in updates)
    with _lock:
        _conn.execute(
            f"UPDATE ideas SET {cols} WHERE id = ?",
            (*updates.values(), idea_id),
        )
        _conn.commit()
    return get_idea(idea_id)


def delete_idea(idea_id: int) -> bool:
    with _lock:
        cur = _conn.execute("DELETE FROM ideas WHERE id = ?", (idea_id,))
        _conn.commit()
    return cur.rowcount > 0


def counts() -> dict[str, int]:
    with _lock:
        total = _conn.execute("SELECT COUNT(*) c FROM ideas").fetchone()["c"]
        unprocessed = _conn.execute(
            "SELECT COUNT(*) c FROM ideas WHERE processed = 0"
        ).fetchone()["c"]
        archived = _conn.execute(
            "SELECT COUNT(*) c FROM ideas WHERE status = 'archived'"
        ).fetchone()["c"]
    return {"total": total, "unprocessed": unprocessed, "archived": archived}
