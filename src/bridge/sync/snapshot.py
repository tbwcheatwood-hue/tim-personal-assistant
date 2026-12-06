"""Argon2id + AES-256-GCM encrypted backup snapshots with SHA-256 manifest and atomic rollback."""

from __future__ import annotations

import base64
import hashlib
import io
import json
import os
import shutil
import sqlite3
import tarfile
import tempfile
import threading
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.argon2 import Argon2id

from bridge.audit import get_audit_logger, redact_text
from bridge.policy import PolicyViolationError, utc_now_iso
from bridge.policy_patterns import contains_secret_like_material
from bridge.version import get_version

SNAPSHOT_MAGIC = b"TIMSNAP1\n"
MAX_SNAPSHOT_ARCHIVE_BYTES = 250 * 1024 * 1024
MAX_PASSPHRASE_CHARS = 256
MIN_PASSPHRASE_CHARS = 8

_DB_FILENAMES: tuple[str, ...] = (
    "memory.db",
    "conversations.db",
    "actions.db",
    "vault.db",
    "telemetry_usage.db",
    "calendar_tasks.db",
)
_CONFIG_FILENAMES: tuple[str, ...] = (
    "settings.json",
    "mcp_servers.json",
    "homelab_allowlist.json",
)
_FORBIDDEN_FILENAMES = frozenset(
    {"secrets.json", ".env", "audit.jsonl", "id_rsa", "id_ed25519"}
)
_ARGON2_MEMORY_COST = 65536
_ARGON2_ITERATIONS = 2
_ARGON2_LANES = 2
_SNAPSHOT_LOCK = threading.Lock()
_BLOCKED_SNAPSHOT_SYSTEM_PREFIXES = (
    "/etc",
    "/usr",
    "/bin",
    "/sbin",
    "/proc",
    "/sys",
    "/dev",
    "/boot",
    "/lib",
    "/lib64",
    "/var/run",
    "/System",
    "/Windows",
)


def _validate_snapshot_file_path(raw_path: Path | str) -> Path:
    text = str(raw_path or "").strip()
    if not text or "\x00" in text or "://" in text:
        raise PolicyViolationError("Invalid snapshot file path")
    candidate = Path(text)
    if ".." in candidate.parts:
        raise PolicyViolationError("Snapshot path must not contain traversal segments ('..')")
    expanded = candidate.expanduser()
    if expanded.is_symlink():
        raise PolicyViolationError("Snapshot file path must not be a symlink")
    resolved = expanded.resolve()
    posix = resolved.as_posix().rstrip("/") or "/"
    if posix == "/":
        raise PolicyViolationError("Invalid root snapshot file path")
    for prefix in _BLOCKED_SNAPSHOT_SYSTEM_PREFIXES:
        if posix == prefix or posix.startswith(prefix + "/"):
            raise PolicyViolationError(f"System directory cannot be used for snapshots: {posix}")
    return resolved


def _derive_key(
    passphrase: str,
    salt: bytes,
    *,
    iterations: int = _ARGON2_ITERATIONS,
    lanes: int = _ARGON2_LANES,
    memory_cost: int = _ARGON2_MEMORY_COST,
) -> bytes:
    if not isinstance(passphrase, str) or len(passphrase) < MIN_PASSPHRASE_CHARS:
        raise PolicyViolationError(
            f"Snapshot passphrase must be at least {MIN_PASSPHRASE_CHARS} characters"
        )
    if len(passphrase) > MAX_PASSPHRASE_CHARS:
        raise PolicyViolationError("Snapshot passphrase exceeds 256 characters")
    kdf = Argon2id(
        salt=salt,
        length=32,
        iterations=iterations,
        lanes=lanes,
        memory_cost=memory_cost,
    )
    return kdf.derive(passphrase.encode("utf-8"))


def _is_forbidden_relpath(relpath: str) -> bool:
    parts = [p for p in Path(relpath).parts if p not in {"", "."}]
    if not parts or ".." in parts or relpath.startswith("/"):
        return True
    name = parts[-1].lower()
    if name in _FORBIDDEN_FILENAMES or name.startswith(".env"):
        return True
    if Path(name).suffix.lower() in {".pem", ".key", ".p12", ".pfx"}:
        return True
    return False


