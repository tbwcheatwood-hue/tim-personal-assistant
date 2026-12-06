"""Starlette routes for Encrypted Snapshots and opt-in Tailscale Peer Sync."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from starlette.requests import Request
from starlette.responses import Response
from starlette.routing import Route

from bridge.audit import redact_text
from bridge.desktop_api.common import DesktopBridgeContext, _json_response, _read_bounded_json
from bridge.policy import PolicyViolationError
from bridge.sync.snapshot import (
    MAX_SNAPSHOT_ARCHIVE_BYTES,
    export_encrypted_snapshot,
    restore_encrypted_snapshot,
)


def build_sync_routes(ctx: DesktopBridgeContext, _audit: Any) -> list[Route]:
    """Build Starlette routes for encrypted snapshots and optional Tailscale peer sync."""

    async def snapshot_export(request: Request) -> Response:
        try:
            body = await _read_bounded_json(request)
            output_path = str(body.get("output_path", "")).strip()
            passphrase = str(body.get("passphrase", ""))
            if not output_path:
                raise PolicyViolationError("output_path is required")
            res = export_encrypted_snapshot(
                data_dir=ctx.base_config.memory_db_path.parent,
                settings_dir=ctx.settings_store.path.parent,
                output_path=Path(output_path),
                passphrase=passphrase,
            )
            return _json_response(res)
        except PolicyViolationError as exc:
            return _json_response({"error": redact_text(str(exc))}, status_code=400)

    async def snapshot_restore(request: Request) -> Response:
        try:
            body = await _read_bounded_json(request)
            archive_path = str(body.get("archive_path", "")).strip()
            passphrase = str(body.get("passphrase", ""))
            if not archive_path:
                raise PolicyViolationError("archive_path is required")
            res = restore_encrypted_snapshot(
                archive_path=Path(archive_path),
                passphrase=passphrase,
                data_dir=ctx.base_config.memory_db_path.parent,
                settings_dir=ctx.settings_store.path.parent,
            )
            ctx.reload_after_restore()
            return _json_response(res)
        except PolicyViolationError as exc:
            return _json_response({"error": redact_text(str(exc))}, status_code=400)

    async def peer_status(_request: Request) -> Response:
        return _json_response(ctx.peer_sync.status())

    async def peer_push(request: Request) -> Response:
        try:
            body = await _read_bounded_json(request)
            passphrase = str(body.get("passphrase", ""))
            raw_url = body.get("target_url")
            target_url = str(raw_url).strip() if isinstance(raw_url, str) and raw_url.strip() else None
            res = await ctx.peer_sync.push_to_peer(passphrase=passphrase, target_url=target_url)
            return _json_response(res)
        except PolicyViolationError as exc:
            return _json_response({"error": redact_text(str(exc))}, status_code=400)

    async def peer_pull(request: Request) -> Response:
        try:
            body = await _read_bounded_json(request)
            passphrase = str(body.get("passphrase", ""))
            raw_url = body.get("target_url")
            target_url = str(raw_url).strip() if isinstance(raw_url, str) and raw_url.strip() else None
            res = await ctx.peer_sync.pull_from_peer(passphrase=passphrase, target_url=target_url)
            return _json_response(res)
        except PolicyViolationError as exc:
            return _json_response({"error": redact_text(str(exc))}, status_code=400)

    async def peer_receive(request: Request) -> Response:
        try:
            raw = await request.body()
            if len(raw) > MAX_SNAPSHOT_ARCHIVE_BYTES:
                raise PolicyViolationError("Incoming peer snapshot exceeds max size")
            client_host = request.client.host if request.client is not None else None
            ctx.peer_sync.authorize_request(
                method="POST",
                path="/api/sync/peer/receive",
                body=raw,
                headers=request.headers,
                client_host=client_host,
            )
            res = ctx.peer_sync.receive_from_peer(
                archive_bytes=raw,
                passphrase=ctx.peer_sync.keyring_passphrase(),
            )
            return _json_response(res)
        except PolicyViolationError as exc:
            msg = redact_text(str(exc))
            code = 403 if "unauthorized" in msg.lower() else 400
            return _json_response({"error": msg}, status_code=code)

    async def peer_export_stream(request: Request) -> Response:
        try:
            raw_body = await request.body()
            if len(raw_body) > 4096:
                return _json_response(
                    {"error": "Export request body exceeds maximum allowed size"},
                    status_code=413,
                )
            try:
                parsed = json.loads(raw_body.decode("utf-8")) if raw_body else {}
            except json.JSONDecodeError as exc:
                raise PolicyViolationError("Peer export body must be JSON") from exc
            if isinstance(parsed, dict) and "passphrase" in parsed:
                raise PolicyViolationError("Peer export must not include a passphrase")
            client_host = request.client.host if request.client is not None else None
            ctx.peer_sync.authorize_request(
                method="POST",
                path="/api/sync/peer/export-stream",
                body=raw_body,
                headers=request.headers,
                client_host=client_host,
            )
            payload = ctx.peer_sync.export_latest_for_peer(
                passphrase=ctx.peer_sync.keyring_passphrase()
            )
            return Response(payload, media_type="application/octet-stream")
        except PolicyViolationError as exc:
            msg = redact_text(str(exc))
            code = 403 if "unauthorized" in msg.lower() else 400
            return _json_response({"error": msg}, status_code=code)

    return [
        Route("/api/sync/snapshot/export", snapshot_export, methods=["POST"]),
        Route("/api/sync/snapshot/restore", snapshot_restore, methods=["POST"]),
        Route("/api/sync/peer/status", peer_status, methods=["GET"]),
        Route("/api/sync/peer/push", peer_push, methods=["POST"]),
        Route("/api/sync/peer/pull", peer_pull, methods=["POST"]),
        Route("/api/sync/peer/receive", peer_receive, methods=["POST"]),
        Route("/api/sync/peer/export-stream", peer_export_stream, methods=["POST"]),
    ]
