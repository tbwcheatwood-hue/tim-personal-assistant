"""Memory proposals, action approvals, and safety state routes."""

from __future__ import annotations

import asyncio
from typing import Any

from starlette.requests import Request
from starlette.responses import Response
from starlette.routing import Route

from bridge.actions import ActionDeniedError
from bridge.audit import redact_text
from bridge.desktop_api.common import (
    DesktopBridgeContext,
    _json_response,
    _read_bounded_json,
)
from bridge.policy import PolicyViolationError


def build_approval_routes(ctx: DesktopBridgeContext, audit: Any) -> list[Route]:
    """Build Starlette routes for memory proposals, action approvals, and safety toggles."""

    async def list_memory_proposals(request: Request) -> Response:
        status_filter = request.query_params.get("status", "pending").strip().lower()
        if status_filter not in {"pending", "approved", "rejected"}:
            return _json_response({"error": "Invalid proposal status filter"}, status_code=400)
        proposals = ctx.memory.list_proposals(status=status_filter)
        enriched: list[dict[str, Any]] = []
        for prop in proposals:
            item = dict(prop)
            item["current_value"] = None
            if prop.get("operation") in {"update", "delete"} and prop.get("record_id"):
                existing = ctx.memory.get(prop["namespace"], prop["record_id"])
                if existing.get("found") and isinstance(existing.get("record"), dict):
                    item["current_value"] = existing["record"].get("value")
            enriched.append(item)
        return _json_response({"proposals": enriched, "count": len(enriched)})

    async def approve_memory_proposal(request: Request) -> Response:
        proposal_id = request.path_params["proposal_id"]
        try:
            body = await _read_bounded_json(request)
            decided_by = str(body.get("decided_by", "operator"))
            decision_note = str(body.get("decision_note", ""))
            if ctx.effective_config().kill_switch:
                audit.record(
                    "desktop.memory.approve",
                    outcome="denied_kill_switch",
                    actor=decided_by,
                    details={"proposal_id": proposal_id},
                )
                return _json_response(
                    {"error": "Kill switch is active; memory writes are halted"},
                    status_code=403,
                )
            res = ctx.memory.approve_proposal(
                proposal_id, decided_by=decided_by, decision_note=decision_note
            )
            return _json_response(res)
        except PolicyViolationError as exc:
            return _json_response({"error": redact_text(str(exc))}, status_code=400)

    async def reject_memory_proposal(request: Request) -> Response:
        proposal_id = request.path_params["proposal_id"]
        try:
            body = await _read_bounded_json(request)
            decided_by = str(body.get("decided_by", "operator"))
            decision_note = str(body.get("decision_note", ""))
            res = ctx.memory.reject_proposal(
                proposal_id, decided_by=decided_by, decision_note=decision_note
            )
            return _json_response(res)
        except PolicyViolationError as exc:
            return _json_response({"error": redact_text(str(exc))}, status_code=400)

    async def list_actions(request: Request) -> Response:
        status_filter = request.query_params.get("status", "all").strip().lower()
        allowed = {
            "all",
            "pending",
            "approved",
            "executing",
            "consumed",
            "failed",
            "rejected",
            "cancelled",
            "expired",
        }
        if status_filter not in allowed:
            return _json_response({"error": "Invalid action status filter"}, status_code=400)
        items = ctx.actions.list_approvals(status=status_filter)
        return _json_response({"approvals": items, "count": len(items)})

    async def approve_and_execute_action(request: Request) -> Response:
        approval_id = request.path_params["approval_id"]
        try:
            body = await _read_bounded_json(request)
        except PolicyViolationError as exc:
            return _json_response({"error": redact_text(str(exc))}, status_code=400)

        approved_by = str(body.get("approved_by", "operator")).strip()
        if not approved_by:
            return _json_response({"error": "approved_by is required"}, status_code=400)

        effective = ctx.effective_config()
        ctx.actions.update_config(effective)

        if effective.kill_switch:
            audit.record(
                "desktop.action.approve_execute",
                outcome="denied_kill_switch",
                actor=approved_by,
                details={"approval_id": approval_id},
            )
            return _json_response(
                {"error": "Kill switch is active; all actions are halted"},
                status_code=403,
            )
        if effective.read_only_mode:
            audit.record(
                "desktop.action.approve_execute",
                outcome="denied_read_only",
                actor=approved_by,
                details={"approval_id": approval_id},
            )
            return _json_response({"error": "Bridge is in read-only mode"}, status_code=403)
        if not effective.actions_enabled:
            audit.record(
                "desktop.action.approve_execute",
                outcome="denied_disabled",
                actor=approved_by,
                details={"approval_id": approval_id},
            )
            return _json_response(
                {"error": "Controlled actions are disabled"}, status_code=403
            )

        ctx._loop = asyncio.get_running_loop()
        record = ctx.actions.get_approval(approval_id)
        if record is None:
            return _json_response(
                {"error": f"Approval {approval_id!r} not found"}, status_code=404
            )

        def _approve_and_run() -> dict[str, Any]:
            approved = ctx.actions.approve(approval_id, approved_by=approved_by)
            return ctx.actions.execute(
                approval_id=approval_id,
                token=approved["token"],
                action_name=record["action_name"],
                args=record["args"],
                actor_id=record["actor_id"],
                idempotency_key=f"desktop-{approval_id}",
            )

        try:
            executed = await asyncio.to_thread(_approve_and_run)
            return _json_response(executed)
        except ActionDeniedError as exc:
            return _json_response({"error": redact_text(str(exc))}, status_code=403)
        except PolicyViolationError as exc:
            return _json_response({"error": redact_text(str(exc))}, status_code=400)

    async def reject_action(request: Request) -> Response:
        approval_id = request.path_params["approval_id"]
        try:
            body = await _read_bounded_json(request)
            actor_id = str(body.get("actor_id", "operator"))
            res = ctx.actions.reject(approval_id, actor_id=actor_id)
            return _json_response(res)
        except ActionDeniedError as exc:
            return _json_response({"error": redact_text(str(exc))}, status_code=403)
        except PolicyViolationError as exc:
            return _json_response({"error": redact_text(str(exc))}, status_code=400)

    async def cancel_action(request: Request) -> Response:
        approval_id = request.path_params["approval_id"]
        try:
            body = await _read_bounded_json(request)
            actor_id = str(body.get("actor_id", "operator"))
            res = ctx.actions.cancel(approval_id, actor_id=actor_id)
            return _json_response(res)
        except ActionDeniedError as exc:
            return _json_response({"error": redact_text(str(exc))}, status_code=403)
        except PolicyViolationError as exc:
            return _json_response({"error": redact_text(str(exc))}, status_code=400)

    async def get_safety(_request: Request) -> Response:
        return _json_response(ctx.safety_state.snapshot())

    async def update_safety(request: Request) -> Response:
        try:
            body = await _read_bounded_json(request)
            updated = ctx.safety_state.update(
                read_only_mode=body.get("read_only_mode"),
                actions_enabled=body.get("actions_enabled"),
                kill_switch=body.get("kill_switch"),
                actor=str(body.get("actor", "operator")),
            )
            ctx.actions.update_config(ctx.effective_config())
            return _json_response(updated)
        except PolicyViolationError as exc:
            return _json_response({"error": redact_text(str(exc))}, status_code=400)

    async def list_memory_records(request: Request) -> Response:
        namespace = request.query_params.get("namespace", "all").strip()
        q = request.query_params.get("q", "")
        raw_limit = request.query_params.get("limit", "100").strip()
        try:
            limit = int(raw_limit)
        except ValueError:
            return _json_response({"error": "limit must be an integer"}, status_code=400)
        try:
            res = ctx.memory.list_records(namespace=namespace, query=q, limit=limit)
            return _json_response(res)
        except PolicyViolationError as exc:
            return _json_response({"error": redact_text(str(exc))}, status_code=400)

    async def propose_memory_route(request: Request) -> Response:
        if ctx.effective_config().kill_switch:
            return _json_response(
                {"error": "Kill switch is active; memory proposals are halted"},
                status_code=403,
            )
        try:
            body = await _read_bounded_json(request)
            res = ctx.memory.propose(
                namespace=str(body.get("namespace", "")),
                operation=str(body.get("operation", "")),
                key=str(body.get("key", "")),
                value=body.get("value"),
                record_id=body.get("record_id"),
                source=str(body.get("source", "operator-ui")),
                reason=str(body.get("reason", "")),
            )
            return _json_response(res)
        except PolicyViolationError as exc:
            return _json_response({"error": redact_text(str(exc))}, status_code=400)

    async def preview_action_route(request: Request) -> Response:
        effective = ctx.effective_config()
        ctx.actions.update_config(effective)
        if effective.kill_switch:
            return _json_response(
                {"error": "Kill switch is active; action previews are halted"},
                status_code=403,
            )
        try:
            body = await _read_bounded_json(request)
            action_name = str(body.get("action_name", "")).strip()
            raw_args = body.get("args")
            if not isinstance(raw_args, dict):
                raise PolicyViolationError("args must be an object")
            actor_id = str(body.get("actor_id", "operator-ui")).strip() or "operator-ui"
            raw_ttl = body.get("ttl_seconds", ctx.settings.approval_ttl_seconds)
            if isinstance(raw_ttl, bool) or not isinstance(raw_ttl, int):
                raise PolicyViolationError("ttl_seconds must be an integer")
            preview = ctx.actions.preview(
                action_name=action_name,
                args=raw_args,
                actor_id=actor_id,
                ttl_seconds=raw_ttl,
            )
            return _json_response(preview)
        except PolicyViolationError as exc:
            return _json_response({"error": redact_text(str(exc))}, status_code=400)

    return [
        Route("/api/memory/proposals", list_memory_proposals, methods=["GET"]),
        Route("/api/memory/records", list_memory_records, methods=["GET"]),
        Route("/api/memory/propose", propose_memory_route, methods=["POST"]),
        Route(
            "/api/memory/proposals/{proposal_id}/approve",
            approve_memory_proposal,
            methods=["POST"],
        ),
        Route(
            "/api/memory/proposals/{proposal_id}/reject",
            reject_memory_proposal,
            methods=["POST"],
        ),
        Route("/api/actions", list_actions, methods=["GET"]),
        Route("/api/actions/preview", preview_action_route, methods=["POST"]),
        Route(
            "/api/actions/{approval_id}/approve-execute",
            approve_and_execute_action,
            methods=["POST"],
        ),
        Route("/api/actions/{approval_id}/reject", reject_action, methods=["POST"]),
        Route("/api/actions/{approval_id}/cancel", cancel_action, methods=["POST"]),
        Route("/api/safety", get_safety, methods=["GET"]),
        Route("/api/safety", update_safety, methods=["POST"]),
    ]
