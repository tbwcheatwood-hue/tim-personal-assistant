"""Bounded, SHA-256 incremental indexer and optional local embedding client."""

from __future__ import annotations

import hashlib
import os
import re
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx

from bridge.attachments import _extract_docx_sync, _extract_pdf_sync
from bridge.audit import get_audit_logger, redact_text
from bridge.policy import validate_loopback_url, validate_vault_folder_path
from bridge.vault.store import VaultStore

MAX_VAULT_FILE_BYTES = 10 * 1024 * 1024  # 10 MiB
EMBED_BATCH_SIZE = 16
PAGE_MARKER_RE = re.compile(r"^--- Page (\d+) ---$")

VAULT_ALLOWED_EXTENSIONS: frozenset[str] = frozenset(
    {
        ".md",
        ".markdown",
        ".txt",
        ".pdf",
        ".docx",
        ".csv",
        ".tsv",
        ".json",
        ".yaml",
        ".yml",
        ".toml",
        ".ini",
        ".cfg",
        ".conf",
        ".py",
        ".ts",
        ".tsx",
        ".js",
        ".jsx",
        ".rs",
        ".go",
        ".sh",
        ".sql",
        ".html",
        ".css",
        ".log",
    }
)
_SKIP_DIR_NAMES = frozenset(
    {
        ".git",
        ".hg",
        ".svn",
        ".venv",
        "venv",
        "node_modules",
        "__pycache__",
        "target",
        "dist",
        "build",
        ".next",
        ".ssh",
        ".gnupg",
    }
)
_SKIP_FILENAMES = frozenset({"secrets.json", ".env", "id_rsa", "id_ed25519"})


def _is_skippable_file(path: Path) -> bool:
    name_low = path.name.lower()
    if name_low in _SKIP_FILENAMES or name_low.startswith(".env"):
        return True
    if path.suffix.lower() in {".pem", ".key", ".p12", ".pfx", ".kdbx"}:
        return True
    return path.suffix.lower() not in VAULT_ALLOWED_EXTENSIONS


def chunk_extracted_text(
    text: str,
    *,
    max_chunk_chars: int = 1200,
    is_pdf: bool = False,
) -> list[dict[str, Any]]:
    """Split text into bounded chunks tracking start/end line numbers and PDF page numbers."""
    lines = text.splitlines()
    if not lines:
        return []
    chunks: list[dict[str, Any]] = []
    buf: list[str] = []
    buf_len = 0
    chunk_start_line = 1
    current_page: int | None = 1 if is_pdf else None
    chunk_page = current_page

    def _flush(end_line: int) -> None:
        nonlocal buf, buf_len, chunk_start_line, chunk_page
        joined = "\n".join(buf).strip()
        if joined:
            chunks.append(
                {
                    "content": joined,
                    "start_line": chunk_start_line,
                    "end_line": max(chunk_start_line, end_line),
                    "page_number": chunk_page,
                }
            )
        overlap = buf[-2:] if len(buf) > 2 else []
        buf = list(overlap)
        buf_len = sum(len(line) + 1 for line in buf)
        chunk_start_line = max(1, end_line - len(overlap) + 1)
        chunk_page = current_page

    for idx, line in enumerate(lines, start=1):
        if is_pdf:
            m = PAGE_MARKER_RE.fullmatch(line.strip())
            if m:
                if buf:
                    _flush(idx - 1)
                current_page = int(m.group(1))
                chunk_start_line = idx + 1
                chunk_page = current_page
                continue

        if not buf:
            chunk_start_line = idx
            chunk_page = current_page
        buf.append(line)
        buf_len += len(line) + 1
        if buf_len >= max_chunk_chars:
            _flush(idx)

    if buf:
        _flush(len(lines))
    return chunks


