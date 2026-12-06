"""Independently removable local SQLite calendar & tasks adapter with optional read-only sync."""

from __future__ import annotations

import json
import os
import re
import sqlite3
import time
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import keyring

from bridge.audit import get_audit_logger, redact_text
from bridge.policy import (
    ALLOWLISTED_SERVICES,
    BridgeConfig,
    PolicyViolationError,
    utc_now_iso,
    validate_calendar_sync_url,
)
from bridge.policy_patterns import contains_secret_like_material

VALID_TASK_STATUSES = frozenset({"open", "in_progress", "completed", "cancelled"})
VALID_PRIORITIES = frozenset({"low", "medium", "high"})
TAG_RE = re.compile(r"^[a-z0-9_-]{1,32}$")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

MAX_TITLE_CHARS = 200
MAX_NOTES_CHARS = 2048
MAX_LOCATION_CHARS = 200
MAX_TAGS = 10
MAX_SYNC_BYTES = 512 * 1024
MAX_SYNC_EVENTS = 200

ADAPTER_METADATA = {
    "service_id": "calendar-tasks",
    "owner": ALLOWLISTED_SERVICES["calendar-tasks"].owner,
    "permission_scope": ALLOWLISTED_SERVICES["calendar-tasks"].permission_scope,
    "read_only": True,
}

_MIGRATION_V1 = """
CREATE TABLE IF NOT EXISTS schema_migrations (
    version INTEGER PRIMARY KEY,
    applied_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS tasks (
    task_id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    notes TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL,
    priority TEXT NOT NULL,
    due_at TEXT,
    tags_json TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    completed_at TEXT
);

CREATE INDEX IF NOT EXISTS idx_tasks_status_due
ON tasks(status, due_at);

CREATE TABLE IF NOT EXISTS calendar_events (
    event_id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    location TEXT NOT NULL DEFAULT '',
    start_at TEXT NOT NULL,
    end_at TEXT NOT NULL,
    all_day INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    deleted_at TEXT
);

CREATE INDEX IF NOT EXISTS idx_events_window
ON calendar_events(start_at, deleted_at);

CREATE TABLE IF NOT EXISTS synced_events (
    sync_id TEXT PRIMARY KEY,
    provider TEXT NOT NULL,
    external_id TEXT NOT NULL,
    title TEXT NOT NULL,
    location TEXT NOT NULL DEFAULT '',
    start_at TEXT NOT NULL,
    end_at TEXT NOT NULL,
    all_day INTEGER NOT NULL DEFAULT 0,
    synced_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_synced_events_window
ON synced_events(start_at, provider);
"""


def _check_clean_text(
    value: Any, *, field: str, max_len: int, allow_empty: bool = False
) -> str:
    if not isinstance(value, str):
        raise PolicyViolationError(f"{field} must be a string")
    cleaned = value.strip()
    if not allow_empty and not cleaned:
        raise PolicyViolationError(f"{field} must not be empty")
    if len(cleaned) > max_len:
        raise PolicyViolationError(f"{field} exceeds {max_len} characters")
    if any(ord(ch) < 32 and ch not in {"\n", "\t"} for ch in cleaned):
        raise PolicyViolationError(f"{field} contains prohibited control characters")
    if contains_secret_like_material(cleaned):
        raise PolicyViolationError(f"Secret-like content prohibited in {field}")
    return cleaned


def validate_title(title: Any) -> str:
    """Validate task/event title."""
    return _check_clean_text(title, field="title", max_len=MAX_TITLE_CHARS, allow_empty=False)


def validate_notes(notes: Any, *, field: str = "notes") -> str:
    """Validate optional notes or description text."""
    if notes is None:
        return ""
    return _check_clean_text(notes, field=field, max_len=MAX_NOTES_CHARS, allow_empty=True)


def validate_location(location: Any) -> str:
    """Validate optional event location."""
    if location is None:
        return ""
    return _check_clean_text(
        location, field="location", max_len=MAX_LOCATION_CHARS, allow_empty=True
    )


def validate_task_status(status: Any) -> str:
    """Validate task status enum."""
    if not isinstance(status, str) or status.strip().lower() not in VALID_TASK_STATUSES:
        raise PolicyViolationError(f"status must be one of {sorted(VALID_TASK_STATUSES)}")
    return status.strip().lower()


def validate_priority(priority: Any) -> str:
    """Validate task priority enum."""
    if not isinstance(priority, str) or priority.strip().lower() not in VALID_PRIORITIES:
        raise PolicyViolationError(f"priority must be one of {sorted(VALID_PRIORITIES)}")
    return priority.strip().lower()


def validate_tags(tags: Any) -> list[str]:
    """Validate bounded list of safe lowercase tags."""
    if tags is None:
        return []
    if not isinstance(tags, list):
        raise PolicyViolationError("tags must be a list of strings")
    if len(tags) > MAX_TAGS:
        raise PolicyViolationError(f"tags cannot exceed {MAX_TAGS} entries")
    cleaned: list[str] = []
    seen: set[str] = set()
    for item in tags:
        if not isinstance(item, str) or not TAG_RE.fullmatch(item.strip()):
            raise PolicyViolationError("Each tag must match ^[a-z0-9_-]{1,32}$")
        t = item.strip()
        if t not in seen:
            seen.add(t)
            cleaned.append(t)
    return cleaned


