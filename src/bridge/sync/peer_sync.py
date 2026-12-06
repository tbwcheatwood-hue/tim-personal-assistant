"""Opt-in Tailscale/private-network encrypted peer snapshot sync (disabled by default)."""

from __future__ import annotations

import asyncio
import hmac
import json
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx
import uvicorn
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from bridge.audit import get_audit_logger, redact_text
from bridge.orchestrator.secrets import PEER_SYNC_TOKEN_USERNAME, get_secret
from bridge.policy import (
    PolicyViolationError,
    utc_now_iso,
    validate_tailscale_bind_host,
    validate_tailscale_peer_url,
)
from bridge.settings_store import UserSettings
from bridge.sync.snapshot import (
    MAX_SNAPSHOT_ARCHIVE_BYTES,
    SNAPSHOT_MAGIC,
    build_encrypted_snapshot_bytes,
    restore_encrypted_snapshot_bytes,
)

HEADER_PEER_TOKEN = "X-Tim-Peer-Token"


class PeerSyncManager:
    """Strictly loopback/RFC1918/Tailscale CGNAT (100.64.0.0/10) snapshot sync manager."""

    def __init__(
        self,
        *,
        data_dir: Path,
        settings_dir: Path,
        settings_getter: Callable[[], UserSettings],
        http_client_factory: Callable[[], httpx.AsyncClient] | None = None,
        on_restored: Callable[[], None] | None = None,
    ) -> None:
        self.data_dir = Path(data_dir)
        self.settings_dir = Path(settings_dir)
        self._settings_getter = settings_getter
        self._http_client_factory = http_client_factory
        self._on_restored = on_restored
        self._audit = get_audit_logger()
        self._last_sync_at: str | None = None
        self._last_sync_direction: str | None = None
        self._last_error: str | None = None
        self._server: uvicorn.Server | None = None
        self._server_task: asyncio.Task[Any] | None = None
        self._sync_lock = threading.Lock()

    def _build_client(self) -> httpx.AsyncClient:
        if self._http_client_factory is not None:
            return self._http_client_factory()
        return httpx.AsyncClient(
            follow_redirects=False,
            verify=True,
            timeout=httpx.Timeout(30.0),
        )

    def _require_token(self) -> str:
        token, _ = get_secret(PEER_SYNC_TOKEN_USERNAME)
        if not token or len(token) < 16:
            raise PolicyViolationError(
                "Peer sync pre-shared token (peer_sync_token, >=16 chars) must be configured in OS keyring"
            )
        return token

    def verify_incoming_token(self, provided: str | None) -> None:
        """Verify incoming peer sync token using constant-time comparison."""
        settings = self._settings_getter()
        if not settings.peer_sync_enabled:
            raise PolicyViolationError("Peer sync is disabled")
        expected = self._require_token()
        candidate = (provided or "").strip()
        if not candidate or not hmac.compare_digest(candidate, expected):
            raise PolicyViolationError("Unauthorized peer sync token")

    def status(self) -> dict[str, Any]:
        """Return redacted peer sync status (zero secret leakage)."""
        settings = self._settings_getter()
        tok, src = get_secret(PEER_SYNC_TOKEN_USERNAME)
        bind_valid = True
        try:
            validate_tailscale_bind_host(settings.peer_sync_bind_host)
        except PolicyViolationError:
            bind_valid = False
        return {
            "enabled": bool(settings.peer_sync_enabled),
            "node_name": settings.peer_sync_node_name or "local-node",
            "bind_host": settings.peer_sync_bind_host,
            "bind_port": settings.peer_sync_port,
            "bind_host_valid": bind_valid,
            "target_url": settings.peer_sync_target_url,
            "token_configured": bool(tok),
            "token_source": src,
            "last_sync_at": self._last_sync_at,
            "last_sync_direction": self._last_sync_direction,
            "last_error": self._last_error,
        }

    def export_latest_for_peer(self, *, passphrase: str) -> bytes:
        """Build an encrypted snapshot stream for authorized peer pull."""
        with self._sync_lock:
            settings = self._settings_getter()
            if not settings.peer_sync_enabled:
                raise PolicyViolationError("Peer sync is disabled")
            validate_tailscale_bind_host(settings.peer_sync_bind_host)
            archive_bytes, _summary = build_encrypted_snapshot_bytes(
                data_dir=self.data_dir,
                settings_dir=self.settings_dir,
                passphrase=passphrase,
            )
            return archive_bytes

    def receive_from_peer(self, *, archive_bytes: bytes, passphrase: str) -> dict[str, Any]:
        """Verify and atomically restore an encrypted snapshot pushed by an authorized peer."""
        with self._sync_lock:
            settings = self._settings_getter()
            if not settings.peer_sync_enabled:
                raise PolicyViolationError("Peer sync is disabled")
            if not archive_bytes.startswith(SNAPSHOT_MAGIC):
                raise PolicyViolationError("Peer payload is not a valid TIMSNAP1 archive")
            res = restore_encrypted_snapshot_bytes(
                archive_bytes=archive_bytes,
                passphrase=passphrase,
                data_dir=self.data_dir,
                settings_dir=self.settings_dir,
            )
            self._last_sync_at = utc_now_iso()
            self._last_sync_direction = "receive"
            self._last_error = None
            if self._on_restored is not None:
                self._on_restored()
            return res

    async def push_to_peer(self, *, passphrase: str, target_url: str | None = None) -> dict[str, Any]:
        """Encrypt snapshot locally (excluding secrets) and push to configured Tailscale peer."""
        settings = self._settings_getter()
        if not settings.peer_sync_enabled:
            raise PolicyViolationError("Peer sync is disabled")
        raw_url = (target_url or settings.peer_sync_target_url).strip()
        validated_url = validate_tailscale_peer_url(raw_url).rstrip("/")
        token = self._require_token()
        archive_bytes, summary = build_encrypted_snapshot_bytes(
            data_dir=self.data_dir,
            settings_dir=self.settings_dir,
            passphrase=passphrase,
        )
        try:
            async with self._build_client() as client:
                resp = await client.post(
                    f"{validated_url}/api/sync/peer/receive",
                    content=archive_bytes,
                    headers={
                        HEADER_PEER_TOKEN: token,
                        "X-Tim-Passphrase": passphrase,
                        "Content-Type": "application/octet-stream",
                    },
                )
            if resp.status_code != 200:
                raise PolicyViolationError(f"Peer rejected snapshot push: HTTP {resp.status_code}")
            self._last_sync_at = utc_now_iso()
            self._last_sync_direction = "push"
            self._last_error = None
            self._audit.record(
                "sync.peer.push",
                outcome="ok",
                actor="operator",
                details={"target_url": validated_url, "file_count": summary["file_count"]},
            )
            return {
                "pushed": True,
                "target_url": validated_url,
                "synced_at": self._last_sync_at,
                **summary,
            }
        except Exception as exc:
            self._last_error = redact_text(str(exc))
            raise PolicyViolationError(self._last_error) from exc

    def create_asgi_app(self) -> Starlette:
        """Create dedicated minimal ASGI listener serving ONLY peer receive/export endpoints."""
        mgr = self

        def _check_client_ip(request: Request) -> None:
            if request.client is not None:
                host = str(request.client.host or "").strip()
                if host and host != "testclient":
                    try:
                        validate_tailscale_bind_host(host)
                    except PolicyViolationError as exc:
                        raise PolicyViolationError("Unauthorized peer client IP") from exc

        async def _receive(request: Request) -> Response:
            try:
                _check_client_ip(request)
                mgr.verify_incoming_token(request.headers.get(HEADER_PEER_TOKEN))
                raw_cl = request.headers.get("content-length")
                if raw_cl is not None:
                    try:
                        if int(raw_cl) > MAX_SNAPSHOT_ARCHIVE_BYTES:
                            return JSONResponse(
                                {"error": "Snapshot payload exceeds maximum allowed size"},
                                status_code=413,
                            )
                    except ValueError:
                        return JSONResponse({"error": "Invalid Content-Length"}, status_code=400)
                passphrase = str(request.headers.get("X-Tim-Passphrase", ""))
                raw = await request.body()
                if len(raw) > MAX_SNAPSHOT_ARCHIVE_BYTES:
                    return JSONResponse(
                        {"error": "Snapshot payload exceeds maximum allowed size"},
                        status_code=413,
                    )
                res = mgr.receive_from_peer(archive_bytes=raw, passphrase=passphrase)
                return JSONResponse(res)
            except PolicyViolationError as exc:
                msg = redact_text(str(exc))
                code = 403 if "unauthorized" in msg.lower() else 400
                return JSONResponse({"error": msg}, status_code=code)

        async def _export_stream(request: Request) -> Response:
            try:
                _check_client_ip(request)
                mgr.verify_incoming_token(request.headers.get(HEADER_PEER_TOKEN))
                raw_body = await request.body()
                if len(raw_body) > 4096:
                    return JSONResponse(
                        {"error": "Export request body exceeds maximum allowed size"},
                        status_code=413,
                    )
                body = json.loads(raw_body.decode("utf-8")) if raw_body else {}
                passphrase = str((body or {}).get("passphrase", ""))
                payload = mgr.export_latest_for_peer(passphrase=passphrase)
                return Response(payload, media_type="application/octet-stream")
            except Exception as exc:
                msg = redact_text(str(exc))
                code = 403 if "unauthorized" in msg.lower() else 400
                return JSONResponse({"error": msg}, status_code=code)

        return Starlette(
            routes=[
                Route("/api/sync/peer/receive", _receive, methods=["POST"]),
                Route("/api/sync/peer/export-stream", _export_stream, methods=["POST"]),
            ]
        )

    async def start_listener(self) -> None:
        """Start optional Tailscale/private peer listener strictly when enabled & configured."""
        settings = self._settings_getter()
        if not settings.peer_sync_enabled or self._server_task is not None:
            return
        bind_host = validate_tailscale_bind_host(settings.peer_sync_bind_host)
        config = uvicorn.Config(
            self.create_asgi_app(),
            host=bind_host,
            port=int(settings.peer_sync_port),
            log_level="warning",
        )
        server = uvicorn.Server(config)
        self._server = server
        self._server_task = asyncio.create_task(server.serve())

    async def stop_listener(self) -> None:
        """Cleanly shut down optional peer sync listener."""
        srv = self._server
        task = self._server_task
        self._server = None
        self._server_task = None
        if srv is not None:
            srv.should_exit = True
        if task is not None:
            try:
                await asyncio.wait_for(task, timeout=3.0)
            except Exception:
                task.cancel()

    async def pull_from_peer(
        self, *, passphrase: str, target_url: str | None = None
    ) -> dict[str, Any]:
        """Pull encrypted snapshot from configured Tailscale peer and restore atomically."""
        settings = self._settings_getter()
        if not settings.peer_sync_enabled:
            raise PolicyViolationError("Peer sync is disabled")
        raw_url = (target_url or settings.peer_sync_target_url).strip()
        validated_url = validate_tailscale_peer_url(raw_url).rstrip("/")
        token = self._require_token()
        try:
            async with self._build_client() as client:
                resp = await client.post(
                    f"{validated_url}/api/sync/peer/export-stream",
                    json={"passphrase": passphrase},
                    headers={HEADER_PEER_TOKEN: token},
                )
            if resp.status_code != 200:
                raise PolicyViolationError(f"Peer snapshot pull failed: HTTP {resp.status_code}")
            archive_bytes = resp.content
            res = restore_encrypted_snapshot_bytes(
                archive_bytes=archive_bytes,
                passphrase=passphrase,
                data_dir=self.data_dir,
                settings_dir=self.settings_dir,
            )
            self._last_sync_at = utc_now_iso()
            self._last_sync_direction = "pull"
            self._last_error = None
            if self._on_restored is not None:
                self._on_restored()
            self._audit.record(
                "sync.peer.pull",
                outcome="ok",
                actor="operator",
                details={"target_url": validated_url, "file_count": res["file_count"]},
            )
            return {
                "pulled": True,
                "target_url": validated_url,
                "synced_at": self._last_sync_at,
                **res,
            }
        except Exception as exc:
            self._last_error = redact_text(str(exc))
            raise PolicyViolationError(self._last_error) from exc
