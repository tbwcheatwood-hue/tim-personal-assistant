"""Secure credential lookup for Gemini API and opt-in adapters without printing or persisting keys."""

from __future__ import annotations

import os
import re
import threading
from typing import Any

import keyring

KEYRING_SERVICE = "tim-mcp-bridge"
KEYRING_USERNAME = "gemini_api_key"
TEMU_BORG_KEYRING_USERNAME = "temu_borg_api_key"
EMAIL_IMAP_PASSWORD_USERNAME = "email_imap_password"
EMAIL_GMAIL_OAUTH_TOKEN_USERNAME = "email_gmail_oauth_token"
PEER_SYNC_TOKEN_USERNAME = "peer_sync_token"
PEER_SYNC_PASSPHRASE_USERNAME = "peer_sync_passphrase"

_ALLOWED_SECRET_NAMES = frozenset(
    {
        KEYRING_USERNAME,
        TEMU_BORG_KEYRING_USERNAME,
        EMAIL_IMAP_PASSWORD_USERNAME,
        EMAIL_GMAIL_OAUTH_TOKEN_USERNAME,
        PEER_SYNC_TOKEN_USERNAME,
        PEER_SYNC_PASSPHRASE_USERNAME,
    }
)
_MCP_TOKEN_RE = re.compile(r"^mcp_token_[a-z0-9][a-z0-9_-]{0,31}$")
_RUNTIME_LOCK = threading.Lock()
_RUNTIME_SECRETS: dict[str, str] = {}

_ENV_FALLBACKS: dict[str, tuple[str, ...]] = {
    KEYRING_USERNAME: ("GEMINI_API_KEY", "GOOGLE_API_KEY"),
    TEMU_BORG_KEYRING_USERNAME: ("TEMU_BORG_API_KEY",),
    EMAIL_IMAP_PASSWORD_USERNAME: ("TIM_EMAIL_IMAP_PASSWORD",),
    EMAIL_GMAIL_OAUTH_TOKEN_USERNAME: ("TIM_EMAIL_GMAIL_OAUTH_TOKEN",),
    PEER_SYNC_TOKEN_USERNAME: ("TIM_PEER_SYNC_TOKEN",),
    PEER_SYNC_PASSPHRASE_USERNAME: ("TIM_PEER_SYNC_PASSPHRASE",),
}


def is_allowed_secret_name(name: str) -> bool:
    """Return True iff name is an allowlisted static key or valid mcp_token_<server_id>."""
    norm = str(name or "").strip()
    return norm in _ALLOWED_SECRET_NAMES or bool(_MCP_TOKEN_RE.fullmatch(norm))


def mcp_token_secret_name(server_id: str) -> str:
    """Return canonical keyring secret name for an MCP server bearer token."""
    candidate = f"mcp_token_{str(server_id or '').strip()}"
    if not is_allowed_secret_name(candidate):
        raise ValueError(f"Invalid MCP server ID for token secret: {server_id!r}")
    return candidate


def set_runtime_secret(name: str, value: str | None) -> None:
    """Set or clear an in-memory secret synced securely from the Tauri keyring host."""
    norm = str(name or "").strip()
    if not is_allowed_secret_name(norm):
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


def get_secret(name: str) -> tuple[str | None, str]:
    """Read an allowlisted credential from runtime handshake, env vars, or OS keyring."""
    norm = str(name or "").strip()
    if not is_allowed_secret_name(norm):
        raise ValueError(f"Unsupported secret key: {name!r}")
    return _lookup_secret(norm, _ENV_FALLBACKS.get(norm, ()))


def secret_status(name: str) -> dict[str, Any]:
    """Return non-secret availability status for an allowlisted credential."""
    key, source = get_secret(name)
    return {
        "configured": bool(key),
        "source": source,
    }


def get_gemini_api_key() -> tuple[str | None, str]:
    """Read Gemini API key strictly from runtime handshake, env vars, or OS keyring."""
    return _lookup_secret(KEYRING_USERNAME, _ENV_FALLBACKS[KEYRING_USERNAME])


def gemini_key_status() -> dict[str, Any]:
    """Return non-secret availability status for Gemini API credentials."""
    key, source = get_gemini_api_key()
    return {
        "configured": bool(key),
        "source": source,
    }


def get_temu_borg_api_key() -> tuple[str | None, str]:
    """Read optional Temu Borg API key from runtime handshake, env var, or OS keyring."""
    return _lookup_secret(
        TEMU_BORG_KEYRING_USERNAME, _ENV_FALLBACKS[TEMU_BORG_KEYRING_USERNAME]
    )


def temu_borg_key_status() -> dict[str, Any]:
    """Return non-secret availability status for Temu Borg API credentials."""
    key, source = get_temu_borg_api_key()
    return {
        "configured": bool(key),
        "source": source,
    }