def normalize_iso_datetime(raw: Any, *, field: str = "datetime") -> str:
    """Parse an ISO-8601 date or datetime string into normalized UTC ISO-8601."""
    if not isinstance(raw, str) or not raw.strip():
        raise PolicyViolationError(f"{field} must be a non-empty ISO-8601 string")
    text = raw.strip()
    if DATE_RE.fullmatch(text):
        dt = datetime.fromisoformat(f"{text}T00:00:00+00:00")
        return dt.isoformat()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError as exc:
        raise PolicyViolationError(f"Invalid ISO-8601 {field}: {raw!r}") from exc
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    else:
        dt = dt.astimezone(UTC)
    return dt.isoformat()


def normalize_date_str(raw: str | None) -> str:
    """Validate YYYY-MM-DD date string or default to today's UTC date."""
    if raw is None or not raw.strip():
        return datetime.now(UTC).date().isoformat()
    text = raw.strip()
    if not DATE_RE.fullmatch(text):
        raise PolicyViolationError("date must match YYYY-MM-DD")
    try:
        date.fromisoformat(text)
    except ValueError as exc:
        raise PolicyViolationError(f"Invalid calendar date: {raw!r}") from exc
    return text


def _sqlite_readonly_uri(path: Path) -> str:
    return f"{path.resolve().as_uri()}?mode=ro"


def _escape_like(query: str) -> str:
    return (
        query.strip()
        .replace("\\", "\\\\")
        .replace("%", "\\%")
        .replace("_", "\\_")
    )


_UNSET: Any = object()


