"""Bounded, fail-closed multi-format attachment ingestion for Gemini and LM Studio turns."""

from __future__ import annotations

import asyncio
import atexit
import base64
import gzip
import hashlib
import io
import logging
import mimetypes
import os
import shutil
import stat
import struct
import tarfile
import tempfile
import threading
import uuid
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from bridge.audit import get_audit_logger, redact_text
from bridge.policy import PolicyViolationError, utc_now_iso

MAX_ATTACHMENT_BYTES = 20 * 1024 * 1024  # 20 MiB per file
MAX_TURN_ATTACHMENT_BYTES = 50 * 1024 * 1024  # 50 MiB per turn
MAX_ATTACHMENTS_PER_TURN = 10
MAX_EXTRACTED_TEXT_BYTES = 64 * 1024  # 64 KiB extracted text per file
MAX_ARCHIVE_MEMBERS = 100
MAX_ARCHIVE_UNCOMPRESSED_BYTES = 25 * 1024 * 1024  # 25 MiB per archive
MAX_ARCHIVE_RATIO = 20.0
EXTRACTION_TIMEOUT_SECONDS = 10.0
MAX_PREVIEW_THUMBNAIL_BYTES = 2 * 1024 * 1024
MAX_GEMINI_INLINE_DOC_BYTES = 15 * 1024 * 1024

_LOG = logging.getLogger(__name__)

_TEXT_EXTENSIONS = frozenset(
    {
        ".txt",
        ".md",
        ".markdown",
        ".json",
        ".jsonl",
        ".yaml",
        ".yml",
        ".toml",
        ".csv",
        ".tsv",
        ".log",
        ".py",
        ".pyi",
        ".rs",
        ".ts",
        ".tsx",
        ".js",
        ".jsx",
        ".mjs",
        ".cjs",
        ".html",
        ".htm",
        ".css",
        ".scss",
        ".sql",
        ".sh",
        ".bash",
        ".zsh",
        ".xml",
        ".ini",
        ".cfg",
        ".conf",
        ".env",
        ".dockerfile",
        ".gitignore",
        ".go",
        ".java",
        ".c",
        ".h",
        ".cpp",
        ".hpp",
    }
)

_IMAGE_MIME_BY_EXT: dict[str, str] = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".gif": "image/gif",
}

_AUDIO_MIME_BY_EXT: dict[str, str] = {
    ".wav": "audio/wav",
    ".mp3": "audio/mp3",
    ".ogg": "audio/ogg",
    ".m4a": "audio/m4a",
    ".flac": "audio/flac",
}

_DOC_MIME_BY_EXT: dict[str, str] = {
    ".pdf": "application/pdf",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
}

_GEMINI_AUDIO_MIMES = frozenset({"audio/wav", "audio/mp3", "audio/ogg", "audio/m4a", "audio/flac"})


def sanitize_attachment_filename(name: str | None) -> str:
    """Return a bounded, path-free display filename safe for headers and UI rendering."""
    raw = str(name or "").replace("\\", "/")
    base = raw.rsplit("/", 1)[-1]
    cleaned = "".join(ch for ch in base if ord(ch) >= 32 and ch != "\x7f").strip()
    if not cleaned or cleaned in {".", ".."}:
        return "attachment.bin"
    return cleaned[:160]


def _truncate_utf8(text: str, max_bytes: int = MAX_EXTRACTED_TEXT_BYTES) -> tuple[str, bool]:
    encoded = text.encode("utf-8", errors="replace")
    if len(encoded) <= max_bytes:
        return text, False
    marker = "\n[TRUNCATED]"
    budget = max(0, max_bytes - len(marker.encode("utf-8")))
    sliced = encoded[:budget].decode("utf-8", errors="ignore").rstrip()
    return f"{sliced}{marker}", True


def _looks_like_text(data: bytes) -> bool:
    if not data:
        return True
    sample = data[:8192]
    if b"\x00" in sample:
        return False
    try:
        sample.decode("utf-8")
    except UnicodeDecodeError:
        return False
    control = sum(1 for b in sample if b < 32 and b not in (9, 10, 13))
    return (control / max(1, len(sample))) < 0.05


def _detect_zip_subtype(data: bytes, ext: str) -> tuple[str, str]:
    if ext in {".docx", ".xlsx"}:
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as zf:
                names = set(zf.namelist())
                if "word/document.xml" in names:
                    return (_DOC_MIME_BY_EXT[".docx"], "document")
                if "xl/workbook.xml" in names:
                    return (_DOC_MIME_BY_EXT[".xlsx"], "document")
        except (zipfile.BadZipFile, OSError):
            pass
    return ("application/zip", "archive")


