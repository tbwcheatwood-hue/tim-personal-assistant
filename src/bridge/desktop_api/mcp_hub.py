"""Starlette routes for External MCP Client Hub (servers, tools, 2026-07-28 Tasks & Elicitation)."""

from __future__ import annotations

from typing import Any

from starlette.requests import Request
from starlette.responses import Response
from starlette.routing import Route

from bridge.audit import redact_text
from bridge.desktop_api.common import DesktopBridgeContext, _json_response, _read_bounded_json
from bridge.policy import PolicyViolationError


def build_mcp_hub_routes(ctx: DesktopBridgeContext, _audit: Any) -> list[Route]:
    """Build Starlette routes for External MCP Hub configuration and 2026-07-28 workflows."""

    async def list_servers(_request: Request) -> Response:
        return _json_response({"servers": ctx.mcp_hub.list_servers()})

    async def upsert_server(request: Request) -> Response:
        try:
            body = await _read_bounded_json(request)
            status = await ctx.mcp_hub.upsert_server(body)
            return _json_response({"server": status})
        except (PolicyViolationError, ValueError) as exc:
            return _json_response({"error": redact_text(str(exc))}, status_code=400)

    async def delete_server(request: Request) -> Response:
        server_id = str(request.path_params.get("server_id", ""))
        try:
            removed = await ctx.mcp_hub.remove_server(server_id)
            if not removed:
                return _json_response({"error": "MCP server not found"}, status_code=404)
            return _json_response({"removed": True, "server_id": server_id})
        except PolicyViolationError as exc:
            return _json_response({"error": redact_text(str(exc))}, status_code=400)

    async def refresh_server(request: Request) -> Response:
        server_id = str(request.path_params.get("server_id", ""))
        try:
            status = await ctx.mcp_hub.refresh_server(server_id)
            return _json_response({"server": status})
        except PolicyViolationError as exc:
            return _json_response({"error": redact_text(str(exc))}, status_code=400)

    async def update_tool_policy(request: Request) -> Response:
        server_id = str(request.path_params.get("server_id", ""))
        tool_name = str(request.path_params.get("tool_name", ""))
        try:
            body = await _read_bounded_json(request)
            enabled = body.get("enabled", True)
            mode = str(body.get("mode", "approval_gated"))
            if not isinstance(enabled, bool):
                raise PolicyViolationError("enabled must be a boolean")
            if mode not in {"read_only", "approval_gated"}:
                raise PolicyViolationError("mode must be 'read_only' or 'approval_gated'")
            status = ctx.mcp_hub.set_tool_policy(
                server_id,
                tool_name,
                enabled=enabled,
                mode=mode,  # type: ignore[arg-type]
            )
            return _json_response({"server": status})
        except PolicyViolationError as exc:
            return _json_response({"error": redact_text(str(exc))}, status_code=400)

    async def list_tasks(_request: Request) -> Response:
        return _json_response({"tasks": ctx.mcp_hub.list_tasks()})

    async def get_task(request: Request) -> Response:
        server_id = str(request.path_params.get("server_id", ""))
        task_id = str(request.path_params.get("task_id", ""))
        try:
            task = await ctx.mcp_hub.get_task(server_id, task_id)
            return _json_response({"task": task})
        except PolicyViolationError as exc:
            return _json_response({"error": redact_text(str(exc))}, status_code=400)

    async def update_task(request: Request) -> Response:
        server_id = str(request.path_params.get("server_id", ""))
        task_id = str(request.path_params.get("task_id", ""))
        try:
            body = await _read_bounded_json(request)
            task = await ctx.mcp_hub.update_task(server_id, task_id, body)
            return _json_response({"task": task})
        except PolicyViolationError as exc:
            return _json_response({"error": redact_text(str(exc))}, status_code=400)

    async def cancel_task(request: Request) -> Response:
        server_id = str(request.path_params.get("server_id", ""))
        task_id = str(request.path_params.get("task_id", ""))
        try:
            task = await ctx.mcp_hub.cancel_task(server_id, task_id)
            return _json_response({"task": task})
        except PolicyViolationError as exc:
            return _json_response({"error": redact_text(str(exc))}, status_code=400)

    async def list_elicitations(_request: Request) -> Response:
        return _json_response({"elicitations": ctx.mcp_hub.list_elicitations()})

    async def respond_elicitation(request: Request) -> Response:
        elicitation_id = str(request.path_params.get("elicitation_id", ""))
        try:
            body = await _read_bounded_json(request)
            action = str(body.get("action", "cancel"))
            if action not in {"accept", "decline", "cancel"}:
                raise PolicyViolationError("action must be accept, decline, or cancel")
            content = body.get("content")
            if content is not None and not isinstance(content, dict):
                raise PolicyViolationError("content must be a JSON object")
            consent = bool(body.get("url_consent_granted", False))
            record = ctx.mcp_hub.respond_elicitation(
                elicitation_id,
                action=action,  # type: ignore[arg-type]
                content=content,
                url_consent_granted=consent,
            )
            return _json_response({"elicitation": record})
        except PolicyViolationError as exc:
            return _json_response({"error": redact_text(str(exc))}, status_code=400)

    return [
        Route("/api/mcp-hub/servers", list_servers, methods=["GET"]),
        Route("/api/mcp-hub/servers", upsert_server, methods=["POST"]),
        Route("/api/mcp-hub/servers/{server_id:str}", delete_server, methods=["DELETE"]),
        Route("/api/mcp-hub/servers/{server_id:str}/refresh", refresh_server, methods=["POST"]),
        Route(
            "/api/mcp-hub/servers/{server_id:str}/tools/{tool_name:str}",
            update_tool_policy,
            methods=["POST"],
        ),
        Route("/api/mcp-hub/tasks", list_tasks, methods=["GET"]),
        Route(
            "/api/mcp-hub/tasks/{server_id:str}/{task_id:str}",
            get_task,
            methods=["GET"],
        ),
        Route(
            "/api/mcp-hub/tasks/{server_id:str}/{task_id:str}/update",
            update_task,
            methods=["POST"],
        ),
        Route(
            "/api/mcp-hub/tasks/{server_id:str}/{task_id:str}/cancel",
            cancel_task,
            methods=["POST"],
        ),
        Route("/api/mcp-hub/elicitations", list_elicitations, methods=["GET"]),
        Route(
            "/api/mcp-hub/elicitations/{elicitation_id:str}/respond",
            respond_elicitation,
            methods=["POST"],
        ),
    ]