async def embed_texts_lm_studio(
    texts: list[str],
    *,
    base_url: str,
    model: str,
    timeout_seconds: float = 4.0,
    client_factory: Callable[..., Any] | None = None,
) -> tuple[list[list[float]] | None, str | None]:
    """Request local embeddings from LM Studio /v1/embeddings without faking offline results."""
    if not texts:
        return [], None
    try:
        validated_base = validate_loopback_url(base_url, allow_path=False).rstrip("/")
        url = f"{validated_base}/v1/embeddings"
    except Exception as exc:
        return None, redact_text(str(exc))

    try:
        if client_factory is not None:
            client = client_factory()
        else:
            client = httpx.AsyncClient(
                follow_redirects=False,
                timeout=httpx.Timeout(timeout_seconds),
            )
        async with client:
            resp = await client.post(
                url,
                json={"model": model, "input": texts},
            )
            if resp.status_code != 200:
                return None, f"Embeddings HTTP {resp.status_code}"
            data = resp.json()
            items = data.get("data") if isinstance(data, dict) else None
            if not isinstance(items, list) or len(items) != len(texts):
                return None, "Malformed embeddings response"
            vectors: list[list[float]] = []
            for item in sorted(items, key=lambda x: int(x.get("index", 0))):
                emb = item.get("embedding")
                if not isinstance(emb, list) or not emb:
                    return None, "Empty embedding vector"
                vectors.append([float(v) for v in emb])
            return vectors, None
    except Exception as exc:
        return None, f"{type(exc).__name__}: {redact_text(str(exc))}"