def detect_mime_and_category(
    filename: str, data: bytes, hint_mime: str | None = None
) -> tuple[str, str]:
    """Identify MIME type and category using magic bytes first, then extension fallback."""
    ext = Path(filename.lower()).suffix
    if filename.lower().endswith(".tar.gz"):
        ext = ".tar.gz"

    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return ("image/png", "image")
    if data.startswith(b"\xff\xd8\xff"):
        return ("image/jpeg", "image")
    if data.startswith((b"GIF87a", b"GIF89a")):
        return ("image/gif", "image")
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return ("image/webp", "image")
    if data.startswith(b"%PDF-"):
        return ("application/pdf", "document")
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WAVE":
        return ("audio/wav", "audio")
    if data.startswith(b"OggS"):
        return ("audio/ogg", "audio")
    if data.startswith(b"fLaC"):
        return ("audio/flac", "audio")
    if data.startswith(b"ID3") or (len(data) >= 2 and data[0] == 0xFF and (data[1] & 0xE0) == 0xE0):
        return ("audio/mp3", "audio")
    if len(data) >= 12 and data[4:8] == b"ftyp" and ext in {".m4a", ".mp4", ".aac"}:
        return ("audio/m4a", "audio")
    if data.startswith((b"PK\x03\x04", b"PK\x05\x06")):
        return _detect_zip_subtype(data, ext)
    if data.startswith(b"\x1f\x8b") and ext in {".tar.gz", ".tgz", ".gz"}:
        return ("application/gzip", "archive")
    if len(data) > 262 and data[257:262] == b"ustar":
        return ("application/x-tar", "archive")

    if ext in _DOC_MIME_BY_EXT:
        return (_DOC_MIME_BY_EXT[ext], "document")
    if ext in _IMAGE_MIME_BY_EXT:
        return (_IMAGE_MIME_BY_EXT[ext], "image")
    if ext in _AUDIO_MIME_BY_EXT:
        return (_AUDIO_MIME_BY_EXT[ext], "audio")
    if ext in {".zip", ".tar", ".tar.gz", ".tgz"}:
        mime = "application/gzip" if ext in {".tar.gz", ".tgz"} else (
            "application/x-tar" if ext == ".tar" else "application/zip"
        )
        return (mime, "archive")
    if ext in _TEXT_EXTENSIONS or Path(filename).name.lower() in {"dockerfile", "makefile"}:
        guessed, _ = mimetypes.guess_type(filename)
        return (guessed or "text/plain", "text")
    if _looks_like_text(data):
        clean_hint = (hint_mime or "").split(";")[0].strip().lower()
        if clean_hint.startswith("text/") or clean_hint in {"application/json", "application/xml"}:
            return (clean_hint, "text")
        guessed, _ = mimetypes.guess_type(filename)
        return (guessed or "text/plain", "text")

    clean_hint = (hint_mime or "").split(";")[0].strip().lower()
    if clean_hint and "/" in clean_hint and len(clean_hint) <= 100:
        return (clean_hint, "binary")
    return ("application/octet-stream", "binary")


def _parse_image_dimensions(mime_type: str, data: bytes) -> tuple[int, int] | None:
    try:
        if mime_type == "image/png" and len(data) >= 24:
            w, h = struct.unpack(">II", data[16:24])
            return (w, h)
        if mime_type == "image/gif" and len(data) >= 10:
            w, h = struct.unpack("<HH", data[6:10])
            return (w, h)
        if mime_type == "image/webp" and len(data) >= 30:
            chunk = data[12:16]
            if chunk == b"VP8 " and len(data) >= 30:
                w, h = struct.unpack("<HH", data[26:30])
                return (w & 0x3FFF, h & 0x3FFF)
            if chunk == b"VP8L" and len(data) >= 25:
                bits = struct.unpack("<I", data[21:25])[0]
                return ((bits & 0x3FFF) + 1, ((bits >> 14) & 0x3FFF) + 1)
            if chunk == b"VP8X" and len(data) >= 30:
                w = int.from_bytes(data[24:27], "little") + 1
                h = int.from_bytes(data[27:30], "little") + 1
                return (w, h)
        if mime_type == "image/jpeg":
            idx = 2
            while idx + 4 <= len(data):
                if data[idx] != 0xFF:
                    break
                marker = data[idx + 1]
                idx += 2
                if marker in {0xD8, 0xD9} or 0xD0 <= marker <= 0xD7:
                    continue
                if idx + 2 > len(data):
                    break
                seg_len = struct.unpack(">H", data[idx : idx + 2])[0]
                if seg_len < 2 or idx + seg_len > len(data):
                    break
                if marker in {0xC0, 0xC1, 0xC2} and idx + 7 <= len(data):
                    h, w = struct.unpack(">HH", data[idx + 3 : idx + 7])
                    return (w, h)
                idx += seg_len
    except (struct.error, ValueError):
        return None
    return None


