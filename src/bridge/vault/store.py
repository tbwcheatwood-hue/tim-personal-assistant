"""SQLite + FTS5 persistence store for the Local Knowledge Vault."""

from __future__ import annotations

import json
import sqlite3
import threading
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from bridge.policy import PolicyViolationError, validate_vault_folder_path, validate_vault_namespace

_VAULT_SCHEMA = """
CREATE TABLE IF NOT EXISTS vault_folders (
    folder_id TEXT PRIMARY KEY,
    path TEXT NOT NULL UNIQUE,
    namespace TEXT NOT NULL,
    enabled INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    last_indexed_at TEXT
);

CREATE TABLE IF NOT EXISTS vault_files (
    file_id TEXT PRIMARY KEY,
    folder_id TEXT NOT NULL,
    path TEXT NOT NULL UNIQUE,
    namespace TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    size_bytes INTEGER NOT NULL,
    mtime REAL NOT NULL,
    indexed_at TEXT NOT NULL,
    FOREIGN KEY(folder_id) REFERENCES vault_folders(folder_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS vault_chunks (
    chunk_id TEXT PRIMARY KEY,
    file_id TEXT NOT NULL,
    namespace TEXT NOT NULL,
    file_path TEXT NOT NULL,
    chunk_index INTEGER NOT NULL,
    start_line INTEGER NOT NULL,
    end_line INTEGER NOT NULL,
    page_number INTEGER,
    content TEXT NOT NULL,
    embedding_json TEXT,
    FOREIGN KEY(file_id) REFERENCES vault_files(file_id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_vault_chunks_namespace ON vault_chunks(namespace);
CREATE INDEX IF NOT EXISTS idx_vault_chunks_file ON vault_chunks(file_id);

CREATE VIRTUAL TABLE IF NOT EXISTS vault_chunks_fts USING fts5(
    chunk_id UNINDEXED,
    namespace UNINDEXED,
    file_path UNINDEXED,
    content,
    tokenize='porter unicode61'
);
"""


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class VaultStore:
    """Thread-safe SQLite + FTS5 backing store for indexed allowlisted folders."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._init_db()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(str(self.db_path), timeout=5.0, isolation_level=None)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA busy_timeout = 5000;")
            conn.execute("PRAGMA foreign_keys = ON;")
            conn.execute("PRAGMA journal_mode = WAL;")
            yield conn
        finally:
            conn.close()

    def _init_db(self) -> None:
        with self._lock, self._connect() as conn:
            conn.executescript(_VAULT_SCHEMA)

    def add_folder(self, raw_path: str, namespace: str) -> dict[str, Any]:
        """Validate and add/update an explicitly allowlisted folder in the Vault."""
        resolved = validate_vault_folder_path(raw_path)
        clean_ns = validate_vault_namespace(namespace)
        path_str = str(resolved)
        now = _now_iso()
        with self._lock, self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE;")
            try:
                existing = conn.execute(
                    "SELECT * FROM vault_folders WHERE path = ?",
                    (path_str,),
                ).fetchone()
                if existing is not None:
                    folder_id = str(existing["folder_id"])
                    conn.execute(
                        "UPDATE vault_folders SET namespace = ?, enabled = 1 WHERE folder_id = ?",
                        (clean_ns, folder_id),
                    )
                else:
                    folder_id = f"vf_{uuid.uuid4().hex[:12]}"
                    conn.execute(
                        """
                        INSERT INTO vault_folders (
                            folder_id, path, namespace, enabled, created_at, last_indexed_at
                        ) VALUES (?, ?, ?, 1, ?, NULL)
                        """,
                        (folder_id, path_str, clean_ns, now),
                    )
                conn.execute("COMMIT;")
                row = conn.execute(
                    "SELECT * FROM vault_folders WHERE folder_id = ?",
                    (folder_id,),
                ).fetchone()
            except Exception:
                if conn.in_transaction:
                    conn.execute("ROLLBACK;")
                raise
        return self._serialize_folder(row)

    def _serialize_folder(self, row: sqlite3.Row | None) -> dict[str, Any]:
        if row is None:
            return {}
        return {
            "folder_id": str(row["folder_id"]),
            "path": str(row["path"]),
            "namespace": str(row["namespace"]),
            "enabled": bool(row["enabled"]),
            "created_at": str(row["created_at"]),
            "last_indexed_at": row["last_indexed_at"],
        }

    def list_folders(self) -> list[dict[str, Any]]:
        """List allowlisted Knowledge Vault folders with file/chunk counts."""
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                """
                SELECT f.*,
                       (SELECT COUNT(*) FROM vault_files vf WHERE vf.folder_id = f.folder_id) AS file_count,
                       (SELECT COUNT(*) FROM vault_chunks vc
                        JOIN vault_files vf2 ON vc.file_id = vf2.file_id
                        WHERE vf2.folder_id = f.folder_id) AS chunk_count
                FROM vault_folders f
                ORDER BY f.created_at DESC
                """
            ).fetchall()
        out: list[dict[str, Any]] = []
        for row in rows:
            item = self._serialize_folder(row)
            item["file_count"] = int(row["file_count"] or 0)
            item["chunk_count"] = int(row["chunk_count"] or 0)
            out.append(item)
        return out

    def get_folder(self, folder_id: str) -> dict[str, Any]:
        clean_id = str(folder_id or "").strip()
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM vault_folders WHERE folder_id = ?",
                (clean_id,),
            ).fetchone()
        if row is None:
            raise PolicyViolationError(f"Unknown vault folder '{clean_id}'")
        return self._serialize_folder(row)

    def remove_folder(self, folder_id: str) -> bool:
        clean_id = str(folder_id or "").strip()
        with self._lock, self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE;")
            try:
                chunk_ids = [
                    str(r["chunk_id"])
                    for r in conn.execute(
                        """
                        SELECT vc.chunk_id
                        FROM vault_chunks vc
                        JOIN vault_files vf ON vc.file_id = vf.file_id
                        WHERE vf.folder_id = ?
                        """,
                        (clean_id,),
                    ).fetchall()
                ]
                for cid in chunk_ids:
                    conn.execute("DELETE FROM vault_chunks_fts WHERE chunk_id = ?", (cid,))
                cur = conn.execute(
                    "DELETE FROM vault_folders WHERE folder_id = ?",
                    (clean_id,),
                )
                conn.execute("COMMIT;")
                return cur.rowcount > 0
            except Exception:
                if conn.in_transaction:
                    conn.execute("ROLLBACK;")
                raise

    def mark_folder_indexed(self, folder_id: str) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                "UPDATE vault_folders SET last_indexed_at = ? WHERE folder_id = ?",
                (_now_iso(), folder_id),
            )

    def get_file_record(self, path_str: str) -> dict[str, Any] | None:
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM vault_files WHERE path = ?",
                (path_str,),
            ).fetchone()
            return dict(row) if row is not None else None

    def upsert_file_chunks(
        self,
        *,
        folder_id: str,
        path_str: str,
        namespace: str,
        sha256: str,
        size_bytes: int,
        mtime: float,
        chunks: list[dict[str, Any]],
    ) -> int:
        """Atomically replace one file's indexed chunks and FTS5 entries."""
        now = _now_iso()
        with self._lock, self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE;")
            try:
                existing = conn.execute(
                    "SELECT file_id FROM vault_files WHERE path = ?",
                    (path_str,),
                ).fetchone()
                if existing is not None:
                    file_id = str(existing["file_id"])
                    old_chunk_ids = [
                        str(r["chunk_id"])
                        for r in conn.execute(
                            "SELECT chunk_id FROM vault_chunks WHERE file_id = ?",
                            (file_id,),
                        ).fetchall()
                    ]
                    for cid in old_chunk_ids:
                        conn.execute("DELETE FROM vault_chunks_fts WHERE chunk_id = ?", (cid,))
                    conn.execute("DELETE FROM vault_chunks WHERE file_id = ?", (file_id,))
                    conn.execute(
                        """
                        UPDATE vault_files
                        SET folder_id = ?, namespace = ?, sha256 = ?, size_bytes = ?, mtime = ?, indexed_at = ?
                        WHERE file_id = ?
                        """,
                        (folder_id, namespace, sha256, size_bytes, mtime, now, file_id),
                    )
                else:
                    file_id = f"vfile_{uuid.uuid4().hex[:14]}"
                    conn.execute(
                        """
                        INSERT INTO vault_files (
                            file_id, folder_id, path, namespace, sha256, size_bytes, mtime, indexed_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (file_id, folder_id, path_str, namespace, sha256, size_bytes, mtime, now),
                    )

                inserted = 0
                for idx, chunk in enumerate(chunks):
                    cid = f"vc_{uuid.uuid4().hex[:16]}"
                    emb = chunk.get("embedding")
                    emb_json = json.dumps(emb) if isinstance(emb, list) else None
                    content = str(chunk["content"])
                    conn.execute(
                        """
                        INSERT INTO vault_chunks (
                            chunk_id, file_id, namespace, file_path, chunk_index,
                            start_line, end_line, page_number, content, embedding_json
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            cid,
                            file_id,
                            namespace,
                            path_str,
                            idx,
                            int(chunk.get("start_line", 1)),
                            int(chunk.get("end_line", 1)),
                            chunk.get("page_number"),
                            content,
                            emb_json,
                        ),
                    )
                    conn.execute(
                        """
                        INSERT INTO vault_chunks_fts (chunk_id, namespace, file_path, content)
                        VALUES (?, ?, ?, ?)
                        """,
                        (cid, namespace, path_str, content),
                    )
                    inserted += 1
                conn.execute("COMMIT;")
                return inserted
            except Exception:
                if conn.in_transaction:
                    conn.execute("ROLLBACK;")
                raise

    def prune_missing_files(self, folder_id: str, active_paths: set[str]) -> int:
        """Delete files no longer present under an indexed folder."""
        with self._lock, self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE;")
            try:
                rows = conn.execute(
                    "SELECT file_id, path FROM vault_files WHERE folder_id = ?",
                    (folder_id,),
                ).fetchall()
                removed = 0
                for row in rows:
                    if str(row["path"]) in active_paths:
                        continue
                    fid = str(row["file_id"])
                    cids = [
                        str(r["chunk_id"])
                        for r in conn.execute(
                            "SELECT chunk_id FROM vault_chunks WHERE file_id = ?",
                            (fid,),
                        ).fetchall()
                    ]
                    for cid in cids:
                        conn.execute("DELETE FROM vault_chunks_fts WHERE chunk_id = ?", (cid,))
                    conn.execute("DELETE FROM vault_files WHERE file_id = ?", (fid,))
                    removed += 1
                conn.execute("COMMIT;")
                return removed
            except Exception:
                if conn.in_transaction:
                    conn.execute("ROLLBACK;")
                raise

    def stats(self) -> dict[str, Any]:
        """Return aggregate folder, file, chunk, and embedded-chunk counts plus namespaces."""
        with self._lock, self._connect() as conn:
            f_cnt = conn.execute("SELECT COUNT(*) AS c FROM vault_folders").fetchone()["c"]
            file_cnt = conn.execute("SELECT COUNT(*) AS c FROM vault_files").fetchone()["c"]
            chunk_cnt = conn.execute("SELECT COUNT(*) AS c FROM vault_chunks").fetchone()["c"]
            emb_cnt = conn.execute(
                "SELECT COUNT(*) AS c FROM vault_chunks WHERE embedding_json IS NOT NULL"
            ).fetchone()["c"]
            ns_rows = conn.execute(
                "SELECT DISTINCT namespace FROM vault_folders ORDER BY namespace"
            ).fetchall()
        return {
            "folder_count": int(f_cnt or 0),
            "file_count": int(file_cnt or 0),
            "chunk_count": int(chunk_cnt or 0),
            "embedded_chunk_count": int(emb_cnt or 0),
            "namespaces": [str(r["namespace"]) for r in ns_rows],
        }

    def fts_search(
        self,
        match_expr: str,
        *,
        namespace: str | None = None,
        limit: int = 24,
    ) -> list[dict[str, Any]]:
        """Run lexical FTS5 BM25 query over indexed chunks."""
        clean_ns = validate_vault_namespace(namespace) if namespace else None
        if not match_expr.strip():
            return []
        with self._lock, self._connect() as conn:
            if clean_ns:
                rows = conn.execute(
                    """
                    SELECT vc.chunk_id, vc.namespace, vc.file_path, vc.start_line,
                           vc.end_line, vc.page_number, vc.content, vc.embedding_json,
                           bm25(vault_chunks_fts) AS bm25_score
                    FROM vault_chunks_fts fts
                    JOIN vault_chunks vc ON fts.chunk_id = vc.chunk_id
                    WHERE vault_chunks_fts MATCH ? AND vc.namespace = ?
                    ORDER BY bm25_score ASC
                    LIMIT ?
                    """,
                    (match_expr, clean_ns, max(1, min(limit, 100))),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT vc.chunk_id, vc.namespace, vc.file_path, vc.start_line,
                           vc.end_line, vc.page_number, vc.content, vc.embedding_json,
                           bm25(vault_chunks_fts) AS bm25_score
                    FROM vault_chunks_fts fts
                    JOIN vault_chunks vc ON fts.chunk_id = vc.chunk_id
                    WHERE vault_chunks_fts MATCH ?
                    ORDER BY bm25_score ASC
                    LIMIT ?
                    """,
                    (match_expr, max(1, min(limit, 100))),
                ).fetchall()
        return [dict(r) for r in rows]

    def list_embedded_chunks(
        self, *, namespace: str | None = None, limit: int = 500
    ) -> list[dict[str, Any]]:
        """Load chunks that have stored dense embeddings for cosine similarity scoring."""
        clean_ns = validate_vault_namespace(namespace) if namespace else None
        with self._lock, self._connect() as conn:
            if clean_ns:
                rows = conn.execute(
                    """
                    SELECT chunk_id, namespace, file_path, start_line, end_line,
                           page_number, content, embedding_json
                    FROM vault_chunks
                    WHERE embedding_json IS NOT NULL AND namespace = ?
                    LIMIT ?
                    """,
                    (clean_ns, max(1, min(limit, 2000))),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT chunk_id, namespace, file_path, start_line, end_line,
                           page_number, content, embedding_json
                    FROM vault_chunks
                    WHERE embedding_json IS NOT NULL
                    LIMIT ?
                    """,
                    (max(1, min(limit, 2000)),),
                ).fetchall()
        return [dict(r) for r in rows]