class VaultIndexer:
    """Indexes explicitly allowlisted local folders into Knowledge Vault."""

    def __init__(
        self,
        store: VaultStore,
        *,
        lm_base_url_getter: Callable[[], str],
        embedding_model_getter: Callable[[], str],
        chunk_size_getter: Callable[[], int],
        client_factory: Callable[..., Any] | None = None,
    ) -> None:
        self.store = store
        self._lm_base_url_getter = lm_base_url_getter
        self._embedding_model_getter = embedding_model_getter
        self._chunk_size_getter = chunk_size_getter
        self._client_factory = client_factory
        self._audit = get_audit_logger()
        self._progress: dict[str, Any] = {
            "running": False,
            "folder_id": None,
            "processed_files": 0,
            "total_files": 0,
            "skipped_unchanged": 0,
            "indexed_chunks": 0,
            "embeddings_status": "idle",
            "last_error": None,
            "last_completed_at": None,
        }

    def status(self) -> dict[str, Any]:
        """Return current indexing progress + persisted vault totals."""
        return {
            **self._progress,
            **self.store.stats(),
        }

    def _collect_folder_files(self, root: Path) -> list[Path]:
        resolved_root = root.resolve()
        files: list[Path] = []
        for dirpath, dirnames, filenames in os.walk(resolved_root, followlinks=False):
            cur = Path(dirpath)
            dirnames[:] = sorted(
                d
                for d in dirnames
                if d not in _SKIP_DIR_NAMES
                and not d.startswith(".")
                and not (cur / d).is_symlink()
            )
            for fname in sorted(filenames):
                candidate = cur / fname
                if candidate.is_symlink() or _is_skippable_file(candidate):
                    continue
                try:
                    resolved_file = candidate.resolve()
                    if not resolved_file.is_relative_to(resolved_root):
                        continue
                    st = resolved_file.stat()
                except (OSError, RuntimeError):
                    continue
                if st.st_size <= 0 or st.st_size > MAX_VAULT_FILE_BYTES:
                    continue
                files.append(candidate)
        return files

    def _extract_file_text(self, path: Path, data: bytes) -> tuple[str, bool]:
        ext = path.suffix.lower()
        if ext == ".pdf":
            res = _extract_pdf_sync(data)
            return str(res.get("extracted_text", "")), True
        if ext == ".docx":
            res = _extract_docx_sync(data)
            return str(res.get("extracted_text", "")), False
        return data.decode("utf-8", errors="replace"), False

    async def index_folders(self, *, folder_id: str | None = None) -> dict[str, Any]:
        """Index one folder or all enabled folders incrementally with SHA-256 checks."""
        folders = (
            [self.store.get_folder(folder_id)]
            if folder_id
            else [f for f in self.store.list_folders() if f.get("enabled")]
        )
        file_plan: list[tuple[dict[str, Any], Path]] = []
        active_by_folder: dict[str, set[str]] = {}

        for folder in folders:
            fid = str(folder["folder_id"])
            resolved = validate_vault_folder_path(folder["path"])
            discovered = self._collect_folder_files(resolved)
            active_by_folder[fid] = {str(p.resolve()) for p in discovered}
            for p in discovered:
                file_plan.append((folder, p))

        self._progress.update(
            {
                "running": True,
                "folder_id": folder_id,
                "processed_files": 0,
                "total_files": len(file_plan),
                "skipped_unchanged": 0,
                "indexed_chunks": 0,
                "embeddings_status": "checking",
                "last_error": None,
            }
        )

        lm_url = self._lm_base_url_getter()
        emb_model = self._embedding_model_getter()
        chunk_size = self._chunk_size_getter()
        emb_online = True
        emb_error: str | None = None

        try:
            for folder, file_path in file_plan:
                fid = str(folder["folder_id"])
                ns = str(folder["namespace"])
                abs_path = str(file_path.resolve())
                try:
                    raw_bytes = file_path.read_bytes()
                    st = file_path.stat()
                except OSError:
                    self._progress["processed_files"] += 1
                    continue

                sha = hashlib.sha256(raw_bytes).hexdigest()
                existing = self.store.get_file_record(abs_path)
                if existing is not None and existing.get("sha256") == sha:
                    self._progress["skipped_unchanged"] += 1
                    self._progress["processed_files"] += 1
                    continue

                try:
                    text, is_pdf = self._extract_file_text(file_path, raw_bytes)
                except Exception as exc:
                    emb_error = redact_text(str(exc))
                    self._progress["processed_files"] += 1
                    continue

                chunks = chunk_extracted_text(text, max_chunk_chars=chunk_size, is_pdf=is_pdf)
                if not chunks:
                    self._progress["processed_files"] += 1
                    continue

                if emb_online:
                    for offset in range(0, len(chunks), EMBED_BATCH_SIZE):
                        batch = chunks[offset : offset + EMBED_BATCH_SIZE]
                        vectors, err = await embed_texts_lm_studio(
                            [c["content"] for c in batch],
                            base_url=lm_url,
                            model=emb_model,
                            client_factory=self._client_factory,
                        )
                        if vectors is None:
                            emb_online = False
                            emb_error = err or "Embeddings endpoint unavailable"
                            break
                        for item, vec in zip(batch, vectors, strict=True):
                            item["embedding"] = vec

                inserted = self.store.upsert_file_chunks(
                    folder_id=fid,
                    path_str=abs_path,
                    namespace=ns,
                    sha256=sha,
                    size_bytes=len(raw_bytes),
                    mtime=float(st.st_mtime),
                    chunks=chunks,
                )
                self._progress["indexed_chunks"] += inserted
                self._progress["processed_files"] += 1

            for fid, active_set in active_by_folder.items():
                self.store.prune_missing_files(fid, active_set)
                self.store.mark_folder_indexed(fid)

            self._progress["embeddings_status"] = (
                "hybrid_ready" if emb_online else "offline_fts_only"
            )
            self._progress["last_error"] = emb_error
            self._progress["last_completed_at"] = datetime.now(timezone.utc).isoformat()
            self._audit.record(
                "vault.index.complete",
                outcome=self._progress["embeddings_status"],
                actor="operator",
                details={
                    "folders": len(folders),
                    "total_files": len(file_plan),
                    "skipped_unchanged": self._progress["skipped_unchanged"],
                    "indexed_chunks": self._progress["indexed_chunks"],
                },
            )
        finally:
            self._progress["running"] = False

        return self.status()