def _validate_archive_member_path(name: str) -> None:
    normalized = name.replace("\\", "/")
    if not normalized or normalized.startswith("/") or "\x00" in normalized:
        raise PolicyViolationError(f"Unsafe archive path rejected: {redact_text(name[:80])!r}")
    if len(normalized) >= 2 and normalized[1] == ":":
        raise PolicyViolationError(
            f"Drive-prefixed archive path rejected: {redact_text(name[:80])!r}"
        )
    parts = [part for part in normalized.split("/") if part]
    if ".." in parts:
        raise PolicyViolationError(f"Archive path traversal rejected: {redact_text(name[:80])!r}")


def _extract_pdf_sync(data: bytes) -> dict[str, Any]:
    from pypdf import PdfReader

    reader = PdfReader(io.BytesIO(data), strict=False)
    if reader.is_encrypted:
        return {
            "status": "unsupported",
            "page_count": len(reader.pages),
            "extracted_text": "",
            "truncated": False,
            "warning": "PDF is encrypted; text could not be extracted locally.",
            "error": None,
        }
    pages_out: list[str] = []
    running = 0
    for idx, page in enumerate(reader.pages, start=1):
        txt = (page.extract_text() or "").strip()
        if txt:
            block = f"--- Page {idx} ---\n{txt}"
            pages_out.append(block)
            running += len(block.encode("utf-8", errors="replace"))
            if running > MAX_EXTRACTED_TEXT_BYTES + 2048:
                break
    joined = "\n\n".join(pages_out)
    bounded, truncated = _truncate_utf8(joined)
    return {
        "status": "truncated" if truncated else "ready",
        "page_count": len(reader.pages),
        "extracted_text": bounded,
        "truncated": truncated,
        "warning": None if joined else "No selectable text found in PDF (may be scanned images).",
        "error": None,
    }


def _extract_docx_sync(data: bytes) -> dict[str, Any]:
    from docx import Document

    doc = Document(io.BytesIO(data))
    lines: list[str] = []
    for para in doc.paragraphs:
        if para.text.strip():
            lines.append(para.text.strip())
    for table in doc.tables:
        for row in table.rows:
            cells = [cell.text.strip().replace("\n", " ") for cell in row.cells]
            if any(cells):
                lines.append(" | ".join(cells))
    bounded, truncated = _truncate_utf8("\n".join(lines))
    return {
        "status": "truncated" if truncated else "ready",
        "page_count": None,
        "extracted_text": bounded,
        "truncated": truncated,
        "warning": None,
        "error": None,
    }


def _extract_xlsx_sync(data: bytes) -> dict[str, Any]:
    from openpyxl import load_workbook

    wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    try:
        chunks: list[str] = []
        running = 0
        for sheet_name in wb.sheetnames:
            ws = wb[sheet_name]
            chunks.append(f"=== Sheet: {sheet_name} ===")
            for row in ws.iter_rows(values_only=True):
                vals = ["" if v is None else str(v) for v in row]
                if any(vals):
                    line = "\t".join(vals)
                    chunks.append(line)
                    running += len(line.encode("utf-8", errors="replace")) + 1
                    if running > MAX_EXTRACTED_TEXT_BYTES + 2048:
                        break
            if running > MAX_EXTRACTED_TEXT_BYTES + 2048:
                break
        bounded, truncated = _truncate_utf8("\n".join(chunks))
        return {
            "status": "truncated" if truncated else "ready",
            "page_count": len(wb.sheetnames),
            "extracted_text": bounded,
            "truncated": truncated,
            "warning": None,
            "error": None,
        }
    finally:
        wb.close()


