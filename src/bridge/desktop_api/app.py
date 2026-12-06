"""Starlette application factory and CLI entrypoint for the desktop API."""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

import uvicorn
from starlette.applications import Starlette
from starlette.middleware import Middleware

from bridge.audit import get_audit_logger
from bridge.desktop_api.adapters import build_adapter_routes
from bridge.desktop_api.approvals import build_approval_routes
from bridge.desktop_api.attachments import build_attachment_routes
from bridge.desktop_api.chat import build_chat_routes
from bridge.desktop_api.common import (
    DesktopBridgeContext,
    _LoopbackAndAuthMiddleware,
)
from bridge.desktop_api.mcp_hub import build_mcp_hub_routes
from bridge.desktop_api.settings import build_settings_routes
from bridge.desktop_api.sync import build_sync_routes
from bridge.desktop_api.vault import build_vault_routes
from bridge.desktop_api.voice import build_voice_routes
from bridge.orchestrator.secrets import is_allowed_secret_name, set_runtime_secret
from bridge.policy import LOOPBACK_HOSTS, BridgeConfig, PolicyViolationError
from bridge.settings_store import SettingsStore, default_settings_path
from bridge.version import get_version


def create_desktop_app(ctx: DesktopBridgeContext) -> Starlette:
    """Create the authenticated loopback Starlette ASGI application."""
    audit = get_audit_logger()
    routes = [
        *build_adapter_routes(ctx, audit),
        *build_chat_routes(ctx, audit),
        *build_attachment_routes(ctx, audit),
        *build_approval_routes(ctx, audit),
        *build_voice_routes(ctx, audit),
        *build_settings_routes(ctx, audit),
        *build_mcp_hub_routes(ctx, audit),
        *build_vault_routes(ctx, audit),
        *build_sync_routes(ctx, audit),
    ]

    @asynccontextmanager
    async def _lifespan(_app: Starlette) -> AsyncIterator[None]:
        if ctx.settings.peer_sync_enabled:
            try:
                await ctx.peer_sync.start_listener()
            except Exception:
                pass
        try:
            yield
        finally:
            await ctx.peer_sync.stop_listener()
            await ctx.mcp_hub.shutdown()
            ctx.attachments.cleanup()

    return Starlette(
        routes=routes,
        middleware=[Middleware(_LoopbackAndAuthMiddleware, ctx=ctx, audit=audit)],
        lifespan=_lifespan,
    )


def _read_handshake_from_stdin() -> tuple[str, dict[str, str]]:
    raw = sys.stdin.readline()
    if not raw:
        raise PolicyViolationError("Expected JSON token line on stdin")
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise PolicyViolationError("Invalid JSON token payload on stdin") from exc
    if not isinstance(parsed, dict) or not isinstance(parsed.get("token"), str):
        raise PolicyViolationError("stdin payload must contain string 'token'")
    raw_secrets = parsed.get("secrets")
    secrets_map: dict[str, str] = {}
    if isinstance(raw_secrets, dict):
        for k, v in raw_secrets.items():
            if isinstance(k, str) and isinstance(v, str) and v.strip():
                secrets_map[k.strip()] = v.strip()
    return parsed["token"].strip(), secrets_map


def _read_token_from_stdin() -> str:
    token, _ = _read_handshake_from_stdin()
    return token


def main(argv: list[str] | None = None) -> int:
    """Start the authenticated loopback desktop API server."""
    parser = argparse.ArgumentParser(description="Tim Personal Assistant Desktop API")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8766)
    parser.add_argument(
        "--token-stdin",
        action="store_true",
        help="Read 1-line JSON {'token': '...', 'secrets': {...}} handshake from stdin",
    )
    args = parser.parse_args(argv)

    if args.host not in LOOPBACK_HOSTS:
        raise PolicyViolationError(f"Desktop API host must be loopback, got {args.host!r}")

    cfg = BridgeConfig.from_env()
    audit_raw = os.environ.get("BRIDGE_AUDIT_LOG")
    if audit_raw:
        get_audit_logger().set_log_path(Path(audit_raw).expanduser())
    else:
        get_audit_logger().set_log_path(cfg.audit_log_path)

    if args.token_stdin:
        token, secrets_map = _read_handshake_from_stdin()
        for sec_name, sec_val in secrets_map.items():
            if is_allowed_secret_name(sec_name):
                set_runtime_secret(sec_name, sec_val)
    else:
        token = os.environ.get("BRIDGE_DESKTOP_TOKEN", "").strip()

    store = SettingsStore(default_settings_path())
    ctx = DesktopBridgeContext(base_config=cfg, bearer_token=token, settings_store=store)
    app = create_desktop_app(ctx)

    get_audit_logger().record(
        "desktop_api.start",
        outcome="listening",
        details={"host": args.host, "port": args.port, "version": get_version()},
    )
    server = uvicorn.Server(
        uvicorn.Config(
            app,
            host=args.host,
            port=args.port,
            access_log=False,
            log_level="warning",
        )
    )
    server.run()
    return 0
