"""Secure credential lookup for Gemini API without printing or persisting keys."""

from __future__ import annotations

import os
from typing import Any

import keyring

KEYRING_SERVICE = "tim-mcp-bridge"
KEYRING_USERNAME = "gemini_api_key"


def get_gemini_api_key() -> tuple[str | None, str]:
    """Read Gemini API key strictly from environment variables or OS keyring."""
    for env_name in ("GEMINI_API_KEY", "GOOGLE_API_KEY"):
        raw = os.environ.get(env_name)
        if raw and raw.strip():
            return raw.strip(), f"env:{env_name}"
    try:
        stored = keyring.get_password(KEYRING_SERVICE, KEYRING_USERNAME)
        if stored and stored.strip():
            return stored.strip(), "keyring"
    except Exception:
        # Headless or locked keyring backends should fall back cleanly to unconfigured.
        return None, "none"
    return None, "none"


def gemini_key_status() -> dict[str, Any]:
    """Return non-secret availability status for Gemini API credentials."""
    key, source = get_gemini_api_key()
    return {
        "configured": bool(key),
        "source": source,
    }
