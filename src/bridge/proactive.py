"""Strictly read-only proactive alert evaluation and Daily Briefing synthesizer."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

from bridge.adapters.homelab import load_homelab_allowlist
from bridge.audit import get_audit_logger, redact_text
from bridge.policy import PolicyViolationError, utc_now_iso
from bridge.settings_store import UserSettings

if TYPE_CHECKING:
    from bridge.desktop_api.common import DesktopBridgeContext

MAX_SPEECH_TEXT_CHARS = 950


def _parse_hhmm(hhmm: str) -> tuple[int, int]:
    parts = hhmm.strip().split(":")
    return int(parts[0]), int(parts[1])


def is_quiet_hours(now_local: datetime, settings: UserSettings) -> bool:
    """Return True when quiet hours are enabled and now_local falls inside the window."""
    if not settings.alert_quiet_hours_enabled:
        return False
    sh, sm = _parse_hhmm(settings.alert_quiet_start)
    eh, em = _parse_hhmm(settings.alert_quiet_end)
    cur_min = now_local.hour * 60 + now_local.minute
    start_min = sh * 60 + sm
    end_min = eh * 60 + em
    if start_min == end_min:
        return True
    if start_min < end_min:
        return start_min <= cur_min < end_min
    # Overnight window (e.g. 22:00 -> 07:00)
    return cur_min >= start_min or cur_min < end_min


class ProactiveMonitor:
    """Evaluates read-only calendar/homelab alerts with cooldowns and quiet hours."""

    def __init__(self) -> None:
        self._last_sent: dict[str, datetime] = {}
        self._last_briefing_date: str | None = None
        self._audit = get_audit_logger()

    def _should_notify(self, key: str, now_utc: datetime, cooldown_minutes: int) -> bool:
        prev = self._last_sent.get(key)
        if prev is not None and (now_utc - prev) < timedelta(minutes=cooldown_minutes):
            return False
        self._last_sent[key] = now_utc
        return True

    async def evaluate_alerts(
        self,
        ctx: DesktopBridgeContext,
        *,
        now: datetime | None = None,
        force: bool = False,
    ) -> dict[str, Any]:
        """Run a strictly read-only alert sweep across calendar, tasks, and homelab."""
        now_utc = now.astimezone(UTC) if now is not None else datetime.now(UTC)
        now_local = now if now is not None else datetime.now().astimezone()
        settings = ctx.settings
        cfg = ctx.effective_config()
        quiet = is_quiet_hours(now_local, settings)

        if not settings.alerts_enabled and not force:
            return {
                "observed_at": utc_now_iso(),
                "read_only": True,
                "alerts_enabled": False,
                "quiet_hours_active": quiet,
                "active_alerts": [],
                "triggered": [],
                "briefing_due": False,
                "briefing_date": None,
            }

        active_alerts: list[dict[str, Any]] = []

        # 1. Calendar & Task reminders (read-only)
        if settings.alert_calendar_enabled and ctx.registry.has("calendar-tasks"):
            try:
                cal = ctx.registry.create_adapter("calendar-tasks", cfg)
                ev_res = await cal.list_upcoming_events(days=1, limit=20)
                lead = timedelta(minutes=settings.alert_calendar_lead_minutes)
                for ev in ev_res.get("events", []):
                    raw_start = ev.get("start_at")
                    if not isinstance(raw_start, str):
                        continue
                    try:
                        start_dt = datetime.fromisoformat(raw_start)
                        if start_dt.tzinfo is None:
                            start_dt = start_dt.replace(tzinfo=UTC)
                    except ValueError:
                        continue
                    delta = start_dt - now_utc
                    if timedelta(0) <= delta <= lead:
                        mins = max(0, int(delta.total_seconds() // 60))
                        title = redact_text(str(ev.get("title", "Upcoming Event"))[:120])
                        loc = redact_text(str(ev.get("location", "")).strip()[:80])
                        body = f"Starts in {mins} min" + (f" @ {loc}" if loc else "")
                        active_alerts.append(
                            {
                                "key": f"calendar:event:{ev.get('event_id', title)}",
                                "category": "calendar",
                                "severity": "info",
                                "title": f"Upcoming: {title}",
                                "body": body,
                            }
                        )

                task_res = await cal.search_tasks(query="", status="open", limit=25)
                for task in task_res.get("tasks", []):
                    raw_due = task.get("due_at")
                    if not isinstance(raw_due, str) or not raw_due.strip():
                        continue
                    try:
                        due_dt = datetime.fromisoformat(raw_due)
                        if due_dt.tzinfo is None:
                            due_dt = due_dt.replace(tzinfo=UTC)
                    except ValueError:
                        continue
                    if due_dt <= now_utc:
                        title = redact_text(str(task.get("title", "Task Due"))[:120])
                        active_alerts.append(
                            {
                                "key": f"calendar:task:{task.get('task_id', title)}",
                                "category": "task",
                                "severity": "warning",
                                "title": f"Task Due / Overdue: {title}",
                                "body": f"Priority: {task.get('priority', 'medium')}",
                            }
                        )
            except Exception as exc:
                self._audit.record(
                    "proactive.calendar_check",
                    outcome="error",
                    details={"error": redact_text(str(exc))},
                )

        # 2. Homelab threshold & node reachability checks (read-only)
        if ctx.registry.has("homelab"):
            try:
                homelab = ctx.registry.create_adapter("homelab", cfg)
                if (
                    settings.alert_cpu_temp_enabled
                    or settings.alert_gpu_temp_enabled
                    or settings.alert_disk_enabled
                ):
                    metrics = await homelab.get_host_metrics()
                    if settings.alert_cpu_temp_enabled:
                        temps = metrics.get("temperatures") or []
                        hot = [
                            t
                            for t in temps
                            if isinstance(t, dict)
                            and isinstance(t.get("current_c"), (int, float))
                            and float(t["current_c"]) >= settings.alert_cpu_temp_c
                        ]
                        if hot:
                            peak = max(float(t["current_c"]) for t in hot)
                            sensor = redact_text(str(hot[0].get("sensor", "CPU"))[:48])
                            active_alerts.append(
                                {
                                    "key": "homelab:cpu_temp",
                                    "category": "homelab",
                                    "severity": "warning",
                                    "title": f"High Host Temperature ({peak:.1f}°C)",
                                    "body": f"{sensor} >= {settings.alert_cpu_temp_c:.0f}°C threshold",
                                }
                            )
                    if settings.alert_gpu_temp_enabled:
                        gpus = metrics.get("gpus") or []
                        for idx, g in enumerate(gpus):
                            if not isinstance(g, dict):
                                continue
                            temp = g.get("temperature_c")
                            if (
                                isinstance(temp, (int, float))
                                and float(temp) >= settings.alert_gpu_temp_c
                            ):
                                gname = redact_text(str(g.get("name", f"GPU {idx}"))[:48])
                                active_alerts.append(
                                    {
                                        "key": f"homelab:gpu_temp:{idx}",
                                        "category": "homelab",
                                        "severity": "warning",
                                        "title": f"High GPU Temp: {gname} ({float(temp):.0f}°C)",
                                        "body": f"Threshold: {settings.alert_gpu_temp_c:.0f}°C",
                                    }
                                )
                    if settings.alert_disk_enabled:
                        disk = metrics.get("disk") or {}
                        pct = disk.get("percent")
                        if (
                            isinstance(pct, (int, float))
                            and float(pct) >= settings.alert_disk_percent
                        ):
                            mount = redact_text(str(disk.get("mount", "/"))[:32])
                            active_alerts.append(
                                {
                                    "key": "homelab:disk_full",
                                    "category": "homelab",
                                    "severity": "warning",
                                    "title": f"Disk Space High on {mount} ({float(pct):.1f}%)",
                                    "body": f"Threshold: {settings.alert_disk_percent:.0f}%",
                                }
                            )

                if settings.alert_node_unreachable_enabled:
                    allow_path = cfg.homelab_config_path or ctx.resolved_allowlist_path()
                    try:
                        allow = load_homelab_allowlist(allow_path)
                        node_ids = list(allow.nodes.keys())
                    except PolicyViolationError:
                        node_ids = []
                    if node_ids:
                        node_statuses = await asyncio.gather(
                            *(homelab.get_node_status(nid) for nid in node_ids),
                            return_exceptions=True,
                        )
                        for nid, res in zip(node_ids, node_statuses):
                            if isinstance(res, Exception) or (
                                isinstance(res, dict) and res.get("status") != "healthy"
                            ):
                                err_txt = (
                                    str(res)
                                    if isinstance(res, Exception)
                                    else str((res or {}).get("error") or "unreachable")
                                )
                                active_alerts.append(
                                    {
                                        "key": f"homelab:node:{nid}",
                                        "category": "homelab",
                                        "severity": "critical",
                                        "title": f"Homelab Node Unreachable: {nid}",
                                        "body": redact_text(err_txt[:140]),
                                    }
                                )
            except Exception as exc:
                self._audit.record(
                    "proactive.homelab_check",
                    outcome="error",
                    details={"error": redact_text(str(exc))},
                )

        triggered: list[dict[str, Any]] = []
        if not quiet or force:
            for alert in active_alerts:
                if force or self._should_notify(
                    alert["key"], now_utc, settings.alert_cooldown_minutes
                ):
                    triggered.append(alert)

        # 3. Scheduled Daily Briefing check
        briefing_due = False
        today_str = now_local.date().isoformat()
        if settings.daily_briefing_enabled and (not quiet or force):
            bh, bm = _parse_hhmm(settings.daily_briefing_time)
            cur_min = now_local.hour * 60 + now_local.minute
            target_min = bh * 60 + bm
            if cur_min >= target_min and self._last_briefing_date != today_str:
                briefing_due = True
                self._last_briefing_date = today_str

        return {
            "observed_at": utc_now_iso(),
            "read_only": True,
            "alerts_enabled": settings.alerts_enabled,
            "quiet_hours_active": quiet,
            "active_alerts": active_alerts,
            "triggered": triggered,
            "briefing_due": briefing_due,
            "briefing_date": today_str if briefing_due else None,
        }

    async def generate_daily_briefing(
        self,
        ctx: DesktopBridgeContext,
        *,
        date: str | None = None,
    ) -> dict[str, Any]:
        """Assemble a strictly read-only Daily Briefing across calendar, homelab, and Temu Borg."""
        cfg = ctx.effective_config()
        observed_at = utc_now_iso()
        target_date = (date or "").strip() or datetime.now().astimezone().date().isoformat()

        async def _load_calendar() -> dict[str, Any]:
            if not ctx.registry.has("calendar-tasks"):
                return {"status": "disabled", "events": [], "due_today_tasks": [], "overdue_tasks": [], "high_priority_tasks": [], "summary": {"event_count": 0, "due_today_count": 0, "overdue_count": 0, "open_task_count": 0}}
            return await ctx.registry.create_adapter("calendar-tasks", cfg).daily_briefing(
                date=target_date
            )

        async def _load_homelab() -> dict[str, Any]:
            if not ctx.registry.has("homelab"):
                return {"status": "disabled"}
            return await ctx.registry.create_adapter("homelab", cfg).get_host_metrics()

        async def _load_borg() -> dict[str, Any]:
            if not ctx.registry.has("temu-borg"):
                return {"status": "disabled"}
            return await ctx.registry.create_adapter("temu-borg", cfg).check_health()

        async def _load_email() -> dict[str, Any]:
            if not ctx.settings.email_triage_enabled or not ctx.registry.has("email-triage"):
                return {"status": "disabled", "enabled": False, "items": []}
            return await ctx.create_email_adapter().triage_summary(limit=8)

        cal_res, hl_res, borg_res, email_res = await asyncio.gather(
            _load_calendar(), _load_homelab(), _load_borg(), _load_email()
        )

        cal_summary = cal_res.get("summary") or {}
        ev_cnt = int(cal_summary.get("event_count", len(cal_res.get("events", []))))
        due_cnt = int(cal_summary.get("due_today_count", len(cal_res.get("due_today_tasks", []))))
        over_cnt = int(cal_summary.get("overdue_count", len(cal_res.get("overdue_tasks", []))))
        open_cnt = int(cal_summary.get("open_task_count", 0))

        cpu_pct = (hl_res.get("cpu") or {}).get("percent")
        mem_pct = (hl_res.get("memory") or {}).get("percent")
        disk_pct = (hl_res.get("disk") or {}).get("percent")
        borg_status = str(borg_res.get("status", "unavailable"))

        speech_parts = [
            f"Daily briefing for {target_date}.",
            f"You have {ev_cnt} calendar event{'s' if ev_cnt != 1 else ''}, "
            f"{due_cnt} task{'s' if due_cnt != 1 else ''} due today, "
            f"and {over_cnt} overdue task{'s' if over_cnt != 1 else ''}.",
        ]
        events = cal_res.get("events") or []
        if events:
            first_ev = events[0]
            speech_parts.append(
                f"Next event: {redact_text(str(first_ev.get('title', ''))[:80])}."
            )
        if email_res.get("enabled") and email_res.get("status") == "healthy":
            unread_cnt = int(email_res.get("unread_count", 0))
            high_cnt = int(email_res.get("high_priority_count", 0))
            speech_parts.append(
                f"Inbox triage reports {unread_cnt} unread email{'s' if unread_cnt != 1 else ''} "
                f"({high_cnt} high priority)."
            )
        if cpu_pct is not None and mem_pct is not None and disk_pct is not None:
            speech_parts.append(
                f"Local workstation CPU is at {float(cpu_pct):.0f} percent, "
                f"memory at {float(mem_pct):.0f} percent, disk at {float(disk_pct):.0f} percent."
            )
        speech_parts.append(f"Temu Borg gateway is {borg_status}.")
        speech_text = redact_text(" ".join(speech_parts))[:MAX_SPEECH_TEXT_CHARS]

        self._audit.record(
            "proactive.daily_briefing",
            outcome="ok",
            details={"date": target_date, "events": ev_cnt, "overdue": over_cnt},
        )
        return {
            "date": target_date,
            "observed_at": observed_at,
            "read_only": True,
            "calendar": cal_res,
            "homelab": hl_res,
            "temu_borg": borg_res,
            "email_triage": email_res,
            "summary": {
                "event_count": ev_cnt,
                "due_today_count": due_cnt,
                "overdue_count": over_cnt,
                "open_task_count": open_cnt,
                "homelab_status": hl_res.get("status", "unavailable"),
                "temu_borg_status": borg_status,
                "email_unread_count": int(email_res.get("unread_count", 0))
                if email_res.get("enabled")
                else 0,
            },
            "speech_text": speech_text,
        }