def _extract_zip_archive_sync(data: bytes) -> dict[str, Any]:
    compressed_len = max(1, len(data))
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        infos = zf.infolist()
        if len(infos) > MAX_ARCHIVE_MEMBERS:
            raise PolicyViolationError(
                f"Archive exceeds maximum member limit ({MAX_ARCHIVE_MEMBERS})"
            )

        manifest_lines: list[str] = []
        text_sections: list[str] = []
        declared_total = 0
        actual_total = 0
        text_budget_left = MAX_EXTRACTED_TEXT_BYTES

        for info in infos:
            _validate_archive_member_path(info.filename)
            unix_mode = (info.external_attr >> 16) & 0xFFFF
            if stat.S_ISLNK(unix_mode):
                raise PolicyViolationError(
                    f"Archive symlink entry rejected: {redact_text(info.filename[:80])!r}"
                )
            if info.flag_bits & 0x1:
                raise PolicyViolationError("Encrypted archives are rejected by ingestion policy")
            declared_total += max(0, info.file_size)
            if declared_total > MAX_ARCHIVE_UNCOMPRESSED_BYTES:
                raise PolicyViolationError(
                    f"Archive exceeds {MAX_ARCHIVE_UNCOMPRESSED_BYTES} byte extraction limit"
                )
            if not info.is_dir() and compressed_len >= 1024:
                ratio = declared_total / compressed_len
                if ratio > MAX_ARCHIVE_RATIO:
                    raise PolicyViolationError(
                        f"Archive expansion ratio {ratio:.1f}x exceeds {MAX_ARCHIVE_RATIO}x limit"
                    )

        for info in infos:
            if info.is_dir():
                manifest_lines.append(f"[dir]  {info.filename}")
                continue
            with zf.open(info, "r") as member_fh:
                member_bytes = member_fh.read(MAX_ARCHIVE_UNCOMPRESSED_BYTES - actual_total + 1)
            actual_total += len(member_bytes)
            if actual_total > MAX_ARCHIVE_UNCOMPRESSED_BYTES:
                raise PolicyViolationError(
                    f"Archive exceeds {MAX_ARCHIVE_UNCOMPRESSED_BYTES} byte extraction limit"
                )
            if len(member_bytes) > compressed_len and compressed_len >= 1024:
                ratio = actual_total / compressed_len
                if ratio > MAX_ARCHIVE_RATIO:
                    raise PolicyViolationError(
                        f"Archive expansion ratio {ratio:.1f}x exceeds {MAX_ARCHIVE_RATIO}x limit"
                    )

            clean_member = sanitize_attachment_filename(info.filename)
            ext = Path(clean_member.lower()).suffix
            manifest_lines.append(f"[file] {info.filename} ({len(member_bytes)} bytes)")
            if (
                text_budget_left > 256
                and (ext in _TEXT_EXTENSIONS or _looks_like_text(member_bytes))
            ):
                decoded = member_bytes.decode("utf-8", errors="replace")
                snippet, _ = _truncate_utf8(decoded, max_bytes=min(16 * 1024, text_budget_left))
                section = f"\n--- {info.filename} ---\n{snippet}"
                text_sections.append(section)
                text_budget_left -= len(section.encode("utf-8", errors="replace"))

        combined = (
            f"Archive Manifest ({len(infos)} entries, {actual_total} bytes uncompressed):\n"
            + "\n".join(manifest_lines)
            + ("\n" + "\n".join(text_sections) if text_sections else "")
        )
        bounded, truncated = _truncate_utf8(combined)
        return {
            "status": "truncated" if truncated else "ready",
            "page_count": len(infos),
            "extracted_text": bounded,
            "truncated": truncated,
            "warning": None,
            "error": None,
        }


def _extract_tar_archive_sync(data: bytes, *, gzipped: bool) -> dict[str, Any]:
    compressed_len = max(1, len(data))
    raw_bytes = data
    if gzipped:
        with gzip.GzipFile(fileobj=io.BytesIO(data), mode="rb") as gz:
            raw_bytes = gz.read(MAX_ARCHIVE_UNCOMPRESSED_BYTES + 1)
        if len(raw_bytes) > MAX_ARCHIVE_UNCOMPRESSED_BYTES:
            raise PolicyViolationError(
                f"Archive exceeds {MAX_ARCHIVE_UNCOMPRESSED_BYTES} byte extraction limit"
            )
        if compressed_len >= 1024 and (len(raw_bytes) / compressed_len) > MAX_ARCHIVE_RATIO:
            raise PolicyViolationError("Compressed archive expansion ratio exceeds safety limit")

    with tarfile.open(fileobj=io.BytesIO(raw_bytes), mode="r:") as tf:
        members = tf.getmembers()
        if len(members) > MAX_ARCHIVE_MEMBERS:
            raise PolicyViolationError(
                f"Archive exceeds maximum member limit ({MAX_ARCHIVE_MEMBERS})"
            )
        manifest_lines: list[str] = []
        text_sections: list[str] = []
        actual_total = 0
        text_budget_left = MAX_EXTRACTED_TEXT_BYTES

        for member in members:
            _validate_archive_member_path(member.name)
            if member.issym() or member.islnk():
                raise PolicyViolationError(
                    f"Archive link entry rejected: {redact_text(member.name[:80])!r}"
                )
            if member.isdir():
                manifest_lines.append(f"[dir]  {member.name}")
                continue
            if not member.isreg():
                raise PolicyViolationError(
                    f"Unsupported special tar entry rejected: {redact_text(member.name[:80])!r}"
                )
            actual_total += max(0, member.size)
            if actual_total > MAX_ARCHIVE_UNCOMPRESSED_BYTES:
                raise PolicyViolationError(
                    f"Archive exceeds {MAX_ARCHIVE_UNCOMPRESSED_BYTES} byte extraction limit"
                )
            extracted_fh = tf.extractfile(member)
            member_bytes = (
                extracted_fh.read(MAX_ARCHIVE_UNCOMPRESSED_BYTES) if extracted_fh else b""
            )
            clean_member = sanitize_attachment_filename(member.name)
            ext = Path(clean_member.lower()).suffix
            manifest_lines.append(f"[file] {member.name} ({len(member_bytes)} bytes)")
            if (
                text_budget_left > 256
                and (ext in _TEXT_EXTENSIONS or _looks_like_text(member_bytes))
            ):
                decoded = member_bytes.decode("utf-8", errors="replace")
                snippet, _ = _truncate_utf8(decoded, max_bytes=min(16 * 1024, text_budget_left))
                section = f"\n--- {member.name} ---\n{snippet}"
                text_sections.append(section)
                text_budget_left -= len(section.encode("utf-8", errors="replace"))

        combined = (
            f"Archive Manifest ({len(members)} entries, {actual_total} bytes uncompressed):\n"
            + "\n".join(manifest_lines)
            + ("\n" + "\n".join(text_sections) if text_sections else "")
        )
        bounded, truncated = _truncate_utf8(combined)
        return {
            "status": "truncated" if truncated else "ready",
            "page_count": len(members),
            "extracted_text": bounded,
            "truncated": truncated,
            "warning": None,
            "error": None,
        }