def _sqlite_consistent_backup(src: Path, dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    src_conn = sqlite3.connect(str(src), timeout=5.0)
    dst_conn = sqlite3.connect(str(dst), timeout=5.0)
    try:
        src_conn.backup(dst_conn)
    finally:
        dst_conn.close()
        src_conn.close()


def _verify_sqlite_integrity(db_path: Path) -> None:
    conn = sqlite3.connect(str(db_path), timeout=5.0)
    try:
        row = conn.execute("PRAGMA integrity_check;").fetchone()
        if not row or str(row[0]).lower() != "ok":
            raise PolicyViolationError(f"SQLite integrity check failed for {db_path.name}")
    finally:
        conn.close()


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _reject_conflicting_newer_local(
    manifest: dict[str, Any],
    planned_writes: list[tuple[Path, bytes, str]],
) -> None:
    """Refuse a peer restore that would overwrite newer local bytes."""
    created_raw = str(manifest.get("created_at") or "")
    try:
        created = datetime.fromisoformat(created_raw)
    except ValueError as exc:
        raise PolicyViolationError("Snapshot manifest created_at is invalid") from exc
    if created.tzinfo is None:
        created = created.replace(tzinfo=timezone.utc)
    for dst, blob, _kind in planned_writes:
        if not dst.is_file():
            continue
        current = dst.read_bytes()
        if _sha256_bytes(current) == _sha256_bytes(blob):
            continue
        local_mtime = datetime.fromtimestamp(dst.stat().st_mtime, timezone.utc)
        if local_mtime > created:
            raise PolicyViolationError(
                f"Peer snapshot conflicts with newer local file {dst.name}"
            )


def build_encrypted_snapshot_bytes(
    *,
    data_dir: Path,
    settings_dir: Path,
    passphrase: str,
) -> tuple[bytes, dict[str, Any]]:
    """Create an Argon2id + AES-256-GCM encrypted snapshot payload excluding all secrets."""
    with _SNAPSHOT_LOCK:
        return _build_encrypted_snapshot_bytes_locked(
            data_dir=data_dir,
            settings_dir=settings_dir,
            passphrase=passphrase,
        )


def _build_encrypted_snapshot_bytes_locked(
    *,
    data_dir: Path,
    settings_dir: Path,
    passphrase: str,
) -> tuple[bytes, dict[str, Any]]:
    resolved_data = Path(data_dir).expanduser().resolve()
    resolved_settings = Path(settings_dir).expanduser().resolve()

    with tempfile.TemporaryDirectory(prefix="tim_snap_export_") as tmp:
        stage = Path(tmp)
        manifest_entries: list[dict[str, Any]] = []
        payload_blobs: dict[str, bytes] = {}

        for fname in _DB_FILENAMES:
            src_db = resolved_data / fname
            if not src_db.is_file():
                continue
            tmp_db = stage / fname
            _sqlite_consistent_backup(src_db, tmp_db)
            raw = tmp_db.read_bytes()
            rel = f"data/{fname}"
            payload_blobs[rel] = raw
            manifest_entries.append(
                {
                    "relpath": rel,
                    "kind": "db",
                    "filename": fname,
                    "sha256": _sha256_bytes(raw),
                    "size_bytes": len(raw),
                }
            )

        for fname in _CONFIG_FILENAMES:
            src_cfg = resolved_settings / fname
            if not src_cfg.is_file():
                continue
            raw = src_cfg.read_bytes()
            if contains_secret_like_material(raw.decode("utf-8", errors="ignore")):
                raise PolicyViolationError(
                    f"Refusing to export snapshot: secret-like material detected in {fname}"
                )
            rel = f"settings/{fname}"
            payload_blobs[rel] = raw
            manifest_entries.append(
                {
                    "relpath": rel,
                    "kind": "config",
                    "filename": fname,
                    "sha256": _sha256_bytes(raw),
                    "size_bytes": len(raw),
                }
            )

        manifest = {
            "format": "TIMSNAP1",
            "bridge_version": get_version(),
            "created_at": utc_now_iso(),
            "secrets_excluded": True,
            "excluded_patterns": sorted(_FORBIDDEN_FILENAMES),
            "files": manifest_entries,
        }
        manifest_bytes = (
            json.dumps(manifest, indent=2, sort_keys=True) + "\n"
        ).encode("utf-8")

        tar_buf = io.BytesIO()
        with tarfile.open(fileobj=tar_buf, mode="w:gz") as tf:
            m_info = tarfile.TarInfo(name="manifest.json")
            m_info.size = len(manifest_bytes)
            m_info.mode = 0o600
            tf.addfile(m_info, io.BytesIO(manifest_bytes))
            for rel, blob in sorted(payload_blobs.items()):
                info = tarfile.TarInfo(name=rel)
                info.size = len(blob)
                info.mode = 0o600
                tf.addfile(info, io.BytesIO(blob))

        salt = os.urandom(16)
        nonce = os.urandom(12)
        key = _derive_key(passphrase, salt)
        header = {
            "version": 1,
            "kdf": "argon2id",
            "cipher": "aes-256-gcm",
            "salt_b64": base64.b64encode(salt).decode("ascii"),
            "nonce_b64": base64.b64encode(nonce).decode("ascii"),
            "argon2": {
                "iterations": _ARGON2_ITERATIONS,
                "lanes": _ARGON2_LANES,
                "memory_cost": _ARGON2_MEMORY_COST,
            },
        }
        aad = json.dumps(header, sort_keys=True, separators=(",", ":")).encode("utf-8")
        ciphertext = AESGCM(key).encrypt(nonce, tar_buf.getvalue(), aad)
        archive_bytes = SNAPSHOT_MAGIC + aad + b"\n" + ciphertext
        summary = {
            "bridge_version": manifest["bridge_version"],
            "created_at": manifest["created_at"],
            "secrets_excluded": True,
            "file_count": len(manifest_entries),
            "files": manifest_entries,
            "archive_bytes": len(archive_bytes),
            "archive_sha256": _sha256_bytes(archive_bytes),
        }
        return archive_bytes, summary


def export_encrypted_snapshot(
    *,
    data_dir: Path,
    settings_dir: Path,
    output_path: Path,
    passphrase: str,
) -> dict[str, Any]:
    """Export an encrypted snapshot archive to output_path with 0600 permissions."""
    resolved_out = _validate_snapshot_file_path(output_path)
    if resolved_out.is_dir():
        raise PolicyViolationError("output_path must be a file path, not a directory")
    resolved_out.parent.mkdir(parents=True, exist_ok=True)
    archive_bytes, summary = build_encrypted_snapshot_bytes(
        data_dir=data_dir,
        settings_dir=settings_dir,
        passphrase=passphrase,
    )
    tmp_out = resolved_out.with_suffix(resolved_out.suffix + ".tmp")
    if os.name == "posix":
        fd = os.open(tmp_out, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        try:
            with os.fdopen(fd, "wb") as fh:
                fh.write(archive_bytes)
        except Exception:
            tmp_out.unlink(missing_ok=True)
            raise
    else:
        tmp_out.write_bytes(archive_bytes)
    os.replace(tmp_out, resolved_out)
    if os.name == "posix":
        os.chmod(resolved_out, 0o600)
    get_audit_logger().record(
        "sync.snapshot.export",
        outcome="ok",
        actor="operator",
        details={
            "file_count": summary["file_count"],
            "archive_bytes": summary["archive_bytes"],
            "archive_sha256": summary["archive_sha256"],
        },
    )
    return {"output_path": str(resolved_out), **summary}


def restore_encrypted_snapshot_bytes(
    *,
    archive_bytes: bytes,
    passphrase: str,
    data_dir: Path,
    settings_dir: Path,
    swap_hook: Callable[[Path, Path], None] | None = None,
    reject_if_local_newer: bool = False,
) -> dict[str, Any]:
    """Decrypt, SHA-256 verify, and atomically restore a snapshot with automatic rollback."""
    with _SNAPSHOT_LOCK:
        return _restore_encrypted_snapshot_bytes_locked(
            archive_bytes=archive_bytes,
            passphrase=passphrase,
            data_dir=data_dir,
            settings_dir=settings_dir,
            swap_hook=swap_hook,
            reject_if_local_newer=reject_if_local_newer,
        )


def _restore_encrypted_snapshot_bytes_locked(
    *,
    archive_bytes: bytes,
    passphrase: str,
    data_dir: Path,
    settings_dir: Path,
    swap_hook: Callable[[Path, Path], None] | None = None,
    reject_if_local_newer: bool = False,
) -> dict[str, Any]:
    if not isinstance(archive_bytes, (bytes, bytearray)) or len(archive_bytes) > MAX_SNAPSHOT_ARCHIVE_BYTES:
        raise PolicyViolationError("Snapshot archive exceeds allowed size or is invalid")
    raw = bytes(archive_bytes)
    if not raw.startswith(SNAPSHOT_MAGIC):
        raise PolicyViolationError("Invalid snapshot archive header")
    rest = raw[len(SNAPSHOT_MAGIC) :]
    nl_idx = rest.find(b"\n")
    if nl_idx <= 0:
        raise PolicyViolationError("Malformed snapshot header")
    aad = rest[:nl_idx]
    ciphertext = rest[nl_idx + 1 :]
    try:
        header = json.loads(aad.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise PolicyViolationError("Corrupt snapshot metadata header") from exc
    if header.get("kdf") != "argon2id" or header.get("cipher") != "aes-256-gcm":
        raise PolicyViolationError("Unsupported snapshot cipher suite")

    try:
        salt = base64.b64decode(header["salt_b64"])
        nonce = base64.b64decode(header["nonce_b64"])
        a2 = header.get("argon2") or {}
        if not isinstance(a2, dict):
            raise PolicyViolationError("Unsupported Argon2 parameters in snapshot header")
        iterations = int(a2.get("iterations", _ARGON2_ITERATIONS))
        lanes = int(a2.get("lanes", _ARGON2_LANES))
        memory_cost = int(a2.get("memory_cost", _ARGON2_MEMORY_COST))
        if not (1 <= iterations <= 8 and 1 <= lanes <= 8 and 8192 <= memory_cost <= 262144):
            raise PolicyViolationError("Unsupported Argon2 parameters in snapshot header")
        key = _derive_key(
            passphrase,
            salt,
            iterations=iterations,
            lanes=lanes,
            memory_cost=memory_cost,
        )
        plaintext = AESGCM(key).decrypt(nonce, ciphertext, aad)
    except PolicyViolationError:
        raise
    except (KeyError, ValueError, TypeError, InvalidTag) as exc:
        raise PolicyViolationError(
            "Invalid passphrase or corrupted encrypted snapshot"
        ) from exc

    extracted_blobs: dict[str, bytes] = {}
    try:
        with tarfile.open(fileobj=io.BytesIO(plaintext), mode="r:gz") as tf:
            total_unpacked = 0
            for member in tf.getmembers():
                if not member.isfile() or _is_forbidden_relpath(member.name):
                    raise PolicyViolationError(
                        f"Prohibited archive member rejected: {member.name!r}"
                    )
                total_unpacked += member.size
                if total_unpacked > MAX_SNAPSHOT_ARCHIVE_BYTES:
                    raise PolicyViolationError("Extracted snapshot exceeds size limit")
                fh = tf.extractfile(member)
                if fh is None:
                    raise PolicyViolationError(f"Unreadable archive member: {member.name}")
                extracted_blobs[member.name] = fh.read()
    except tarfile.TarError as exc:
        raise PolicyViolationError(f"Corrupt tar payload: {redact_text(str(exc))}") from exc

    manifest_raw = extracted_blobs.get("manifest.json")
    if manifest_raw is None:
        raise PolicyViolationError("Snapshot archive missing manifest.json")
    manifest = json.loads(manifest_raw.decode("utf-8"))
    manifest_files = manifest.get("files")
    if not isinstance(manifest_files, list):
        raise PolicyViolationError("Snapshot manifest has invalid files list")

    target_data = Path(data_dir).expanduser().resolve()
    target_settings = Path(settings_dir).expanduser().resolve()
    target_data.mkdir(parents=True, exist_ok=True)
    target_settings.mkdir(parents=True, exist_ok=True)

    planned_writes: list[tuple[Path, bytes, str]] = []
    for entry in manifest_files:
        rel = str(entry.get("relpath", ""))
        expected_sha = str(entry.get("sha256", ""))
        kind = str(entry.get("kind", ""))
        fname = str(entry.get("filename", ""))
        if _is_forbidden_relpath(rel) or rel not in extracted_blobs:
            raise PolicyViolationError(f"Manifest entry missing or invalid: {rel!r}")
        blob = extracted_blobs[rel]
        if _sha256_bytes(blob) != expected_sha:
            raise PolicyViolationError(f"SHA-256 verification failed for {rel}")
        if kind == "db" and fname in _DB_FILENAMES:
            dst = target_data / fname
        elif kind == "config" and fname in _CONFIG_FILENAMES:
            dst = target_settings / fname
        else:
            raise PolicyViolationError(f"Unsupported restore target: {rel}")
        planned_writes.append((dst, blob, kind))

    if reject_if_local_newer:
        _reject_conflicting_newer_local(manifest, planned_writes)

    with tempfile.TemporaryDirectory(prefix="tim_snap_restore_") as tmp:
        tmp_root = Path(tmp)
        stage_dir = tmp_root / "stage"
        rollback_dir = tmp_root / "rollback"
        stage_dir.mkdir(parents=True, exist_ok=True)
        rollback_dir.mkdir(parents=True, exist_ok=True)

        # Stage and verify SQLite integrity before mutating live files
        staged_items: list[tuple[Path, Path]] = []
        for idx, (dst, blob, kind) in enumerate(planned_writes):
            staged_path = stage_dir / f"{idx}_{dst.name}"
            staged_path.write_bytes(blob)
            if kind == "db":
                _verify_sqlite_integrity(staged_path)
            else:
                parsed = json.loads(blob.decode("utf-8"))
                if not isinstance(parsed, dict):
                    raise PolicyViolationError(f"Invalid JSON object in {dst.name}")
            staged_items.append((staged_path, dst))

        # Back up existing destinations for atomic rollback
        backups: list[tuple[Path, Path | None]] = []
        for idx, (_staged_path, dst) in enumerate(staged_items):
            if dst.exists():
                bak = rollback_dir / f"{idx}_{dst.name}"
                shutil.copy2(dst, bak)
                backups.append((dst, bak))
            else:
                backups.append((dst, None))

        try:
            for idx, (staged_path, dst) in enumerate(staged_items):
                if swap_hook is not None:
                    swap_hook(staged_path, dst)
                tmp_live = dst.with_name(f".restore_{idx}_{dst.name}.tmp")
                shutil.copyfile(staged_path, tmp_live)
                os.replace(tmp_live, dst)
                if os.name == "posix":
                    os.chmod(dst, 0o600)
                for wal_ext in ("-wal", "-shm"):
                    sidecar = Path(str(dst) + wal_ext)
                    if sidecar.exists():
                        sidecar.unlink(missing_ok=True)
        except Exception as exc:
            for dst, bak in backups:
                if bak is not None and bak.exists():
                    shutil.copyfile(bak, dst)
                else:
                    dst.unlink(missing_ok=True)
            raise PolicyViolationError(
                f"Snapshot restore failed and rolled back cleanly: {redact_text(str(exc))}"
            ) from exc

    get_audit_logger().record(
        "sync.snapshot.restore",
        outcome="ok",
        actor="operator",
        details={"restored_files": len(planned_writes)},
    )
    return {
        "restored": True,
        "restored_files": [str(dst) for _s, dst in staged_items],
        "file_count": len(planned_writes),
        "secrets_excluded": True,
    }


def restore_encrypted_snapshot(
    *,
    archive_path: Path,
    passphrase: str,
    data_dir: Path,
    settings_dir: Path,
    swap_hook: Callable[[Path, Path], None] | None = None,
) -> dict[str, Any]:
    """Read an encrypted `.timsnap` archive from disk and atomically restore it."""
    resolved = _validate_snapshot_file_path(archive_path)
    if not resolved.is_file():
        raise PolicyViolationError(f"Snapshot archive not found: {resolved}")
    if resolved.stat().st_size > MAX_SNAPSHOT_ARCHIVE_BYTES:
        raise PolicyViolationError("Snapshot archive exceeds maximum size")
    return restore_encrypted_snapshot_bytes(
        archive_bytes=resolved.read_bytes(),
        passphrase=passphrase,
        data_dir=data_dir,
        settings_dir=settings_dir,
        swap_hook=swap_hook,
    )
