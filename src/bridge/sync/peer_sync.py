"""Opt-in Tailscale/private-network encrypted peer snapshot sync (disabled by default)."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import secrets
import threading
import time
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx
import uvicorn
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from bridge.audit import get_audit_logger, redact_text
from bridge.orchestrator.secrets import (
    PEER_SYNC_PASSPHRASE_USERNAME,
    PEER_SYNC_TOKEN_USERNAME,
    get_secret,
)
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
HEADER_PEER_TS = "X-Tim-Peer-Ts"
HEADER_PEER_NONCE = "X-Tim-Peer-Nonce"
HEADER_PEER_MAC = "X-Tim-Peer-Mac"
REPLAY_WINDOW_SECONDS = 120
_LOOPBACK_CLIENTS = frozenset({"127.0.0.1", "::1", "testclient"})


def _header_value(headers: Mapping[str, str], name: str) -> str:
    direct = headers.get(name)
    if direct:
        return str(direct).strip()
    return str(headers.get(name.lower(), "")).strip()


def peer_request_mac(token: str, method: str, path: str, body: bytes, ts: str, nonce: str) -> str:
    """HMAC-SHA256 over method, path, timestamp, nonce, and body digest."""
    digest = hashlib.sha256(body).hexdigest()
    message = f"{method.upper()}\n{path}\n{ts}\n{nonce}\n{digest}".encode()
    return hmac.new(token.encode("utf-8"), message, hashlib.sha256).hexdigest()


def build_peer_auth_headers(token: str, method: str, path: str, body: bytes) -> dict[str, str]:
    """Build one-time peer authentication headers. Never includes a passphrase."""
    ts = str(int(time.time()))
    nonce = secrets.token_hex(16)
    return {
        HEADER_PEER_TOKEN: token,
        HEADER_PEER_TS: ts,
        HEADER_PEER_NONCE: nonce,
        HEADER_PEER_MAC: peer_request_mac(token, method, path, body, ts, nonce),
    }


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
        self._nonce_lock = threading.Lock()
        self._seen_nonces: dict[str, float] = {}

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
                "Peer sync pre-shared token (peer_sync_token, >=16 chars) "
                "must be configured in OS keyring"
            )
        return token

    def keyring_passphrase(self) -> str:
        """Read the snapshot passphrase from the OS keyring. It is never sent to a peer."""
        stored, _source = get_secret(PEER_SYNC_PASSPHRASE_USERNAME)
        if not stored or len(stored) < 8:
            raise PolicyViolationError(
                "Peer sync passphrase (peer_sync_passphrase, >=8 chars) "
                "must be configured in OS keyring"
            )
        return stored

    def _remember_nonce(self, nonce: str, now: float) -> None:
        with self._nonce_lock:
            expired = [
                key
                for key, seen_at in self._seen_nonces.items()
                if now - seen_at > REPLAY_WINDOW_SECONDS
            ]
            for key in expired:
                self._seen_nonces.pop(key, None)
            if nonce in self._seen_nonces:
                raise PolicyViolationError("Peer request nonce was already used")
            self._seen_nonces[nonce] = now

    def authorize_request(
        self,
        *,
        method: str,
        path: str,
        body: bytes,
        headers: Mapping[str, str],
        client_host: str | None,
    ) -> None:
        """Verify peer identity, replay window, and that no passphrase traveled on the wire."""
        self._check_client_host(client_host)
        if _header_value(headers, "X-Tim-Passphrase"):
            raise PolicyViolationError("Peer transport must not carry a passphrase")
        self.verify_incoming_token(_header_value(headers, HEADER_PEER_TOKEN) or None)
        token = self._require_token()
        ts_raw = _header_value(headers, HEADER_PEER_TS)
        nonce = _header_value(headers, HEADER_PEER_NONCE)
        provided_mac = _header_value(headers, HEADER_PEER_MAC)
        if not ts_raw.isdigit() or len(nonce) < 16 or len(nonce) > 64 or not provided_mac:
            raise PolicyViolationError("Peer request is missing replay-protection headers")
        now = time.time()
        ts = int(ts_raw)
        if abs(now - ts) > REPLAY_WINDOW_SECONDS:
            raise PolicyViolationError("Peer request is outside the replay window")
        expected = peer_request_mac(token, method, path, body, ts_raw, nonce)
        if not hmac.compare_digest(expected, provided_mac):
            raise PolicyViolationError("Peer request authentication failed")
        self._remember_nonce(nonce, now)

    def _check_client_host(self, host: str | None) -> None:
        if not host or host in _LOOPBACK_CLIENTS:
            return
        try:
            normalized = validate_tailscale_bind_host(host)
        except PolicyViolationError as exc:
            raise PolicyViolationError("Unauthorized peer client IP") from exc
        allowed = list(self._settings_getter().peer_sync_allowed_peers)
        if allowed and normalized not in allowed:
            raise PolicyViolationError("Peer client is not on the explicit allowlist")

    def _require_allowed_target(self, validated_url: str) -> None:
        allowed = list(self._settings_getter().peer_sync_allowed_peers)
        if not allowed:
            return
        host = validate_tailscale_bind_host(urlsplit(validated_url).hostname or "")
        if host not in allowed:
            raise PolicyViolationError("Peer target is not on the explicit allowlist")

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
            "allowed_peers": list(settings.peer_sync_allowed_peers),
            "token_configured": bool(tok),
            "passphrase_configured": bool(get_secret(PEER_SYNC_PASSPHRASE_USERNAME)[0]),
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
                reject_if_local_newer=True,
            )
            self._last_sync_at = utc_now_iso()
            self._last_sync_direction = "receive"
            self._last_error = None
            if self._on_restored is not None:
                self._on_restored()
            return res

    async def push_to_peer(
        self, *, passphrase: str, target_url: str | None = None
    ) -> dict[str, Any]:
        """Encrypt snapshot locally (excluding secrets) and push to configured Tailscale peer."""
        settings = self._settings_getter()
        if not settings.peer_sync_enabled:
            raise PolicyViolationError("Peer sync is disabled")
        raw_url = (target_url or settings.peer_sync_target_url).strip()
        validated_url = validate_tailscale_peer_url(raw_url).rstrip("/")
        self._require_allowed_target(validated_url)
        token = self._require_token()
        archive_bytes, summary = build_encrypted_snapshot_bytes(
            data_dir=self.data_dir,
            settings_dir=self.settings_dir,
            passphrase=passphrase,
        )
        receive_path = "/api/sync/peer/receive"
        try:
            async with self._build_client() as client:
                resp = await client.post(
                    f"{validated_url}{receive_path}",
                    content=archive_bytes,
                    headers={
                        **build_peer_auth_headers(token, "POST", receive_path, archive_bytes),
                        "Content-Type": "application/octet-stream",
                    },
                )
            if resp.status_code != 200:
                detail = ""
                try:
                    payload = resp.json()
                    if isinstance(payload, dict):
                        detail = str(payload.get("error") or "")
                except Exception:
                    detail = ""
                raise PolicyViolationError(
                    f"Peer rejected snapshot push: HTTP {resp.status_code} {detail}".strip()
                )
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

        async def _receive(request: Request) -> Response:
            try:
                client_host = request.client.host if request.client is not None else None
                mgr._check_client_host(client_host)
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
                raw = await request.body()
                if len(raw) > MAX_SNAPSHOT_ARCHIVE_BYTES:
                    return JSONResponse(
                        {"error": "Snapshot payload exceeds maximum allowed size"},
                        status_code=413,
                    )
                mgr.authorize_request(
                    method="POST",
                    path="/api/sync/peer/receive",
                    body=raw,
                    headers=request.headers,
                    client_host=client_host,
                )
                res = mgr.receive_from_peer(
                    archive_bytes=raw, passphrase=mgr.keyring_passphrase()
                )
                return JSONResponse(res)
            except PolicyViolationError as exc:
                msg = redact_text(str(exc))
                code = 403 if "unauthorized" in msg.lower() else 400
                return JSONResponse({"error": msg}, status_code=code)

        async def _export_stream(request: Request) -> Response:
            try:
                client_host = request.client.host if request.client is not None else None
                mgr._check_client_host(client_host)
                raw_body = await request.body()
                if len(raw_body) > 4096:
                    return JSONResponse(
                        {"error": "Export request body exceeds maximum allowed size"},
                        status_code=413,
                    )
                parsed = json.loads(raw_body.decode("utf-8")) if raw_body else {}
                if isinstance(parsed, dict) and "passphrase" in parsed:
                    raise PolicyViolationError("Peer export must not include a passphrase")
                mgr.authorize_request(
                    method="POST",
                    path="/api/sync/peer/export-stream",
                    body=raw_body,
                    headers=request.headers,
                    client_host=client_host,
                )
                payload = mgr.export_latest_for_peer(passphrase=mgr.keyring_passphrase())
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
        self._require_allowed_target(validated_url)
        token = self._require_token()
        export_path = "/api/sync/peer/export-stream"
        export_body = b"{}"
        try:
            async with self._build_client() as client:
                resp = await client.post(
                    f"{validated_url}{export_path}",
                    content=export_body,
                    headers={
                        **build_peer_auth_headers(token, "POST", export_path, export_body),
                        "Content-Type": "application/json",
                    },
                )
            if resp.status_code != 200:
                detail = ""
                try:
                    payload = resp.json()
                    if isinstance(payload, dict):
                        detail = str(payload.get("error") or "")
                except Exception:
                    detail = ""
                raise PolicyViolationError(
                    f"Peer snapshot pull failed: HTTP {resp.status_code} {detail}".strip()
                )
            archive_bytes = resp.content
            res = restore_encrypted_snapshot_bytes(
                archive_bytes=archive_bytes,
                passphrase=passphrase,
                data_dir=self.data_dir,
                settings_dir=self.settings_dir,
                reject_if_local_newer=True,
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