def _extract_attachment_sync(
    *, filename: str, mime_type: str, category: str, data: bytes
) -> dict[str, Any]:
    if category == "text":
        text = data.decode("utf-8", errors="replace")
        bounded, truncated = _truncate_utf8(text)
        return {
            "status": "truncated" if truncated else "ready",
            "page_count": None,
            "extracted_text": bounded,
            "truncated": truncated,
            "warning": None,
            "error": None,
            "width": None,
            "height": None,
        }

    if category == "image":
        dims = _parse_image_dimensions(mime_type, data)
        if dims is None:
            return {
                "status": "error",
                "page_count": None,
                "extracted_text": "",
                "truncated": False,
                "warning": None,
                "error": f"Corrupt or unreadable {mime_type} image header",
                "width": None,
                "height": None,
            }
        return {
            "status": "ready",
            "page_count": None,
            "extracted_text": f"Image dimensions: {dims[0]}x{dims[1]} ({mime_type})",
            "truncated": False,
            "warning": None,
            "error": None,
            "width": dims[0],
            "height": dims[1],
        }

    if category == "audio":
        return {
            "status": "ready",
            "page_count": None,
            "extracted_text": f"Audio file ({mime_type}, {len(data)} bytes)",
            "truncated": False,
            "warning": None,
            "error": None,
            "width": None,
            "height": None,
        }

    if category == "document":
        if mime_type == "application/pdf":
            res = _extract_pdf_sync(data)
        elif mime_type == _DOC_MIME_BY_EXT[".docx"]:
            res = _extract_docx_sync(data)
        elif mime_type == _DOC_MIME_BY_EXT[".xlsx"]:
            res = _extract_xlsx_sync(data)
        else:
            res = {
                "status": "unsupported",
                "page_count": None,
                "extracted_text": "",
                "truncated": False,
                "warning": f"Unsupported document type: {mime_type}",
                "error": None,
            }
        return {**res, "width": None, "height": None}

    if category == "archive":
        if mime_type == "application/zip":
            res = _extract_zip_archive_sync(data)
        elif mime_type == "application/gzip":
            res = _extract_tar_archive_sync(data, gzipped=True)
        elif mime_type == "application/x-tar":
            res = _extract_tar_archive_sync(data, gzipped=False)
        else:
            res = {
                "status": "unsupported",
                "page_count": None,
                "extracted_text": "",
                "truncated": False,
                "warning": f"Unsupported archive format: {mime_type}",
                "error": None,
            }
        return {**res, "width": None, "height": None}

    return {
        "status": "unsupported",
        "page_count": None,
        "extracted_text": "",
        "truncated": False,
        "warning": (
            f"Binary file ({mime_type}) cannot be inspected directly; only metadata is attached."
        ),
        "error": None,
        "width": None,
        "height": None,
    }


@dataclass(frozen=True)
class AttachmentRecord:
    """In-session metadata and isolated staging file reference for an uploaded attachment."""

    id: str
    filename: str
    size_bytes: int
    sha256: str
    mime_type: str
    category: str
    status: str  # ready | truncated | unsupported | error
    truncated: bool
    estimated_tokens: int
    page_count: int | None
    width: int | None
    height: int | None
    extracted_text: str
    warning: str | None
    error: str | None
    thumbnail_data_url: str | None
    file_path: Path
    created_at: str

    def to_meta_dict(self) -> dict[str, Any]:
        """Serialize safe metadata for UI chips and chat messages."""
        return {
            "id": self.id,
            "filename": self.filename,
            "size_bytes": self.size_bytes,
            "sha256": self.sha256,
            "mime_type": self.mime_type,
            "category": self.category,
            "status": self.status,
            "truncated": self.truncated,
            "estimated_tokens": self.estimated_tokens,
            "page_count": self.page_count,
            "width": self.width,
            "height": self.height,
            "warning": self.warning,
            "error": self.error,
            "thumbnail_data_url": self.thumbnail_data_url,
            "created_at": self.created_at,
        }

    def to_preview_dict(self) -> dict[str, Any]:
        """Serialize read-only preview modal payload."""
        image_data_url: str | None = None
        if self.category == "image" and self.status == "ready":
            if self.thumbnail_data_url is not None:
                image_data_url = self.thumbnail_data_url
            elif self.file_path.is_file() and self.size_bytes <= 5 * 1024 * 1024:
                b64 = base64.b64encode(self.file_path.read_bytes()).decode("ascii")
                image_data_url = f"data:{self.mime_type};base64,{b64}"
        return {
            **self.to_meta_dict(),
            "text_preview": self.extracted_text,
            "image_data_url": image_data_url,
        }