class CalendarTasksStore:
    """Offline-capable SQLite WAL store for local tasks, events, and read-only synced events."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = Path(db_path)
        self._audit = get_audit_logger()
        if not self._is_migrated():
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
            self._migrate()

    def _is_migrated(self) -> bool:
        if not self.db_path.is_file():
            return False
        try:
            with self._connect(readonly=True) as conn:
                row = conn.execute("SELECT MAX(version) AS v FROM schema_migrations").fetchone()
                return bool(row and (row["v"] or 0) >= 1)
        except sqlite3.Error:
            return False

    @contextmanager
    def _connect(self, *, readonly: bool = False) -> Iterator[sqlite3.Connection]:
        if readonly:
            conn = sqlite3.connect(
                _sqlite_readonly_uri(self.db_path), uri=True, timeout=5.0, isolation_level=None
            )
        else:
            conn = sqlite3.connect(str(self.db_path), timeout=5.0, isolation_level=None)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA foreign_keys = ON;")
            conn.execute("PRAGMA busy_timeout = 5000;")
            if not readonly:
                conn.execute("PRAGMA journal_mode = WAL;")
                conn.execute("PRAGMA synchronous = NORMAL;")
            yield conn
        finally:
            conn.close()

    def _migrate(self) -> None:
        with self._connect() as conn:
            conn.executescript(_MIGRATION_V1)
            conn.execute("BEGIN IMMEDIATE;")
            try:
                row = conn.execute(
                    "SELECT 1 FROM schema_migrations WHERE version = 1"
                ).fetchone()
                if row is None:
                    conn.execute(
                        "INSERT INTO schema_migrations (version, applied_at) VALUES (?, ?)",
                        (1, utc_now_iso()),
                    )
                conn.execute("COMMIT;")
            except Exception:
                if conn.in_transaction:
                    conn.execute("ROLLBACK;")
                raise

    def schema_version(self) -> int:
        """Return the highest applied migration version."""
        with self._connect(readonly=True) as conn:
            row = conn.execute("SELECT MAX(version) AS v FROM schema_migrations").fetchone()
            return int(row["v"] or 0) if row else 0

    def counts(self) -> dict[str, int]:
        """Return counts of open tasks, active local events, and read-only synced events."""
        with self._connect(readonly=True) as conn:
            open_tasks = conn.execute(
                "SELECT COUNT(*) AS c FROM tasks WHERE status IN ('open', 'in_progress')"
            ).fetchone()["c"]
            local_events = conn.execute(
                "SELECT COUNT(*) AS c FROM calendar_events WHERE deleted_at IS NULL"
            ).fetchone()["c"]
            synced = conn.execute("SELECT COUNT(*) AS c FROM synced_events").fetchone()["c"]
        return {
            "open_tasks": int(open_tasks),
            "local_events": int(local_events),
            "synced_events": int(synced),
        }

    def _serialize_task(self, row: sqlite3.Row) -> dict[str, Any]:
        try:
            tags = json.loads(row["tags_json"])
        except json.JSONDecodeError:
            tags = []
        return {
            "task_id": row["task_id"],
            "title": row["title"],
            "notes": row["notes"],
            "status": row["status"],
            "priority": row["priority"],
            "due_at": row["due_at"],
            "tags": tags,
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            "completed_at": row["completed_at"],
            "untrusted_data": True,
        }

    def _serialize_local_event(self, row: sqlite3.Row) -> dict[str, Any]:
        return {
            "event_id": row["event_id"],
            "title": row["title"],
            "description": row["description"],
            "location": row["location"],
            "start_at": row["start_at"],
            "end_at": row["end_at"],
            "all_day": bool(row["all_day"]),
            "source": "local",
            "read_only": False,
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            "untrusted_data": True,
        }

    def get_task(self, task_id: str) -> dict[str, Any] | None:
        """Fetch one task by ID."""
        if not isinstance(task_id, str) or not task_id.strip():
            return None
        with self._connect(readonly=True) as conn:
            row = conn.execute(
                "SELECT * FROM tasks WHERE task_id = ?", (task_id.strip(),)
            ).fetchone()
        return self._serialize_task(row) if row is not None else None

    def list_tasks(
        self, *, status: str = "open", query: str = "", limit: int = 25
    ) -> list[dict[str, Any]]:
        """Search and list tasks bounded by limit and optional status filter."""
        if not isinstance(query, str):
            raise PolicyViolationError("query must be a string")
        bounded_limit = max(1, min(int(limit), 50))
        norm_status = status.strip().lower() if isinstance(status, str) else "open"
        if norm_status != "all" and norm_status not in VALID_TASK_STATUSES:
            raise PolicyViolationError(
                f"status must be 'all' or one of {sorted(VALID_TASK_STATUSES)}"
            )

        pattern = f"%{_escape_like(query)}%"
        params: list[Any] = [pattern, pattern]
        sql = (
            "SELECT * FROM tasks "
            "WHERE (title LIKE ? ESCAPE '\\' OR notes LIKE ? ESCAPE '\\')"
        )
        if norm_status != "all":
            sql += " AND status = ?"
            params.append(norm_status)
        sql += (
            " ORDER BY CASE WHEN due_at IS NULL THEN 1 ELSE 0 END, "
            "due_at ASC, "
            "CASE priority WHEN 'high' THEN 0 WHEN 'medium' THEN 1 ELSE 2 END, "
            "updated_at DESC LIMIT ?"
        )
        params.append(bounded_limit)
        with self._connect(readonly=True) as conn:
            rows = conn.execute(sql, params).fetchall()
        return [self._serialize_task(r) for r in rows]

    def get_event(self, event_id: str) -> dict[str, Any] | None:
        """Fetch one active local calendar event by ID."""
        if not isinstance(event_id, str) or not event_id.strip():
            return None
        with self._connect(readonly=True) as conn:
            row = conn.execute(
                "SELECT * FROM calendar_events WHERE event_id = ? AND deleted_at IS NULL",
                (event_id.strip(),),
            ).fetchone()
        return self._serialize_local_event(row) if row is not None else None

    def list_events(
        self,
        *,
        start_after: str | None = None,
        end_before: str | None = None,
        include_synced: bool = True,
        limit: int = 25,
    ) -> list[dict[str, Any]]:
        """List active local events and optional read-only synced events sorted by start_at."""
        bounded_limit = max(1, min(int(limit), 50))
        norm_start = (
            normalize_iso_datetime(start_after, field="start_after")
            if start_after is not None
            else None
        )
        norm_end = (
            normalize_iso_datetime(end_before, field="end_before")
            if end_before is not None
            else None
        )

        events: list[dict[str, Any]] = []
        with self._connect(readonly=True) as conn:
            local_rows = conn.execute(
                """
                SELECT * FROM calendar_events
                WHERE deleted_at IS NULL
                  AND (? IS NULL OR end_at >= ?)
                  AND (? IS NULL OR start_at <= ?)
                ORDER BY start_at ASC
                LIMIT ?
                """,
                (norm_start, norm_start, norm_end, norm_end, bounded_limit),
            ).fetchall()
            for row in local_rows:
                events.append(self._serialize_local_event(row))

            if include_synced:
                sync_rows = conn.execute(
                    """
                    SELECT * FROM synced_events
                    WHERE (? IS NULL OR end_at >= ?)
                      AND (? IS NULL OR start_at <= ?)
                    ORDER BY start_at ASC
                    LIMIT ?
                    """,
                    (norm_start, norm_start, norm_end, norm_end, bounded_limit),
                ).fetchall()
                for row in sync_rows:
                    events.append(
                        {
                            "event_id": row["sync_id"],
                            "external_id": row["external_id"],
                            "title": row["title"],
                            "description": "",
                            "location": row["location"],
                            "start_at": row["start_at"],
                            "end_at": row["end_at"],
                            "all_day": bool(row["all_day"]),
                            "source": f"synced:{row['provider']}",
                            "read_only": True,
                            "synced_at": row["synced_at"],
                            "untrusted_data": True,
                        }
                    )

        events.sort(key=lambda item: str(item["start_at"]))
        return events[:bounded_limit]

    def daily_briefing(self, date_str: str | None = None) -> dict[str, Any]:
        """Build a structured daily briefing for the specified YYYY-MM-DD date (UTC)."""
        target_date = normalize_date_str(date_str)
        day_start = f"{target_date}T00:00:00+00:00"
        day_end = f"{target_date}T23:59:59+00:00"

        events = self.list_events(
            start_after=day_start, end_before=day_end, include_synced=True, limit=50
        )
        open_tasks = self.list_tasks(status="open", query="", limit=50)
        in_prog = self.list_tasks(status="in_progress", query="", limit=50)
        active_tasks = open_tasks + in_prog

        due_today: list[dict[str, Any]] = []
        overdue: list[dict[str, Any]] = []
        high_priority: list[dict[str, Any]] = []
        for task in active_tasks:
            due = task.get("due_at")
            if isinstance(due, str):
                if due < day_start:
                    overdue.append(task)
                elif day_start <= due <= day_end:
                    due_today.append(task)
            if task.get("priority") == "high":
                high_priority.append(task)

        return {
            "date": target_date,
            "events": events,
            "due_today_tasks": due_today,
            "overdue_tasks": overdue,
            "high_priority_tasks": high_priority,
            "summary": {
                "event_count": len(events),
                "due_today_count": len(due_today),
                "overdue_count": len(overdue),
                "open_task_count": len(active_tasks),
            },
            "untrusted_data": True,
        }

    def create_task(
        self,
        *,
        title: str,
        notes: str = "",
        priority: str = "medium",
        due_at: str | None = None,
        tags: list[str] | None = None,
    ) -> dict[str, Any]:
        """Insert a new local task (approval-gated via ControlledActionController)."""
        cleaned_title = validate_title(title)
        cleaned_notes = validate_notes(notes, field="notes")
        cleaned_priority = validate_priority(priority)
        cleaned_due = normalize_iso_datetime(due_at, field="due_at") if due_at else None
        cleaned_tags = validate_tags(tags)
        now = utc_now_iso()
        task_id = f"tsk_{uuid.uuid4().hex[:16]}"

        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE;")
            try:
                conn.execute(
                    """
                    INSERT INTO tasks (
                        task_id, title, notes, status, priority, due_at,
                        tags_json, created_at, updated_at, completed_at
                    ) VALUES (?, ?, ?, 'open', ?, ?, ?, ?, ?, NULL)
                    """,
                    (
                        task_id,
                        cleaned_title,
                        cleaned_notes,
                        cleaned_priority,
                        cleaned_due,
                        json.dumps(cleaned_tags),
                        now,
                        now,
                    ),
                )
                conn.execute("COMMIT;")
            except Exception:
                if conn.in_transaction:
                    conn.execute("ROLLBACK;")
                raise
        task = self.get_task(task_id)
        return task or {"task_id": task_id, "title": cleaned_title, "status": "open"}

    def update_task(
        self,
        task_id: str,
        *,
        title: str | None = None,
        notes: str | None = None,
        status: str | None = None,
        priority: str | None = None,
        due_at: Any = _UNSET,
        tags: list[str] | None = None,
    ) -> dict[str, Any]:
        """Update an existing local task."""
        current = self.get_task(task_id)
        if current is None:
            raise PolicyViolationError(f"Task {task_id!r} not found")

        new_title = validate_title(title) if title is not None else current["title"]
        new_notes = validate_notes(notes, field="notes") if notes is not None else current["notes"]
        new_status = validate_task_status(status) if status is not None else current["status"]
        new_priority = (
            validate_priority(priority) if priority is not None else current["priority"]
        )
        if due_at is _UNSET:
            new_due = current["due_at"]
        elif due_at is None:
            new_due = None
        else:
            new_due = normalize_iso_datetime(due_at, field="due_at")
        new_tags = validate_tags(tags) if tags is not None else current["tags"]
        now = utc_now_iso()
        completed_at = now if new_status == "completed" else current["completed_at"]

        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE;")
            try:
                conn.execute(
                    """
                    UPDATE tasks
                    SET title = ?, notes = ?, status = ?, priority = ?,
                        due_at = ?, tags_json = ?, updated_at = ?, completed_at = ?
                    WHERE task_id = ?
                    """,
                    (
                        new_title,
                        new_notes,
                        new_status,
                        new_priority,
                        new_due,
                        json.dumps(new_tags),
                        now,
                        completed_at,
                        current["task_id"],
                    ),
                )
                conn.execute("COMMIT;")
            except Exception:
                if conn.in_transaction:
                    conn.execute("ROLLBACK;")
                raise
        updated = self.get_task(current["task_id"])
        return updated or current

    def complete_task(self, task_id: str) -> dict[str, Any]:
        """Mark an existing task as completed."""
        return self.update_task(task_id, status="completed")

    def create_event(
        self,
        *,
        title: str,
        start_at: str,
        end_at: str,
        description: str = "",
        location: str = "",
        all_day: bool = False,
    ) -> dict[str, Any]:
        """Insert a new local calendar event."""
        cleaned_title = validate_title(title)
        cleaned_start = normalize_iso_datetime(start_at, field="start_at")
        cleaned_end = normalize_iso_datetime(end_at, field="end_at")
        if datetime.fromisoformat(cleaned_end) < datetime.fromisoformat(cleaned_start):
            raise PolicyViolationError("end_at must not precede start_at")
        cleaned_desc = validate_notes(description, field="description")
        cleaned_loc = validate_location(location)
        now = utc_now_iso()
        event_id = f"evt_{uuid.uuid4().hex[:16]}"

        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE;")
            try:
                conn.execute(
                    """
                    INSERT INTO calendar_events (
                        event_id, title, description, location,
                        start_at, end_at, all_day, created_at, updated_at, deleted_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, NULL)
                    """,
                    (
                        event_id,
                        cleaned_title,
                        cleaned_desc,
                        cleaned_loc,
                        cleaned_start,
                        cleaned_end,
                        1 if all_day else 0,
                        now,
                        now,
                    ),
                )
                conn.execute("COMMIT;")
            except Exception:
                if conn.in_transaction:
                    conn.execute("ROLLBACK;")
                raise
        evt = self.get_event(event_id)
        return evt or {"event_id": event_id, "title": cleaned_title}

    def update_event(
        self,
        event_id: str,
        *,
        title: str | None = None,
        start_at: str | None = None,
        end_at: str | None = None,
        description: str | None = None,
        location: str | None = None,
        all_day: bool | None = None,
    ) -> dict[str, Any]:
        """Update an active local calendar event."""
        current = self.get_event(event_id)
        if current is None:
            raise PolicyViolationError(f"Local calendar event {event_id!r} not found")

        new_title = validate_title(title) if title is not None else current["title"]
        new_start = (
            normalize_iso_datetime(start_at, field="start_at")
            if start_at is not None
            else current["start_at"]
        )
        new_end = (
            normalize_iso_datetime(end_at, field="end_at")
            if end_at is not None
            else current["end_at"]
        )
        if datetime.fromisoformat(new_end) < datetime.fromisoformat(new_start):
            raise PolicyViolationError("end_at must not precede start_at")
        new_desc = (
            validate_notes(description, field="description")
            if description is not None
            else current["description"]
        )
        new_loc = validate_location(location) if location is not None else current["location"]
        new_all_day = bool(all_day) if all_day is not None else bool(current["all_day"])
        now = utc_now_iso()

        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE;")
            try:
                conn.execute(
                    """
                    UPDATE calendar_events
                    SET title = ?, description = ?, location = ?,
                        start_at = ?, end_at = ?, all_day = ?, updated_at = ?
                    WHERE event_id = ? AND deleted_at IS NULL
                    """,
                    (
                        new_title,
                        new_desc,
                        new_loc,
                        new_start,
                        new_end,
                        1 if new_all_day else 0,
                        now,
                        current["event_id"],
                    ),
                )
                conn.execute("COMMIT;")
            except Exception:
                if conn.in_transaction:
                    conn.execute("ROLLBACK;")
                raise
        updated = self.get_event(current["event_id"])
        return updated or current

    def delete_event(self, event_id: str) -> dict[str, Any]:
        """Soft-delete an active local calendar event."""
        current = self.get_event(event_id)
        if current is None:
            raise PolicyViolationError(f"Local calendar event {event_id!r} not found")
        now = utc_now_iso()
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE;")
            try:
                conn.execute(
                    """
                    UPDATE calendar_events
                    SET deleted_at = ?, updated_at = ?
                    WHERE event_id = ? AND deleted_at IS NULL
                    """,
                    (now, now, current["event_id"]),
                )
                conn.execute("COMMIT;")
            except Exception:
                if conn.in_transaction:
                    conn.execute("ROLLBACK;")
                raise
        return {"event_id": current["event_id"], "title": current["title"], "deleted_at": now}

    def replace_synced_events(self, provider: str, events: list[dict[str, Any]]) -> int:
        """Replace read-only synced events cache for a provider."""
        now = utc_now_iso()
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE;")
            try:
                conn.execute("DELETE FROM synced_events WHERE provider = ?", (provider,))
                for item in events[:MAX_SYNC_EVENTS]:
                    sync_id = f"sync_{uuid.uuid4().hex[:16]}"
                    conn.execute(
                        """
                        INSERT INTO synced_events (
                            sync_id, provider, external_id, title, location,
                            start_at, end_at, all_day, synced_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            sync_id,
                            provider,
                            str(item["external_id"])[:128],
                            redact_text(str(item["title"])[:MAX_TITLE_CHARS]),
                            redact_text(str(item.get("location", ""))[:MAX_LOCATION_CHARS]),
                            str(item["start_at"]),
                            str(item["end_at"]),
                            1 if item.get("all_day") else 0,
                            now,
                        ),
                    )
                conn.execute("COMMIT;")
            except Exception:
                if conn.in_transaction:
                    conn.execute("ROLLBACK;")
                raise
        return min(len(events), MAX_SYNC_EVENTS)

    def backup_database(self, dest_path: Path) -> Path:
        """Create an online SQLite backup and verify integrity."""
        dest = Path(dest_path)
        dest.parent.mkdir(parents=True, exist_ok=True)
        with self._connect(readonly=True) as src_conn:
            dst_conn = sqlite3.connect(str(dest))
            try:
                src_conn.backup(dst_conn)
                check = dst_conn.execute("PRAGMA integrity_check;").fetchone()
                if not check or check[0] != "ok":
                    raise RuntimeError(f"Backup integrity check failed: {check}")
            finally:
                dst_conn.close()
        return dest

    def restore_database(self, src_path: Path) -> None:
        """Validate integrity and schema, then restore calendar/tasks DB."""
        src = Path(src_path)
        if not src.is_file():
            raise FileNotFoundError(f"Backup file not found: {src}")
        src_conn = sqlite3.connect(_sqlite_readonly_uri(src), uri=True)
        try:
            check = src_conn.execute("PRAGMA integrity_check;").fetchone()
            if not check or check[0] != "ok":
                raise RuntimeError(f"Backup source failed integrity check: {check}")
            tables = {
                row[0]
                for row in src_conn.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'table'"
                ).fetchall()
            }
            required = {"schema_migrations", "tasks", "calendar_events", "synced_events"}
            if not required.issubset(tables):
                raise PolicyViolationError(
                    "Backup source is missing required calendar/tasks schema tables"
                )
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
            with self._connect() as dst_conn:
                src_conn.backup(dst_conn)
        finally:
            src_conn.close()


