"""Persistent local SQLite + FTS5 chat thread store with attachment links."""

from __future__ import annotations

import json
import re
import sqlite3
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from bridge.audit import get_audit_logger, redact_text
from bridge.policy import PolicyViolationError, utc_now_iso

THREAD_ID_RE = re.compile(r"^[a-zA-Z0-9._-]{1,64}$")
FTS_TOKEN_RE = re.compile(r"[A-Za-z0-9_]+")
MAX_TITLE_CHARS = 120
MAX_MESSAGE_CHARS = 65_536
MAX_TOOLS_TEXT_CHARS = 16_384

_MIGRATION_V1 = """
CREATE TABLE IF NOT EXISTS schema_migrations (
    version INTEGER PRIMARY KEY,
    applied_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS threads (
    thread_id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    pinned INTEGER NOT NULL DEFAULT 0,
    provider TEXT NOT NULL DEFAULT 'gemini',
    model TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    last_message_preview TEXT NOT NULL DEFAULT '',
    message_count INTEGER NOT NULL DEFAULT 0
);

CREATE INDEX IF NOT EXISTS idx_threads_pinned_updated
ON threads(pinned DESC, updated_at DESC);

CREATE TABLE IF NOT EXISTS messages (
    message_id TEXT PRIMARY KEY,
    thread_id TEXT NOT NULL REFERENCES threads(thread_id) ON DELETE CASCADE,
    role TEXT NOT NULL CHECK(role IN ('user', 'assistant')),
    content TEXT NOT NULL,
    provider TEXT,
    model TEXT,
    tools_json TEXT NOT NULL DEFAULT '[]',
    tools_text TEXT NOT NULL DEFAULT '',
    warnings_json TEXT NOT NULL DEFAULT '[]',
    error TEXT,
    stopped INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_messages_thread_created
ON messages(thread_id, created_at ASC);

CREATE TABLE IF NOT EXISTS message_attachments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    message_id TEXT NOT NULL REFERENCES messages(message_id) ON DELETE CASCADE,
    thread_id TEXT NOT NULL REFERENCES threads(thread_id) ON DELETE CASCADE,
    attachment_id TEXT NOT NULL,
    filename TEXT NOT NULL,
    mime_type TEXT NOT NULL,
    category TEXT NOT NULL,
    size_bytes INTEGER NOT NULL,
    sha256 TEXT NOT NULL,
    metadata_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_msg_attachments_thread
ON message_attachments(thread_id, message_id);

CREATE VIRTUAL TABLE IF NOT EXISTS thread_search_fts USING fts5(
    thread_id UNINDEXED,
    message_id UNINDEXED,
    source_type UNINDEXED,
    title,
    content,
    tools_text,
    tokenize='unicode61'
);
"""


def _validate_thread_id(thread_id: str | None) -> str:
    if not isinstance(thread_id, str) or not THREAD_ID_RE.fullmatch(thread_id.strip()):
        raise PolicyViolationError("Invalid thread_id format")
    return thread_id.strip()


def _clean_title(title: str | None, *, fallback: str = "New Chat") -> str:
    if not isinstance(title, str):
        return fallback
    single_line = " ".join(title.split()).strip()
    if not single_line:
        return fallback
    return redact_text(single_line)[:MAX_TITLE_CHARS]


def _derive_auto_title(message: str) -> str:
    cleaned = " ".join(redact_text(message).split()).strip()
    if not cleaned:
        return "New Chat"
    if len(cleaned) <= 60:
        return cleaned
    return cleaned[:57].rstrip() + "..."


def _flatten_tools_text(tools: list[dict[str, Any]] | None) -> str:
    if not tools:
        return ""
    parts: list[str] = []
    for t in tools:
        if not isinstance(t, dict):
            continue
        name = str(t.get("name", "")).strip()
        if name:
            parts.append(name)
        args = t.get("arguments")
        if args is not None:
            parts.append(json.dumps(args, ensure_ascii=False, default=str))
        res = t.get("result")
        if res is not None:
            parts.append(json.dumps(res, ensure_ascii=False, default=str))
    joined = redact_text("\n".join(parts))
    return joined[:MAX_TOOLS_TEXT_CHARS]