class AttachmentStore:
    """Isolated per-session 0600 attachment staging directory with SHA-256 dedup & cleanup."""

    def __init__(self, base_dir: Path | None = None) -> None:
        self._lock = threading.Lock()
        self._audit = get_audit_logger()
        if base_dir is not None:
            base_dir.mkdir(parents=True, exist_ok=True)
            self._dir = base_dir
        else:
            self._dir = Path(tempfile.mkdtemp(prefix="tim-bridge-att-"))
        if os.name == "posix":
            os.chmod(self._dir, 0o700)
        self._records: dict[str, AttachmentRecord] = {}
        self._by_sha: dict[str, str] = {}
        atexit.register(self.cleanup)

    @property
    def staging_dir(self) -> Path:
        """Return the isolated attachment staging directory path."""
        return self._dir

    def _write_staged_bytes(self, attachment_id: str, data: bytes) -> Path:
        self._dir.mkdir(parents=True, exist_ok=True)
        target = self._dir / f"{attachment_id}.bin"
        if os.name == "posix":
            fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "wb") as fh:
                fh.write(data)
            os.chmod(target, 0o600)
        else:
            target.write_bytes(data)
        return target

    async def stage_bytes(
        self, *, filename: str, data: bytes, mime_hint: str | None = None
    ) -> dict[str, Any]:
        """Validate bounds, detect MIME/category, parse safely, and stage with 0600 mode."""
        if not isinstance(data, (bytes, bytearray)):
            raise PolicyViolationError("Attachment payload must be raw bytes")
        raw = bytes(data)
        if len(raw) == 0:
            raise PolicyViolationError("Cannot attach an empty (0-byte) file")
        if len(raw) > MAX_ATTACHMENT_BYTES:
            raise PolicyViolationError(
                f"Attachment exceeds {MAX_ATTACHMENT_BYTES // (1024 * 1024)} MiB per-file limit"
            )

        clean_name = sanitize_attachment_filename(filename)
        digest = hashlib.sha256(raw).hexdigest()
        with self._lock:
            existing_id = self._by_sha.get(digest)
            if existing_id and existing_id in self._records:
                existing_rec = self._records[existing_id]
                if existing_rec.file_path.is_file():
                    return existing_rec.to_meta_dict()

        mime_type, category = detect_mime_and_category(clean_name, raw, mime_hint)

        try:
            parsed = await asyncio.wait_for(
                asyncio.to_thread(
                    _extract_attachment_sync,
                    filename=clean_name,
                    mime_type=mime_type,
                    category=category,
                    data=raw,
                ),
                timeout=EXTRACTION_TIMEOUT_SECONDS,
            )
        except TimeoutError:
            parsed = {
                "status": "error",
                "page_count": None,
                "extracted_text": "",
                "truncated": False,
                "warning": None,
                "error": f"Extraction timed out after {EXTRACTION_TIMEOUT_SECONDS}s",
                "width": None,
                "height": None,
            }
        except PolicyViolationError:
            raise
        except Exception as exc:
            parsed = {
                "status": "error",
                "page_count": None,
                "extracted_text": "",
                "truncated": False,
                "warning": None,
                "error": redact_text(f"Failed parsing {mime_type}: {type(exc).__name__}: {exc}"),
                "width": None,
                "height": None,
            }

        att_id = f"att_{uuid.uuid4().hex[:12]}"
        staged_path = self._write_staged_bytes(att_id, raw)
        extracted_text = str(parsed.get("extracted_text", ""))
        thumb_url: str | None = None
        if (
            category == "image"
            and parsed.get("status") == "ready"
            and len(raw) <= MAX_PREVIEW_THUMBNAIL_BYTES
        ):
            thumb_b64 = base64.b64encode(raw).decode("ascii")
            thumb_url = f"data:{mime_type};base64,{thumb_b64}"

        estimated_tokens = (
            max(1, len(extracted_text) // 4)
            if extracted_text
            else (258 if category == "image" else max(1, min(len(raw) // 64, 8000)))
        )

        record = AttachmentRecord(
            id=att_id,
            filename=clean_name,
            size_bytes=len(raw),
            sha256=digest,
            mime_type=mime_type,
            category=category,
            status=str(parsed.get("status", "ready")),
            truncated=bool(parsed.get("truncated", False)),
            estimated_tokens=estimated_tokens,
            page_count=parsed.get("page_count"),
            width=parsed.get("width"),
            height=parsed.get("height"),
            extracted_text=extracted_text,
            warning=parsed.get("warning"),
            error=parsed.get("error"),
            thumbnail_data_url=thumb_url,
            file_path=staged_path,
            created_at=utc_now_iso(),
        )
        with self._lock:
            self._records[att_id] = record
            self._by_sha[digest] = att_id

        self._audit.record(
            "attachment.staged",
            outcome=record.status,
            actor="operator",
            details={
                "id": att_id,
                "filename": redact_text(clean_name[:64]),
                "mime_type": mime_type,
                "category": category,
                "size_bytes": len(raw),
                "sha256": digest[:16],
            },
        )
        return record.to_meta_dict()

    def get_preview(self, attachment_id: str) -> dict[str, Any] | None:
        """Return read-only preview payload for an active session attachment."""
        with self._lock:
            rec = self._records.get(attachment_id)
        return rec.to_preview_dict() if rec is not None else None

    def resolve_many(self, attachment_ids: list[str]) -> list[AttachmentRecord]:
        """Resolve and validate bounded attachment list for a single chat turn."""
        if len(attachment_ids) > MAX_ATTACHMENTS_PER_TURN:
            raise PolicyViolationError(
                f"Too many attachments ({len(attachment_ids)} > {MAX_ATTACHMENTS_PER_TURN})"
            )
        seen: set[str] = set()
        resolved: list[AttachmentRecord] = []
        total_bytes = 0
        with self._lock:
            for raw_id in attachment_ids:
                att_id = raw_id.strip()
                if not att_id or att_id in seen:
                    continue
                seen.add(att_id)
                rec = self._records.get(att_id)
                if rec is None or not rec.file_path.is_file():
                    raise PolicyViolationError(f"Attachment {att_id!r} was not found in session")
                total_bytes += rec.size_bytes
                if total_bytes > MAX_TURN_ATTACHMENT_BYTES:
                    raise PolicyViolationError(
                        "Combined attachments exceed "
                        f"{MAX_TURN_ATTACHMENT_BYTES // (1024 * 1024)} MiB per turn"
                    )
                resolved.append(rec)
        return resolved

    def remove(self, attachment_id: str) -> bool:
        """Remove one attachment from session staging and delete its temporary file."""
        with self._lock:
            rec = self._records.pop(attachment_id, None)
            if rec is None:
                return False
            if self._by_sha.get(rec.sha256) == attachment_id:
                self._by_sha.pop(rec.sha256, None)
        rec.file_path.unlink(missing_ok=True)
        return True

    def clear(self) -> int:
        """Delete all staged attachments for the current session."""
        with self._lock:
            items = list(self._records.values())
            self._records.clear()
            self._by_sha.clear()
        for rec in items:
            rec.file_path.unlink(missing_ok=True)
        return len(items)

    def cleanup(self) -> None:
        """Remove the temporary staging directory cleanly on shutdown."""
        self.clear()
        shutil.rmtree(self._dir, ignore_errors=True)


def _format_untrusted_text_block(rec: AttachmentRecord, body: str) -> str:
    extra = f' pages="{rec.page_count}"' if rec.page_count is not None else ""
    if rec.truncated:
        extra += ' truncated="true"'
    return (
        f'<untrusted_attachment name="{rec.filename}" mime="{rec.mime_type}" '
        f'size_bytes="{rec.size_bytes}" sha256="{rec.sha256}"{extra} '
        f'untrusted_data="true">\n{body}\n</untrusted_attachment>'
    )


def build_gemini_input(message: str, records: list[AttachmentRecord]) -> tuple[Any, list[str]]:
    """Build Gemini Interactions API multimodal ContentParam list + honest warnings."""
    if not records:
        return message, []

    warnings: list[str] = []
    parts: list[dict[str, Any]] = [
        {"type": "text", "text": message.strip() or "Please inspect the attached file(s)."}
    ]

    for rec in records:
        if rec.warning:
            warnings.append(f"{rec.filename}: {rec.warning}")
        if rec.error:
            warnings.append(f"{rec.filename}: {rec.error}")

        raw = rec.file_path.read_bytes() if rec.file_path.is_file() else b""
        if rec.category == "image" and rec.status == "ready" and raw:
            parts.append(
                {
                    "type": "image",
                    "mime_type": rec.mime_type,
                    "data": base64.b64encode(raw).decode("ascii"),
                }
            )
            continue

        if (
            rec.category == "document"
            and rec.mime_type == "application/pdf"
            and raw
            and len(raw) <= MAX_GEMINI_INLINE_DOC_BYTES
        ):
            parts.append(
                {
                    "type": "document",
                    "mime_type": "application/pdf",
                    "data": base64.b64encode(raw).decode("ascii"),
                }
            )
            if rec.extracted_text:
                parts.append(
                    {
                        "type": "text",
                        "text": _format_untrusted_text_block(rec, rec.extracted_text),
                    }
                )
            continue

        if (
            rec.category == "audio"
            and rec.mime_type in _GEMINI_AUDIO_MIMES
            and raw
            and len(raw) <= MAX_GEMINI_INLINE_DOC_BYTES
        ):
            parts.append(
                {
                    "type": "audio",
                    "mime_type": rec.mime_type,
                    "data": base64.b64encode(raw).decode("ascii"),
                }
            )
            continue

        body = rec.extracted_text or (
            rec.warning
            or rec.error
            or f"Binary/unparsed file metadata only ({rec.mime_type}, {rec.size_bytes} bytes)."
        )
        parts.append({"type": "text", "text": _format_untrusted_text_block(rec, body)})

    return parts, warnings


def _transcribe_audio_bytes_sync(raw: bytes, stt_service: Any) -> str | None:
    if stt_service is None or not raw:
        return None
    transcriber = getattr(stt_service, "_transcriber", None)
    if callable(transcriber):
        res = transcriber(raw)
        txt = str(res.get("text", "")).strip()
        return txt or None
    get_model = getattr(stt_service, "_get_whisper_model", None)
    if callable(get_model):
        model = get_model()
        segments, _ = model.transcribe(io.BytesIO(raw), vad_filter=True)
        txt = " ".join(
            getattr(seg, "text", "").strip()
            for seg in segments
            if getattr(seg, "text", "").strip()
        ).strip()
        return txt or None
    return None


async def build_lm_studio_user_content(
    message: str,
    records: list[AttachmentRecord],
    *,
    supports_vision: bool,
    stt_service: Any = None,
) -> tuple[Any, list[str]]:
    """Build bounded OpenAI-compatible LM Studio user content + model capability warnings."""
    if not records:
        return message, []

    warnings: list[str] = []
    text_blocks: list[str] = [message.strip() or "Please inspect the attached file(s)."]
    image_parts: list[dict[str, Any]] = []

    for rec in records:
        if rec.warning:
            warnings.append(f"{rec.filename}: {rec.warning}")
        if rec.error:
            warnings.append(f"{rec.filename}: {rec.error}")

        raw = rec.file_path.read_bytes() if rec.file_path.is_file() else b""
        if rec.category == "image" and rec.status == "ready" and raw:
            if supports_vision:
                b64 = base64.b64encode(raw).decode("ascii")
                image_parts.append(
                    {
                        "type": "image_url",
                        "image_url": {"url": f"data:{rec.mime_type};base64,{b64}"},
                    }
                )
                text_blocks.append(
                    _format_untrusted_text_block(
                        rec,
                        f"Attached image ({rec.width}x{rec.height}, {rec.mime_type}) "
                        "sent visually.",
                    )
                )
            else:
                warn = (
                    f"Active LM Studio model does not report vision support; "
                    f"image '{rec.filename}' could not be sent visually."
                )
                warnings.append(warn)
                text_blocks.append(
                    _format_untrusted_text_block(
                        rec,
                        f"{warn} Metadata: {rec.width}x{rec.height}, {rec.size_bytes} bytes.",
                    )
                )
            continue

        if rec.category == "audio" and raw:
            transcript: str | None = None
            try:
                transcript = await asyncio.wait_for(
                    asyncio.to_thread(_transcribe_audio_bytes_sync, raw, stt_service),
                    timeout=EXTRACTION_TIMEOUT_SECONDS,
                )
            except Exception as exc:
                _LOG.debug("Local audio transcription fallback skipped: %s", exc)
            if transcript:
                text_blocks.append(
                    _format_untrusted_text_block(
                        rec, f"Local Whisper transcript:\n{transcript}"
                    )
                )
            else:
                warn = (
                    f"Local LM Studio model cannot ingest raw audio '{rec.filename}' directly "
                    f"and local STT transcription produced no text."
                )
                warnings.append(warn)
                text_blocks.append(_format_untrusted_text_block(rec, warn))
            continue

        body = rec.extracted_text or (
            rec.warning
            or rec.error
            or f"Binary/unparsed file metadata only ({rec.mime_type}, {rec.size_bytes} bytes)."
        )
        text_blocks.append(_format_untrusted_text_block(rec, body))

    combined_text = "\n\n".join(text_blocks)
    if image_parts:
        return [{"type": "text", "text": combined_text}, *image_parts], warnings
    return combined_text, warnings