def _parse_ical_timestamp(raw: str) -> tuple[str, bool]:
    val = raw.strip()
    if re.fullmatch(r"\d{8}", val):
        dt = datetime.strptime(val, "%Y%m%d").replace(tzinfo=UTC)
        return dt.isoformat(), True
    if re.fullmatch(r"\d{8}T\d{6}Z", val):
        dt = datetime.strptime(val, "%Y%m%dT%H%M%SZ").replace(tzinfo=UTC)
        return dt.isoformat(), False
    if re.fullmatch(r"\d{8}T\d{6}", val):
        dt = datetime.strptime(val, "%Y%m%dT%H%M%S").replace(tzinfo=UTC)
        return dt.isoformat(), False
    return normalize_iso_datetime(val, field="ical_timestamp"), False


def parse_ical_events(ics_text: str, *, max_events: int = MAX_SYNC_EVENTS) -> list[dict[str, Any]]:
    """Bounded pure-Python iCalendar VEVENT parser (no XML parser, safe from XXE)."""
    unfolded: list[str] = []
    for raw_line in ics_text.splitlines():
        if raw_line.startswith((" ", "\t")) and unfolded:
            unfolded[-1] += raw_line[1:]
        else:
            unfolded.append(raw_line.rstrip("\r"))

    events: list[dict[str, Any]] = []
    current: dict[str, str] | None = None
    for line in unfolded:
        upper = line.upper()
        if upper == "BEGIN:VEVENT":
            current = {}
            continue
        if upper == "END:VEVENT":
            if current is not None and "SUMMARY" in current and "DTSTART" in current:
                try:
                    start_iso, all_day = _parse_ical_timestamp(current["DTSTART"])
                    if "DTEND" in current:
                        end_iso, _ = _parse_ical_timestamp(current["DTEND"])
                    else:
                        delta = timedelta(days=1) if all_day else timedelta(hours=1)
                        end_iso = (datetime.fromisoformat(start_iso) + delta).isoformat()
                    summary = current["SUMMARY"].replace("\\,", ",").replace("\\n", " ").strip()
                    location = current.get("LOCATION", "").replace("\\,", ",").strip()
                    if summary and not contains_secret_like_material(summary):
                        events.append(
                            {
                                "external_id": current.get("UID", f"ics_{len(events)}"),
                                "title": summary[:MAX_TITLE_CHARS],
                                "location": (
                                    ""
                                    if contains_secret_like_material(location)
                                    else location[:MAX_LOCATION_CHARS]
                                ),
                                "start_at": start_iso,
                                "end_at": end_iso,
                                "all_day": all_day,
                            }
                        )
                except PolicyViolationError:
                    pass
            current = None
            if len(events) >= max_events:
                break
            continue
        if current is not None and ":" in line:
            prop_part, val = line.split(":", 1)
            prop_name = prop_part.split(";", 1)[0].strip().upper()
            if prop_name in {"UID", "SUMMARY", "LOCATION", "DTSTART", "DTEND"}:
                current[prop_name] = val.strip()
    return events


