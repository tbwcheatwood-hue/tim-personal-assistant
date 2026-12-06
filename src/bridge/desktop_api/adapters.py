"""Health, dashboard telemetry, overview views, alerts, and daily briefing routes."""

from __future__ import annotations

import asyncio
import os
from typing import Any

from starlette.requests import Request
from starlette.responses import Response
from starlette.routing import Route

from bridge.adapters.homelab import load_homelab_allowlist
from bridge.audit import redact_text
from bridge.dashboard import collect_dashboard_status
from bridge.desktop_api.common import DesktopBridgeContext, _json_response
from bridge.policy import PolicyViolationError, utc_now_iso
from bridge.version import get_version


def build_adapter_routes(ctx: DesktopBridgeContext, _audit: Any) -> list[Route]:
    """Build Starlette routes for health, telemetry, read-only overviews, alerts, and briefing."""

    async def health(_request: Request) -> Response:
        return _json_response(
            {
                "ok": True,
                "version": get_version(),
                "pid": os.getpid(),
                "observed_at": utc_now_iso(),
            }
        )

    async def status(_request: Request) -> Response:
        cfg = ctx.effective_config()
        payload = await collect_dashboard_status(cfg, registry=ctx.registry)
        pending_mem = ctx.memory.list_proposals(status="pending")
        pending_act = ctx.actions.list_approvals(status="pending")
        payload["pending_memory_count"] = len(pending_mem)
        payload["pending_action_count"] = len(pending_act)
        return _json_response(payload)

    async def calendar_overview(request: Request) -> Response:
        cfg = ctx.effective_config()
        if not ctx.registry.has("calendar-tasks"):
            return _json_response(
                {
                    "status": "disabled",
                    "observed_at": utc_now_iso(),
                    "events": [],
                    "tasks": [],
                    "counts": {"open_tasks": 0, "completed_tasks": 0, "local_events": 0, "synced_events": 0},
                    "simulated": cfg.mode == "simulated",
                    "error": "calendar-tasks adapter is disabled",
                }
            )
        raw_days = request.query_params.get("days", "14").strip()
        status_filter = request.query_params.get("status", "all").strip().lower()
        priority_filter = request.query_params.get("priority", "all").strip().lower()
        q = request.query_params.get("q", "").strip()
        try:
            days = max(1, min(int(raw_days), 90))
        except ValueError:
            return _json_response({"error": "days must be an integer"}, status_code=400)
        if status_filter not in {"all", "open", "in_progress", "completed", "cancelled"}:
            return _json_response({"error": "Invalid task status filter"}, status_code=400)
        if priority_filter not in {"all", "low", "medium", "high"}:
            return _json_response({"error": "Invalid task priority filter"}, status_code=400)

        adapter = ctx.registry.create_adapter("calendar-tasks", cfg)
        ev_res, task_res, health_res = await asyncio.gather(
            adapter.list_upcoming_events(days=days, limit=50),
            adapter.search_tasks(query=q, status=status_filter, limit=50),
            adapter.check_health(),
        )
        tasks = task_res.get("tasks", [])
        if priority_filter != "all":
            tasks = [t for t in tasks if t.get("priority") == priority_filter]
        return _json_response(
            {
                "status": health_res.get("status", "healthy"),
                "observed_at": utc_now_iso(),
                "simulated": bool(health_res.get("simulated")),
                "days": days,
                "events": ev_res.get("events", []),
                "tasks": tasks,
                "counts": {
                    "open_tasks": health_res.get("open_tasks", 0),
                    "completed_tasks": health_res.get("completed_tasks", 0),
                    "local_events": health_res.get("local_events", 0),
                    "synced_events": health_res.get("synced_events", 0),
                },
                "error": health_res.get("error") or ev_res.get("error") or task_res.get("error"),
            }
        )

    async def homelab_overview(_request: Request) -> Response:
        cfg = ctx.effective_config()
        observed_at = utc_now_iso()

        if ctx.registry.has("homelab"):
            hl_adapter = ctx.registry.create_adapter("homelab", cfg)
            allow_path = cfg.homelab_config_path or ctx.resolved_allowlist_path()
            allow_err: str | None = None
            service_ids: list[str] = []
            node_ids: list[str] = []
            scripts_meta: list[dict[str, Any]] = []
            if allow_path.is_file():
                try:
                    allow = load_homelab_allowlist(allow_path)
                    service_ids = list(allow.services.keys())
                    node_ids = list(allow.nodes.keys())
                    scripts_meta = [
                        {
                            "script_id": sid,
                            "description": spec.description,
                            "timeout_seconds": spec.timeout_seconds,
                            "args": list(spec.args),
                        }
                        for sid, spec in allow.maintenance_scripts.items()
                    ]
                except PolicyViolationError as exc:
                    allow_err = redact_text(str(exc))

            metrics_task = hl_adapter.get_host_metrics()
            svc_tasks = [hl_adapter.get_service_status(sid) for sid in service_ids]
            node_tasks = [hl_adapter.get_node_status(nid) for nid in node_ids]
            metrics = await metrics_task
            services = list(await asyncio.gather(*svc_tasks)) if svc_tasks else []
            nodes = list(await asyncio.gather(*node_tasks)) if node_tasks else []
            homelab_payload: dict[str, Any] = {
                "status": metrics.get("status", "healthy"),
                "metrics": metrics,
                "services": services,
                "nodes": nodes,
                "maintenance_scripts": scripts_meta,
                "allowlist_error": allow_err,
            }
        else:
            homelab_payload = {
                "status": "disabled",
                "metrics": None,
                "services": [],
                "nodes": [],
                "maintenance_scripts": [],
                "allowlist_error": "homelab adapter is disabled",
            }

        if ctx.registry.has("temu-borg"):
            borg_adapter = ctx.registry.create_adapter("temu-borg", cfg)
            borg_health = await borg_adapter.check_health()
            borg_identity = (
                await borg_adapter.get_node_identity()
                if borg_health.get("status") == "healthy"
                else None
            )
            borg_payload = {
                "status": borg_health.get("status", "unavailable"),
                "health": borg_health,
                "identity": borg_identity,
            }
        else:
            borg_payload = {
                "status": "disabled",
                "health": None,
                "identity": None,
            }

        return _json_response(
            {
                "observed_at": observed_at,
                "read_only": True,
                "homelab": homelab_payload,
                "temu_borg": borg_payload,
            }
        )

    async def alerts_check(request: Request) -> Response:
        force = request.query_params.get("force", "").strip().lower() in {"1", "true", "yes"}
        res = await ctx.proactive.evaluate_alerts(ctx, force=force)
        return _json_response(res)

    async def daily_briefing_route(request: Request) -> Response:
        raw_date = request.query_params.get("date", "").strip() or None
        try:
            res = await ctx.proactive.generate_daily_briefing(ctx, date=raw_date)
            return _json_response(res)
        except PolicyViolationError as exc:
            return _json_response({"error": redact_text(str(exc))}, status_code=400)

    async def usage_telemetry_route(request: Request) -> Response:
        raw_days = request.query_params.get("days", "30").strip()
        try:
            days = int(raw_days)
        except ValueError:
            return _json_response({"error": "days must be an integer"}, status_code=400)
        return _json_response(ctx.telemetry_usage.summary(days=days))

    async def email_triage_route(request: Request) -> Response:
        raw_limit = request.query_params.get("limit", "10").strip()
        try:
            limit = int(raw_limit)
        except ValueError:
            return _json_response({"error": "limit must be an integer"}, status_code=400)
        return _json_response(await ctx.create_email_adapter().triage_summary(limit=limit))

    async def email_test_route(_request: Request) -> Response:
        return _json_response(await ctx.create_email_adapter().check_health())

    return [
        Route("/internal/health", health, methods=["GET"]),
        Route("/api/status", status, methods=["GET"]),
        Route("/api/calendar/overview", calendar_overview, methods=["GET"]),
        Route("/api/homelab/overview", homelab_overview, methods=["GET"]),
        Route("/api/alerts/check", alerts_check, methods=["GET"]),
        Route("/api/briefing", daily_briefing_route, methods=["GET"]),
        Route("/api/telemetry/usage", usage_telemetry_route, methods=["GET"]),
        Route("/api/email/triage", email_triage_route, methods=["GET"]),
        Route("/api/email/test", email_test_route, methods=["POST"]),
    ]
