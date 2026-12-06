"""Secure credential lookup for Gemini API without printing or persisting keys."""

from __future__ import annotations

import os
import threading
from typing import Any

import keyring

KEYRING_SERVICE = "tim-mcp-bridge"
KEYRING_USERNAME = "gemini_api_key"
TEMU_BORG_KEYRING_USERNAME = "temu_borg_api_key"

_ALLOWED_SECRET_NAMES = frozenset({KEYRING_USERNAME, TEMU_BORG_KEYRING_USERNAME})
_RUNTIME_LOCK = threading.Lock()
_RUNTIME_SECRETS: dict[str, str] = {}


def set_runtime_secret(name: str, value: str | None) -> None:
    """Set or clear an in-memory secret synced securely from the Tauri keyring host."""
    norm = name.strip()
    if norm not in _ALLOWED_SECRET_NAMES:
        raise ValueError(f"Unsupported runtime secret key: {name!r}")
    with _RUNTIME_LOCK:
        if value is None or not value.strip():
            _RUNTIME_SECRETS.pop(norm, None)
        else:
            _RUNTIME_SECRETS[norm] = value.strip()


def clear_runtime_secret(name: str) -> None:
    """Remove an in-memory runtime secret override."""
    set_runtime_secret(name, None)


def _lookup_secret(
    keyring_username: str, env_names: tuple[str, ...]
) -> tuple[str | None, str]:
    with _RUNTIME_LOCK:
        runtime_val = _RUNTIME_SECRETS.get(keyring_username)
    if runtime_val:
        return runtime_val, "runtime_keyring"
    for env_name in env_names:
        raw = os.environ.get(env_name)
        if raw and raw.strip():
            return raw.strip(), f"env:{env_name}"
    try:
        stored = keyring.get_password(KEYRING_SERVICE, keyring_username)
        if stored and stored.strip():
            return stored.strip(), "keyring"
    except Exception:
        return None, "none"
    return None, "none"


def get_gemini_api_key() -> tuple[str | None, str]:
    """Read Gemini API key strictly from runtime handshake, env vars, or OS keyring."""
    return _lookup_secret(KEYRING_USERNAME, ("GEMINI_API_KEY", "GOOGLE_API_KEY"))


def gemini_key_status() -> dict[str, Any]:
    """Return non-secret availability status for Gemini API credentials."""
    key, source = get_gemini_api_key()
    return {
        "configured": bool(key),
        "source": source,
    }


def get_temu_borg_api_key() -> tuple[str | None, str]:
    """Read optional Temu Borg API key from runtime handshake, env var, or OS keyring."""
    return _lookup_secret(TEMU_BORG_KEYRING_USERNAME, ("TEMU_BORG_API_KEY",))


def temu_borg_key_status() -> dict[str, Any]:
    """Return non-secret availability status for Temu Borg API credentials."""
    key, source = get_temu_borg_api_key()
    return {
        "configured": bool(key),
        "source": source,
    }