def _read_sync_secret(env_name: str, keyring_key: str) -> str | None:
    raw = os.environ.get(env_name)
    if raw and raw.strip():
        return raw.strip()
    try:
        stored = keyring.get_password("tim-mcp-bridge", keyring_key)
        if stored and stored.strip():
            return stored.strip()
    except Exception:
        return None
    return None


async def _read_limited_response(resp: httpx.Response, max_bytes: int) -> bytes:
    chunks: list[bytes] = []
    total = 0
    async for chunk in resp.aiter_bytes(chunk_size=16384):
        total += len(chunk)
        if total > max_bytes:
            raise PolicyViolationError(f"Sync response exceeded {max_bytes} bytes")
        chunks.append(chunk)
    return b"".join(chunks)


async def sync_readonly(
    config: BridgeConfig,
    store: CalendarTasksStore,
    *,
    client_factory: Callable[[], httpx.AsyncClient] | None = None,
) -> dict[str, Any]:
    """Perform optional read-only sync from Google Calendar or CalDAV (disabled by default)."""
    audit = get_audit_logger()
    if not config.calendar_sync_enabled or config.calendar_sync_provider == "none":
        return {
            "status": "disabled",
            "provider": "none",
            "synced_count": 0,
            "error": None,
        }
    if not config.calendar_sync_url:
        return {
            "status": "malformed",
            "provider": config.calendar_sync_provider,
            "synced_count": 0,
            "error": "BRIDGE_CALENDAR_SYNC_URL is not configured",
        }

    try:
        target_url = validate_calendar_sync_url(config.calendar_sync_url)
    except PolicyViolationError as exc:
        return {
            "status": "rejected",
            "provider": config.calendar_sync_provider,
            "synced_count": 0,
            "error": redact_text(str(exc)),
        }

    client = (
        client_factory()
        if client_factory is not None
        else httpx.AsyncClient(
            timeout=httpx.Timeout(min(config.timeout_seconds, 5.0)),
            follow_redirects=False,
            trust_env=False,
        )
    )
    max_bytes = min(config.max_bytes, MAX_SYNC_BYTES)
    provider = config.calendar_sync_provider

    try:
        async with client:
            if provider == "google":
                token = _read_sync_secret("GOOGLE_CALENDAR_ACCESS_TOKEN", "google_calendar_token")
                if not token:
                    return {
                        "status": "unauthorized",
                        "provider": provider,
                        "synced_count": 0,
                        "error": "GOOGLE_CALENDAR_ACCESS_TOKEN not configured",
                    }
                async with client.stream(
                    "GET", target_url, headers={"Authorization": f"Bearer {token}"}
                ) as resp:
                    if 300 <= resp.status_code < 400:
                        return {
                            "status": "malformed",
                            "provider": provider,
                            "synced_count": 0,
                            "error": f"Redirects disallowed (HTTP {resp.status_code})",
                        }
                    if resp.status_code in {401, 403}:
                        return {
                            "status": "unauthorized",
                            "provider": provider,
                            "synced_count": 0,
                            "error": f"Unauthorized (HTTP {resp.status_code})",
                        }
                    if resp.status_code != 200:
                        return {
                            "status": "unreachable",
                            "provider": provider,
                            "synced_count": 0,
                            "error": f"Unexpected HTTP {resp.status_code}",
                        }
                    raw = await _read_limited_response(resp, max_bytes)
                data = json.loads(raw.decode("utf-8"))
                items = data.get("items") if isinstance(data, dict) else None
                if not isinstance(items, list):
                    return {
                        "status": "malformed",
                        "provider": provider,
                        "synced_count": 0,
                        "error": "Expected JSON object with 'items' list",
                    }
                parsed_events: list[dict[str, Any]] = []
                for item in items[:MAX_SYNC_EVENTS]:
                    if not isinstance(item, dict):
                        continue
                    summary = str(item.get("summary", "")).strip()
                    start_obj = item.get("start") or {}
                    end_obj = item.get("end") or {}
                    raw_start = start_obj.get("dateTime") or start_obj.get("date")
                    raw_end = end_obj.get("dateTime") or end_obj.get("date")
                    if not summary or not raw_start or not raw_end:
                        continue
                    if contains_secret_like_material(summary):
                        continue
                    all_day = "date" in start_obj and "dateTime" not in start_obj
                    parsed_events.append(
                        {
                            "external_id": str(item.get("id", f"gcal_{len(parsed_events)}")),
                            "title": summary[:MAX_TITLE_CHARS],
                            "location": str(item.get("location", ""))[:MAX_LOCATION_CHARS],
                            "start_at": normalize_iso_datetime(raw_start, field="start"),
                            "end_at": normalize_iso_datetime(raw_end, field="end"),
                            "all_day": all_day,
                        }
                    )
                count = store.replace_synced_events("google", parsed_events)
                audit.record(
                    "adapter.calendar.sync",
                    outcome="healthy",
                    details={"provider": "google", "synced_count": count},
                )
                return {
                    "status": "healthy",
                    "provider": "google",
                    "synced_count": count,
                    "error": None,
                }

            # caldav / ics feed (read-only GET)
            headers: dict[str, str] = {}
            user = os.environ.get("CALDAV_USERNAME")
            pw = _read_sync_secret("CALDAV_PASSWORD", "caldav_password")
            auth = httpx.BasicAuth(user, pw) if (user and pw) else None
            async with client.stream("GET", target_url, headers=headers, auth=auth) as resp:
                if 300 <= resp.status_code < 400:
                    return {
                        "status": "malformed",
                        "provider": provider,
                        "synced_count": 0,
                        "error": f"Redirects disallowed (HTTP {resp.status_code})",
                    }
                if resp.status_code in {401, 403}:
                    return {
                        "status": "unauthorized",
                        "provider": provider,
                        "synced_count": 0,
                        "error": f"Unauthorized (HTTP {resp.status_code})",
                    }
                if resp.status_code not in {200, 207}:
                    return {
                        "status": "unreachable",
                        "provider": provider,
                        "synced_count": 0,
                        "error": f"Unexpected HTTP {resp.status_code}",
                    }
                raw = await _read_limited_response(resp, max_bytes)
            parsed_ics = parse_ical_events(raw.decode("utf-8", errors="replace"))
            count = store.replace_synced_events("caldav", parsed_ics)
            audit.record(
                "adapter.calendar.sync",
                outcome="healthy",
                details={"provider": "caldav", "synced_count": count},
            )
            return {
                "status": "healthy",
                "provider": "caldav",
                "synced_count": count,
                "error": None,
            }
    except (PolicyViolationError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        err = redact_text(str(exc))
        audit.record("adapter.calendar.sync", outcome="malformed", details={"error": err})
        return {"status": "malformed", "provider": provider, "synced_count": 0, "error": err}
    except (httpx.RequestError, OSError) as exc:
        err = redact_text(f"Sync connection failed: {type(exc).__name__}")
        audit.record("adapter.calendar.sync", outcome="unreachable", details={"error": err})
        return {"status": "unreachable", "provider": provider, "synced_count": 0, "error": err}


class CalendarTasksAdapter:
    """Read-only adapter for local calendar events, tasks, and daily briefings."""

    service_id = "calendar-tasks"

    def __init__(self, config: BridgeConfig) -> None:
        self._config = config
        self._audit = get_audit_logger()

    def _store(self) -> CalendarTasksStore:
        return CalendarTasksStore(self._config.resolved_calendar_db_path())

    async def check_health(self) -> dict[str, Any]:
        """Return read-only health of the local SQLite calendar/tasks store."""
        observed_at = utc_now_iso()
        if self._config.mode == "simulated":
            self._audit.record("adapter.calendar_tasks.health", outcome="simulated")
            return {
                "service_id": self.service_id,
                "status": "healthy",
                "source": "simulated:calendar-tasks",
                "observed_at": observed_at,
                "latency_ms": 0.0,
                "simulated": True,
                "sync_enabled": False,
                "error": None,
            }
        started = time.monotonic()
        counts = self._store().counts()
        latency_ms = round((time.monotonic() - started) * 1000.0, 2)
        self._audit.record(
            "adapter.calendar_tasks.health",
            outcome="healthy",
            details=counts,
        )
        return {
            "service_id": self.service_id,
            "status": "healthy",
            "source": f"sqlite:{self._config.resolved_calendar_db_path().name}",
            "observed_at": observed_at,
            "latency_ms": latency_ms,
            "simulated": False,
            "sync_enabled": self._config.calendar_sync_enabled,
            **counts,
            "error": None,
        }

    async def list_upcoming_events(self, *, days: int = 7, limit: int = 25) -> dict[str, Any]:
        """Return bounded upcoming events over the next N days."""
        observed_at = utc_now_iso()
        bounded_days = max(1, min(int(days), 90))
        bounded_limit = max(1, min(int(limit), 50))
        if self._config.mode == "simulated":
            self._audit.record("adapter.calendar_tasks.events", outcome="simulated")
            return {
                "service_id": self.service_id,
                "status": "healthy",
                "source": "simulated:calendar-tasks",
                "observed_at": observed_at,
                "simulated": True,
                "untrusted_data": True,
                "days": bounded_days,
                "count": 1,
                "events": [
                    {
                        "event_id": "evt_simulated_1",
                        "title": "Simulated Lab Sync",
                        "description": "",
                        "location": "Local Desk",
                        "start_at": observed_at,
                        "end_at": observed_at,
                        "all_day": False,
                        "source": "simulated",
                        "read_only": True,
                        "untrusted_data": True,
                    }
                ],
                "error": None,
            }

        now_dt = datetime.now(UTC)
        end_dt = now_dt + timedelta(days=bounded_days)
        events = self._store().list_events(
            start_after=now_dt.isoformat(),
            end_before=end_dt.isoformat(),
            include_synced=True,
            limit=bounded_limit,
        )
        self._audit.record(
            "adapter.calendar_tasks.events",
            outcome="ok",
            details={"days": bounded_days, "count": len(events)},
        )
        return {
            "service_id": self.service_id,
            "status": "healthy",
            "source": "local:sqlite",
            "observed_at": observed_at,
            "simulated": False,
            "untrusted_data": True,
            "days": bounded_days,
            "count": len(events),
            "events": events,
            "error": None,
        }

    async def search_tasks(
        self, *, query: str = "", status: str = "open", limit: int = 25
    ) -> dict[str, Any]:
        """Search local tasks by substring and status."""
        observed_at = utc_now_iso()
        if self._config.mode == "simulated":
            self._audit.record("adapter.calendar_tasks.tasks", outcome="simulated")
            return {
                "service_id": self.service_id,
                "status": "healthy",
                "source": "simulated:calendar-tasks",
                "observed_at": observed_at,
                "simulated": True,
                "untrusted_data": True,
                "count": 1,
                "tasks": [
                    {
                        "task_id": "tsk_simulated_1",
                        "title": "Simulated Task Item",
                        "notes": "",
                        "status": "open",
                        "priority": "medium",
                        "due_at": None,
                        "tags": ["simulated"],
                        "untrusted_data": True,
                    }
                ],
                "error": None,
            }

        tasks = self._store().list_tasks(status=status, query=query, limit=limit)
        self._audit.record(
            "adapter.calendar_tasks.tasks",
            outcome="ok",
            details={"status": status, "count": len(tasks)},
        )
        return {
            "service_id": self.service_id,
            "status": "healthy",
            "source": "local:sqlite",
            "observed_at": observed_at,
            "simulated": False,
            "untrusted_data": True,
            "count": len(tasks),
            "tasks": tasks,
            "error": None,
        }

    async def daily_briefing(self, *, date: str | None = None) -> dict[str, Any]:
        """Return daily events, due-today tasks, overdue tasks, and high-priority items."""
        observed_at = utc_now_iso()
        if self._config.mode == "simulated":
            target = normalize_date_str(date)
            self._audit.record("adapter.calendar_tasks.briefing", outcome="simulated")
            return {
                "service_id": self.service_id,
                "status": "healthy",
                "source": "simulated:calendar-tasks",
                "observed_at": observed_at,
                "simulated": True,
                "untrusted_data": True,
                "date": target,
                "events": [],
                "due_today_tasks": [],
                "overdue_tasks": [],
                "high_priority_tasks": [],
                "summary": {
                    "event_count": 0,
                    "due_today_count": 0,
                    "overdue_count": 0,
                    "open_task_count": 0,
                },
                "error": None,
            }

        briefing = self._store().daily_briefing(date)
        self._audit.record(
            "adapter.calendar_tasks.briefing",
            outcome="ok",
            details={"date": briefing["date"], **briefing["summary"]},
        )
        return {
            "service_id": self.service_id,
            "status": "healthy",
            "source": "local:sqlite",
            "observed_at": observed_at,
            "simulated": False,
            **briefing,
            "error": None,
        }
