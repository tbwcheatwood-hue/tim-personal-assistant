"""Settings, runtime secrets, Gemini connection test, and homelab allowlist routes."""

from __future__ import annotations

import asyncio
import time
from dataclasses import replace
from typing import Any

from starlette.requests import Request
from starlette.responses import Response
from starlette.routing import Route

from bridge.adapters.homelab import load_homelab_allowlist
from bridge.audit import redact_text
from bridge.desktop_api.common import (
    DesktopBridgeContext,
    _json_response,
    _read_bounded_json,
)
from bridge.orchestrator.secrets import (
    gemini_key_status,
    get_gemini_api_key,
    secret_status,
    set_runtime_secret,
    temu_borg_key_status,
)
from bridge.policy import PolicyViolationError
from bridge.settings_store import AVAILABLE_ADAPTERS, save_allowlist_services_and_nodes


def build_settings_routes(ctx: DesktopBridgeContext, audit: Any) -> list[Route]:
    """Build Starlette routes for user settings, secret sync, and allowlist management."""

    async def get_settings(_request: Request) -> Response:
        return _json_response(
            {
                "settings": ctx.settings.model_dump(),
                "safety": ctx.safety_state.snapshot(),
                "secrets": {
                    "gemini": gemini_key_status(),
                    "temu_borg": temu_borg_key_status(),
                },
                "available_adapters": list(AVAILABLE_ADAPTERS),
            }
        )

    async def update_settings_route(request: Request) -> Response:
        try:
            body = await _read_bounded_json(request)
            actor = str(body.pop("actor", "operator"))
            prev = ctx.settings
            updated = ctx.apply_settings(body, actor=actor)
            if not updated.peer_sync_enabled:
                await ctx.peer_sync.stop_listener()
            elif (
                (not prev.peer_sync_enabled)
                or (prev.peer_sync_bind_host != updated.peer_sync_bind_host)
                or (prev.peer_sync_port != updated.peer_sync_port)
            ):
                await ctx.peer_sync.stop_listener()
                try:
                    await ctx.peer_sync.start_listener()
                except (PolicyViolationError, OSError) as exc:
                    ctx.peer_sync._last_error = redact_text(str(exc))
            return _json_response(
                {
                    "settings": updated.model_dump(),
                    "safety": ctx.safety_state.snapshot(),
                    "secrets": {
                        "gemini": gemini_key_status(),
                        "temu_borg": temu_borg_key_status(),
                    },
                    "available_adapters": list(AVAILABLE_ADAPTERS),
                }
            )
        except PolicyViolationError as exc:
            return _json_response({"error": redact_text(str(exc))}, status_code=400)

    async def update_runtime_secret_route(request: Request) -> Response:
        try:
            body = await _read_bounded_json(request)
            name = str(body.get("name", "")).strip()
            raw_val = body.get("value")
            if raw_val is not None and not isinstance(raw_val, str):
                raise PolicyViolationError("Secret value must be a string or null")
            set_runtime_secret(name, raw_val)
            status_payload = secret_status(name)
            audit.record(
                "settings.secret.update",
                outcome="updated",
                actor="operator",
                details={"name": name, "configured": status_payload["configured"]},
            )
            return _json_response({"name": name, **status_payload})
        except (PolicyViolationError, ValueError) as exc:
            return _json_response({"error": redact_text(str(exc))}, status_code=400)

    async def test_gemini_route(request: Request) -> Response:
        try:
            body = await _read_bounded_json(request)
        except PolicyViolationError as exc:
            return _json_response({"error": redact_text(str(exc))}, status_code=400)

        candidate = body.get("api_key")
        if isinstance(candidate, str) and candidate.strip():
            api_key = candidate.strip()
            source = "transient_input"
        else:
            maybe_key, source = get_gemini_api_key()
            api_key = maybe_key or ""

        if not api_key:
            return _json_response(
                {
                    "ok": False,
                    "status": "unconfigured",
                    "source": source,
                    "latency_ms": 0.0,
                    "error": "No Gemini API key is configured",
                },
                status_code=400,
            )

        if ctx.effective_config().mode == "simulated":
            audit.record("settings.gemini.test", outcome="simulated", details={"source": source})
            return _json_response(
                {
                    "ok": True,
                    "status": "simulated",
                    "source": source,
                    "latency_ms": 0.0,
                    "model_count": 1,
                    "error": None,
                }
            )

        started = time.monotonic()

        def _ping_gemini() -> int:
            from google import genai

            client = genai.Client(api_key=api_key)
            try:
                pager = client.models.list(config={"page_size": 1})
                items = list(pager)
                return len(items)
            finally:
                close_fn = getattr(client, "close", None)
                if callable(close_fn):
                    close_fn()

        try:
            count = await asyncio.wait_for(asyncio.to_thread(_ping_gemini), timeout=5.0)
            latency_ms = round((time.monotonic() - started) * 1000.0, 2)
            audit.record("settings.gemini.test", outcome="ok", details={"source": source})
            return _json_response(
                {
                    "ok": True,
                    "status": "connected",
                    "source": source,
                    "latency_ms": latency_ms,
                    "model_count": count,
                    "error": None,
                }
            )
        except TimeoutError:
            latency_ms = round((time.monotonic() - started) * 1000.0, 2)
            audit.record("settings.gemini.test", outcome="timeout", details={"source": source})
            return _json_response(
                {
                    "ok": False,
                    "status": "timeout",
                    "source": source,
                    "latency_ms": latency_ms,
                    "error": "Gemini connection test timed out after 5s",
                }
            )
        except Exception as exc:
            latency_ms = round((time.monotonic() - started) * 1000.0, 2)
            err = redact_text(f"{type(exc).__name__}: {exc}")
            audit.record("settings.gemini.test", outcome="error", details={"error": err})
            return _json_response(
                {
                    "ok": False,
                    "status": "error",
                    "source": source,
                    "latency_ms": latency_ms,
                    "error": err,
                }
            )

    async def get_allowlist_route(_request: Request) -> Response:
        allow_path = ctx.resolved_allowlist_path()
        if not allow_path.is_file():
            return _json_response(
                {
                    "path": str(allow_path),
                    "services": {},
                    "nodes": {},
                    "maintenance_scripts_count": 0,
                }
            )
        try:
            allow = load_homelab_allowlist(allow_path)
            data = allow.model_dump(mode="json")
            return _json_response(
                {
                    "path": str(allow_path),
                    "services": data.get("services", {}),
                    "nodes": data.get("nodes", {}),
                    "maintenance_scripts_count": len(data.get("maintenance_scripts", {})),
                }
            )
        except PolicyViolationError as exc:
            return _json_response({"error": redact_text(str(exc))}, status_code=400)

    async def save_allowlist_route(request: Request) -> Response:
        try:
            body = await _read_bounded_json(request)
            allow_path = ctx.resolved_allowlist_path()
            validated = save_allowlist_services_and_nodes(allow_path, body)
            ctx.base_config = replace(ctx.base_config, homelab_config_path=allow_path)
            ctx.actions.update_config(ctx.effective_config())
            ctx.router.update_runtime(base_config=ctx.base_config)
            audit.record(
                "settings.allowlist.update",
                outcome="updated",
                actor="operator",
                details={
                    "services": len(validated.services),
                    "nodes": len(validated.nodes),
                },
            )
            data = validated.model_dump(mode="json")
            return _json_response(
                {
                    "path": str(allow_path),
                    "services": data.get("services", {}),
                    "nodes": data.get("nodes", {}),
                    "maintenance_scripts_count": len(data.get("maintenance_scripts", {})),
                }
            )
        except PolicyViolationError as exc:
            return _json_response({"error": redact_text(str(exc))}, status_code=400)

    return [
        Route("/api/settings", get_settings, methods=["GET"]),
        Route("/api/settings", update_settings_route, methods=["POST"]),
        Route("/api/settings/runtime-secret", update_runtime_secret_route, methods=["POST"]),
        Route("/api/settings/test-gemini", test_gemini_route, methods=["POST"]),
        Route("/api/settings/allowlist", get_allowlist_route, methods=["GET"]),
        Route("/api/settings/allowlist", save_allowlist_route, methods=["POST"]),
    ]