def _build_fts_query(raw_query: str) -> str | None:
    if not isinstance(raw_query, str):
        return None
    tokens = FTS_TOKEN_RE.findall(raw_query.strip())
    if not tokens:
        return None
    # Quote every token as prefix match so punctuation / FTS operators cannot error out.
    return " ".join(f'"{tok}"*' for tok in tokens[:12])


class ConversationStore:
    """Transactional local SQLite thread store with FTS5 full-text search."""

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
            uri = f"{self.db_path.resolve().as_uri()}?mode=ro"
            conn = sqlite3.connect(uri, uri=True, timeout=5.0, isolation_level=None)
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
        """Return highest applied schema migration version."""
        with self._connect(readonly=True) as conn:
            row = conn.execute("SELECT MAX(version) AS v FROM schema_migrations").fetchone()
            return int(row["v"] or 0) if row else 0

    @staticmethod
    def _serialize_thread(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "thread_id": row["thread_id"],
            "title": row["title"],
            "pinned": bool(row["pinned"]),
            "provider": row["provider"],
            "model": row["model"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            "last_message_preview": row["last_message_preview"],
            "message_count": int(row["message_count"]),
        }

    def create_thread(
        self,
        *,
        title: str = "New Chat",
        provider: str = "gemini",
        model: str = "",
        thread_id: str | None = None,
    ) -> dict[str, Any]:
        """Create and persist a new chat thread and index its title in FTS5."""
        tid = (
            _validate_thread_id(thread_id)
            if thread_id is not None and thread_id.strip()
            else f"thr_{uuid.uuid4().hex[:12]}"
        )
        clean_title = _clean_title(title, fallback="New Chat")
        clean_provider = (provider or "gemini").strip()[:32] or "gemini"
        clean_model = (model or "").strip()[:128]
        now = utc_now_iso()

        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE;")
            try:
                existing = conn.execute(
                    "SELECT * FROM threads WHERE thread_id = ?", (tid,)
                ).fetchone()
                if existing is not None:
                    conn.execute("COMMIT;")
                    return self._serialize_thread(existing)
                conn.execute(
                    """
                    INSERT INTO threads (
                        thread_id, title, pinned, provider, model,
                        created_at, updated_at, last_message_preview, message_count
                    ) VALUES (?, ?, 0, ?, ?, ?, ?, '', 0)
                    """,
                    (tid, clean_title, clean_provider, clean_model, now, now),
                )
                conn.execute(
                    """
                    INSERT INTO thread_search_fts (
                        thread_id, message_id, source_type, title, content, tools_text
                    ) VALUES (?, '', 'thread', ?, '', '')
                    """,
                    (tid, clean_title),
                )
                row = conn.execute(
                    "SELECT * FROM threads WHERE thread_id = ?", (tid,)
                ).fetchone()
                conn.execute("COMMIT;")
            except Exception:
                if conn.in_transaction:
                    conn.execute("ROLLBACK;")
                raise
        return self._serialize_thread(row)  # type: ignore[arg-type]

    def get_thread(self, thread_id: str, *, limit: int = 200) -> dict[str, Any] | None:
        """Fetch one thread with its persisted messages and linked attachments."""
        tid = _validate_thread_id(thread_id)
        bounded = max(1, min(int(limit), 500))
        with self._connect(readonly=True) as conn:
            trow = conn.execute(
                "SELECT * FROM threads WHERE thread_id = ?", (tid,)
            ).fetchone()
            if trow is None:
                return None
            mrows = conn.execute(
                """
                SELECT * FROM messages
                WHERE thread_id = ?
                ORDER BY created_at ASC, rowid ASC
                LIMIT ?
                """,
                (tid, bounded),
            ).fetchall()
            arows = conn.execute(
                """
                SELECT * FROM message_attachments
                WHERE thread_id = ?
                ORDER BY id ASC
                """,
                (tid,),
            ).fetchall()

        atts_by_msg: dict[str, list[dict[str, Any]]] = {}
        for arow in arows:
            try:
                meta = json.loads(arow["metadata_json"]) if arow["metadata_json"] else {}
            except json.JSONDecodeError:
                meta = {}
            att = {
                "id": arow["attachment_id"],
                "filename": arow["filename"],
                "mime_type": arow["mime_type"],
                "category": arow["category"],
                "size_bytes": int(arow["size_bytes"]),
                "sha256": arow["sha256"],
                "status": meta.get("status", "ready"),
                "truncated": bool(meta.get("truncated", False)),
                "estimated_tokens": int(meta.get("estimated_tokens", 0)),
                "warning": meta.get("warning"),
                "error": meta.get("error"),
                "created_at": arow["created_at"],
            }
            atts_by_msg.setdefault(arow["message_id"], []).append(att)

        messages: list[dict[str, Any]] = []
        for m in mrows:
            try:
                tools = json.loads(m["tools_json"]) if m["tools_json"] else []
            except json.JSONDecodeError:
                tools = []
            try:
                warnings = json.loads(m["warnings_json"]) if m["warnings_json"] else []
            except json.JSONDecodeError:
                warnings = []
            msg_dict: dict[str, Any] = {
                "id": m["message_id"],
                "role": m["role"],
                "content": m["content"],
                "provider": m["provider"],
                "model": m["model"],
                "tools": tools if isinstance(tools, list) else [],
                "warnings": warnings if isinstance(warnings, list) else [],
                "error": m["error"],
                "stopped": bool(m["stopped"]),
                "created_at": m["created_at"],
            }
            linked = atts_by_msg.get(m["message_id"])
            if linked:
                msg_dict["attachments"] = linked
            messages.append(msg_dict)

        return {
            **self._serialize_thread(trow),
            "messages": messages,
        }

    def list_threads(
        self, *, limit: int = 100, pinned_only: bool = False
    ) -> list[dict[str, Any]]:
        """List threads ordered by pinned status and most recent update."""
        bounded = max(1, min(int(limit), 200))
        sql = "SELECT * FROM threads"
        if pinned_only:
            sql += " WHERE pinned = 1"
        sql += " ORDER BY pinned DESC, updated_at DESC LIMIT ?"
        with self._connect(readonly=True) as conn:
            rows = conn.execute(sql, (bounded,)).fetchall()
        return [self._serialize_thread(r) for r in rows]

    def search_threads(self, query: str, *, limit: int = 50) -> list[dict[str, Any]]:
        """Full-text search across thread titles, message bodies, and tool outputs."""
        bounded = max(1, min(int(limit), 100))
        fts_query = _build_fts_query(query)
        if fts_query is None:
            return self.list_threads(limit=bounded)

        with self._connect(readonly=True) as conn:
            hit_rows = conn.execute(
                """
                SELECT
                    thread_id,
                    bm25(thread_search_fts) AS rank_score,
                    COALESCE(
                        NULLIF(snippet(thread_search_fts, 4, '[', ']', '...', 12), ''),
                        NULLIF(snippet(thread_search_fts, 5, '[', ']', '...', 12), ''),
                        NULLIF(snippet(thread_search_fts, 3, '[', ']', '...', 12), ''),
                        ''
                    ) AS snip
                FROM thread_search_fts
                WHERE thread_search_fts MATCH ?
                ORDER BY rank_score ASC
                LIMIT ?
                """,
                (fts_query, bounded * 4),
            ).fetchall()

            best_by_thread: dict[str, tuple[float, str]] = {}
            for hr in hit_rows:
                tid = str(hr["thread_id"])
                score = float(hr["rank_score"])
                snip = str(hr["snip"] or "").strip()
                prev = best_by_thread.get(tid)
                if prev is None or score < prev[0]:
                    best_by_thread[tid] = (score, snip if snip else (prev[1] if prev else ""))
                elif not prev[1] and snip:
                    best_by_thread[tid] = (prev[0], snip)

            if not best_by_thread:
                return []

            placeholders = ",".join("?" for _ in best_by_thread)
            trows = conn.execute(
                f"SELECT * FROM threads WHERE thread_id IN ({placeholders})",
                tuple(best_by_thread.keys()),
            ).fetchall()

        results: list[dict[str, Any]] = []
        for r in trows:
            item = self._serialize_thread(r)
            _, snip = best_by_thread.get(item["thread_id"], (0.0, ""))
            if snip:
                item["match_snippet"] = snip
            results.append(item)

        results.sort(
            key=lambda it: (
                0 if it["pinned"] else 1,
                best_by_thread.get(it["thread_id"], (0.0, ""))[0],
            )
        )
        return results[:bounded]

    def rename_thread(self, thread_id: str, title: str) -> dict[str, Any]:
        """Rename a thread and update its FTS5 title entry."""
        tid = _validate_thread_id(thread_id)
        if not isinstance(title, str) or not title.strip():
            raise PolicyViolationError("title must not be empty")
        clean_title = _clean_title(title)
        now = utc_now_iso()

        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE;")
            try:
                cur = conn.execute(
                    "SELECT * FROM threads WHERE thread_id = ?", (tid,)
                ).fetchone()
                if cur is None:
                    raise PolicyViolationError(f"Thread {tid!r} not found")
                conn.execute(
                    "UPDATE threads SET title = ?, updated_at = ? WHERE thread_id = ?",
                    (clean_title, now, tid),
                )
                conn.execute(
                    "UPDATE thread_search_fts SET title = ? WHERE thread_id = ?",
                    (clean_title, tid),
                )
                row = conn.execute(
                    "SELECT * FROM threads WHERE thread_id = ?", (tid,)
                ).fetchone()
                conn.execute("COMMIT;")
            except Exception:
                if conn.in_transaction:
                    conn.execute("ROLLBACK;")
                raise
        return self._serialize_thread(row)  # type: ignore[arg-type]

    def pin_thread(self, thread_id: str, pinned: bool) -> dict[str, Any]:
        """Toggle pinned status for a thread."""
        tid = _validate_thread_id(thread_id)
        if not isinstance(pinned, bool):
            raise PolicyViolationError("pinned must be a boolean")
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE;")
            try:
                cur = conn.execute(
                    "SELECT * FROM threads WHERE thread_id = ?", (tid,)
                ).fetchone()
                if cur is None:
                    raise PolicyViolationError(f"Thread {tid!r} not found")
                conn.execute(
                    "UPDATE threads SET pinned = ? WHERE thread_id = ?",
                    (1 if pinned else 0, tid),
                )
                row = conn.execute(
                    "SELECT * FROM threads WHERE thread_id = ?", (tid,)
                ).fetchone()
                conn.execute("COMMIT;")
            except Exception:
                if conn.in_transaction:
                    conn.execute("ROLLBACK;")
                raise
        return self._serialize_thread(row)  # type: ignore[arg-type]

    def delete_thread(self, thread_id: str) -> bool:
        """Delete a thread, cascading messages, attachments, and FTS5 entries."""
        tid = _validate_thread_id(thread_id)
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE;")
            try:
                cur = conn.execute(
                    "DELETE FROM threads WHERE thread_id = ?", (tid,)
                )
                conn.execute(
                    "DELETE FROM thread_search_fts WHERE thread_id = ?", (tid,)
                )
                conn.execute("COMMIT;")
                deleted = cur.rowcount > 0
            except Exception:
                if conn.in_transaction:
                    conn.execute("ROLLBACK;")
                raise
        if deleted:
            self._audit.record(
                "conversations.delete", outcome="deleted", details={"thread_id": tid}
            )
        return deleted

    def append_message(
        self,
        *,
        thread_id: str,
        role: str,
        content: str,
        message_id: str | None = None,
        provider: str | None = None,
        model: str | None = None,
        tools: list[dict[str, Any]] | None = None,
        warnings: list[str] | None = None,
        error: str | None = None,
        stopped: bool = False,
        attachments: list[dict[str, Any]] | None = None,
        auto_title: bool = True,
    ) -> dict[str, Any]:
        """Append a message (and optional attachment links) transactionally."""
        tid = _validate_thread_id(thread_id)
        if role not in {"user", "assistant"}:
            raise PolicyViolationError("role must be 'user' or 'assistant'")
        mid = (
            _validate_thread_id(message_id)
            if message_id is not None and message_id.strip()
            else f"msg_{uuid.uuid4().hex[:12]}"
        )
        safe_content = redact_text(str(content or ""))[:MAX_MESSAGE_CHARS]
        clean_provider = provider.strip()[:32] if isinstance(provider, str) and provider.strip() else None
        clean_model = model.strip()[:128] if isinstance(model, str) and model.strip() else None
        clean_tools = tools if isinstance(tools, list) else []
        tools_json = json.dumps(clean_tools, ensure_ascii=False, default=str)
        tools_text = _flatten_tools_text(clean_tools)
        clean_warnings = [redact_text(str(w)) for w in (warnings or [])]
        warnings_json = json.dumps(clean_warnings, ensure_ascii=False)
        clean_error = redact_text(error)[:1024] if isinstance(error, str) and error else None
        now = utc_now_iso()
        preview_src = " ".join((safe_content or clean_error or "").split()).strip()
        preview = preview_src[:140]

        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE;")
            try:
                trow = conn.execute(
                    "SELECT * FROM threads WHERE thread_id = ?", (tid,)
                ).fetchone()
                if trow is None:
                    initial_title = (
                        _derive_auto_title(safe_content)
                        if auto_title and role == "user" and safe_content.strip()
                        else "New Chat"
                    )
                    conn.execute(
                        """
                        INSERT INTO threads (
                            thread_id, title, pinned, provider, model,
                            created_at, updated_at, last_message_preview, message_count
                        ) VALUES (?, ?, 0, ?, ?, ?, ?, '', 0)
                        """,
                        (
                            tid,
                            initial_title,
                            clean_provider or "gemini",
                            clean_model or "",
                            now,
                            now,
                        ),
                    )
                    conn.execute(
                        """
                        INSERT INTO thread_search_fts (
                            thread_id, message_id, source_type, title, content, tools_text
                        ) VALUES (?, '', 'thread', ?, '', '')
                        """,
                        (tid, initial_title),
                    )
                    thread_title = initial_title
                else:
                    thread_title = str(trow["title"])
                    if (
                        auto_title
                        and role == "user"
                        and thread_title == "New Chat"
                        and int(trow["message_count"]) == 0
                        and safe_content.strip()
                    ):
                        thread_title = _derive_auto_title(safe_content)
                        conn.execute(
                            "UPDATE threads SET title = ? WHERE thread_id = ?",
                            (thread_title, tid),
                        )
                        conn.execute(
                            "UPDATE thread_search_fts SET title = ? WHERE thread_id = ?",
                            (thread_title, tid),
                        )

                conn.execute(
                    """
                    INSERT OR REPLACE INTO messages (
                        message_id, thread_id, role, content, provider, model,
                        tools_json, tools_text, warnings_json, error, stopped, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        mid,
                        tid,
                        role,
                        safe_content,
                        clean_provider,
                        clean_model,
                        tools_json,
                        tools_text,
                        warnings_json,
                        clean_error,
                        1 if stopped else 0,
                        now,
                    ),
                )

                if attachments:
                    conn.execute(
                        "DELETE FROM message_attachments WHERE message_id = ?", (mid,)
                    )
                    for att in attachments:
                        if not isinstance(att, dict):
                            continue
                        att_id = str(att.get("id", "")).strip()
                        if not att_id:
                            continue
                        meta_payload = {
                            "status": att.get("status", "ready"),
                            "truncated": bool(att.get("truncated", False)),
                            "estimated_tokens": int(att.get("estimated_tokens", 0)),
                            "warning": att.get("warning"),
                            "error": att.get("error"),
                        }
                        conn.execute(
                            """
                            INSERT INTO message_attachments (
                                message_id, thread_id, attachment_id, filename,
                                mime_type, category, size_bytes, sha256, metadata_json, created_at
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                            """,
                            (
                                mid,
                                tid,
                                att_id[:64],
                                str(att.get("filename", "attachment.bin"))[:160],
                                str(att.get("mime_type", "application/octet-stream"))[:128],
                                str(att.get("category", "binary"))[:32],
                                int(att.get("size_bytes", 0)),
                                str(att.get("sha256", ""))[:128],
                                json.dumps(meta_payload, ensure_ascii=False),
                                str(att.get("created_at") or now),
                            ),
                        )

                conn.execute(
                    "DELETE FROM thread_search_fts WHERE thread_id = ? AND message_id = ?",
                    (tid, mid),
                )
                att_names = " ".join(
                    str(a.get("filename", ""))
                    for a in (attachments or [])
                    if isinstance(a, dict)
                )
                fts_content = f"{safe_content}\n{att_names}".strip()
                conn.execute(
                    """
                    INSERT INTO thread_search_fts (
                        thread_id, message_id, source_type, title, content, tools_text
                    ) VALUES (?, ?, 'message', ?, ?, ?)
                    """,
                    (tid, mid, thread_title, fts_content, tools_text),
                )

                cnt_row = conn.execute(
                    "SELECT COUNT(*) AS cnt FROM messages WHERE thread_id = ?", (tid,)
                ).fetchone()
                msg_count = int(cnt_row["cnt"]) if cnt_row else 1
                conn.execute(
                    """
                    UPDATE threads
                    SET updated_at = ?,
                        last_message_preview = ?,
                        message_count = ?,
                        provider = COALESCE(?, provider),
                        model = COALESCE(?, model)
                    WHERE thread_id = ?
                    """,
                    (
                        now,
                        preview,
                        msg_count,
                        clean_provider,
                        clean_model,
                        tid,
                    ),
                )
                conn.execute("COMMIT;")
            except Exception:
                if conn.in_transaction:
                    conn.execute("ROLLBACK;")
                raise

        return {
            "message_id": mid,
            "thread_id": tid,
            "thread_title": thread_title,
            "role": role,
            "created_at": now,
        }

    def export_thread(self, thread_id: str, *, fmt: str = "markdown") -> dict[str, Any]:
        """Export one thread as Markdown or JSON."""
        thread = self.get_thread(thread_id, limit=500)
        if thread is None:
            raise PolicyViolationError(f"Thread {thread_id!r} not found")
        norm_fmt = (fmt or "markdown").strip().lower()
        if norm_fmt == "json":
            return {
                "thread_id": thread["thread_id"],
                "format": "json",
                "filename": f"{thread['thread_id']}.json",
                "content": json.dumps(thread, indent=2, ensure_ascii=False),
            }
        if norm_fmt != "markdown":
            raise PolicyViolationError("export format must be 'markdown' or 'json'")

        lines = [
            f"# {thread['title']}",
            "",
            f"- **Thread ID:** `{thread['thread_id']}`",
            f"- **Provider / Model:** `{thread['provider']}` / `{thread['model'] or 'default'}`",
            f"- **Updated:** {thread['updated_at']}",
            "",
        ]
        for msg in thread["messages"]:
            heading = "User" if msg["role"] == "user" else "Assistant"
            lines.append(f"## {heading} ({msg.get('created_at', '')})")
            lines.append("")
            if msg.get("attachments"):
                att_str = ", ".join(
                    f"`{a.get('filename', 'file')}`" for a in msg["attachments"]
                )
                lines.append(f"Attachments: {att_str}")
                lines.append("")
            if msg.get("content"):
                lines.append(msg["content"])
                lines.append("")
            for tool in msg.get("tools", []):
                lines.append(f"- Tool `{tool.get('name', 'unknown')}`")
            if msg.get("error"):
                lines.append(f"> Error: {msg['error']}")
                lines.append("")
        return {
            "thread_id": thread["thread_id"],
            "format": "markdown",
            "filename": f"{thread['thread_id']}.md",
            "content": "\n".join(lines),
        }
