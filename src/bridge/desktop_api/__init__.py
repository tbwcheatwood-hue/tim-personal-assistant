"""Loopback-only authenticated HTTP/SSE API for the Tauri v2 desktop assistant."""

from __future__ import annotations

from bridge.desktop_api.app import (
    _read_handshake_from_stdin,
    _read_token_from_stdin,
    create_desktop_app,
    main,
)
from bridge.desktop_api.common import (
    MAX_ATTACHMENT_BYTES,
    MAX_JSON_BODY_BYTES,
    MIN_BEARER_TOKEN_LEN,
    SSE_KEEPALIVE_INTERVAL_SECONDS,
    DesktopBridgeContext,
)
from bridge.voice.audio import list_input_devices, list_output_devices

__all__ = [
    "DesktopBridgeContext",
    "MAX_ATTACHMENT_BYTES",
    "MAX_JSON_BODY_BYTES",
    "MIN_BEARER_TOKEN_LEN",
    "SSE_KEEPALIVE_INTERVAL_SECONDS",
    "_read_handshake_from_stdin",
    "_read_token_from_stdin",
    "create_desktop_app",
    "list_input_devices",
    "list_output_devices",
    "main",
]
