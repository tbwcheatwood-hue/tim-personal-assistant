"""Calendar and task domain validation and execution for controlled actions."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from bridge.policy import BridgeConfig, PolicyViolationError

CALENDAR_ACTIONS = frozenset(
    {
        "calendar_task_create",
        "calendar_task_update",
        "calendar_task_complete",
        "calendar_event_create",
        "calendar_event_update",
        "calendar_event_delete",
    }
)


def _load_calendar_module_or_deny(
    *, for_execution: bool, denied_exc_cls: type[Exception]
) -> Any:
    try:
        from bridge.adapters import calendar_tasks
    except ModuleNotFoundError as exc:
        err = "Calendar & tasks adapter is not installed"
        raise denied_exc_cls(err) if for_execution else PolicyViolationError(err) from exc
    return calendar_tasks


def validate_calendar_action(
    action_name: str,
    args: dict[str, Any],
    *,
    cfg: BridgeConfig,
    for_execution: bool,
    denied_exc_cls: type[Exception],
) -> dict[str, Any]:
    """Validate and canonicalize local calendar/task action arguments."""
    cal = _load_calendar_module_or_deny(
        for_execution=for_execution, denied_exc_cls=denied_exc_cls
    )

    if action_name == "calendar_task_create":
        allowed_keys = {"title", "notes", "priority", "due_at", "tags"}
        unknown = set(args.keys()) - allowed_keys
        if unknown:
            raise PolicyViolationError(f"Unsupported action arguments: {sorted(unknown)}")
        due_raw = args.get("due_at")
        return {
            "title": cal.validate_title(args.get("title")),
            "notes": cal.validate_notes(args.get("notes"), field="notes"),
            "priority": cal.validate_priority(args.get("priority", "medium")),
            "due_at": cal.normalize_iso_datetime(due_raw, field="due_at") if due_raw else None,
            "tags": cal.validate_tags(args.get("tags")),
        }

    if action_name == "calendar_task_update":
        allowed_keys = {
            "task_id",
            "title",
            "notes",
            "status",
            "priority",
            "due_at",
            "tags",
            "current_title",
        }
        unknown = set(args.keys()) - allowed_keys
        if unknown:
            raise PolicyViolationError(f"Unsupported action arguments: {sorted(unknown)}")
        raw_tid = args.get("task_id")
        if not isinstance(raw_tid, str) or not raw_tid.strip():
            raise PolicyViolationError("task_id is required")
        task_id = raw_tid.strip()
        patch_keys = {"title", "notes", "status", "priority", "due_at", "tags"}
        if not any(k in args for k in patch_keys):
            raise PolicyViolationError("At least one field to update is required")
        canonical_patch: dict[str, Any] = {"task_id": task_id}
        if "current_title" in args:
            canonical_patch["current_title"] = cal.validate_title(args["current_title"])
        if "title" in args:
            canonical_patch["title"] = cal.validate_title(args["title"])
        if "notes" in args:
            canonical_patch["notes"] = cal.validate_notes(args["notes"], field="notes")
        if "status" in args:
            canonical_patch["status"] = cal.validate_task_status(args["status"])
        if "priority" in args:
            canonical_patch["priority"] = cal.validate_priority(args["priority"])
        if "due_at" in args:
            canonical_patch["due_at"] = (
                cal.normalize_iso_datetime(args["due_at"], field="due_at")
                if args["due_at"] is not None
                else None
            )
        if "tags" in args:
            canonical_patch["tags"] = cal.validate_tags(args["tags"])
        if not for_execution:
            store = cal.CalendarTasksStore(cfg.resolved_calendar_db_path())
            existing = store.get_task(task_id)
            if existing is None:
                raise PolicyViolationError(f"Task {task_id!r} not found")
            if "current_title" in canonical_patch and (
                canonical_patch["current_title"] != existing["title"]
            ):
                raise PolicyViolationError("current_title does not match target task")
            canonical_patch["current_title"] = existing["title"]
        return canonical_patch

    if action_name == "calendar_task_complete":
        allowed_keys = {"task_id", "title"}
        unknown = set(args.keys()) - allowed_keys
        if unknown:
            raise PolicyViolationError(f"Unsupported action arguments: {sorted(unknown)}")
        raw_tid = args.get("task_id")
        if not isinstance(raw_tid, str) or not raw_tid.strip():
            raise PolicyViolationError("task_id is required")
        task_id = raw_tid.strip()
        canonical_comp: dict[str, Any] = {"task_id": task_id}
        if "title" in args:
            canonical_comp["title"] = cal.validate_title(args["title"])
        if not for_execution:
            store = cal.CalendarTasksStore(cfg.resolved_calendar_db_path())
            existing = store.get_task(task_id)
            if existing is None:
                raise PolicyViolationError(f"Task {task_id!r} not found")
            if "title" in canonical_comp and canonical_comp["title"] != existing["title"]:
                raise PolicyViolationError("title does not match target task")
            canonical_comp["title"] = existing["title"]
        return canonical_comp

    if action_name == "calendar_event_create":
        allowed_keys = {"title", "start_at", "end_at", "description", "location", "all_day"}
        unknown = set(args.keys()) - allowed_keys
        if unknown:
            raise PolicyViolationError(f"Unsupported action arguments: {sorted(unknown)}")
        start_iso = cal.normalize_iso_datetime(args.get("start_at"), field="start_at")
        end_iso = cal.normalize_iso_datetime(args.get("end_at"), field="end_at")
        if datetime.fromisoformat(end_iso) < datetime.fromisoformat(start_iso):
            raise PolicyViolationError("end_at must not precede start_at")
        all_day = args.get("all_day", False)
        if not isinstance(all_day, bool):
            raise PolicyViolationError("all_day must be a boolean")
        return {
            "title": cal.validate_title(args.get("title")),
            "start_at": start_iso,
            "end_at": end_iso,
            "description": cal.validate_notes(args.get("description"), field="description"),
            "location": cal.validate_location(args.get("location")),
            "all_day": all_day,
        }

    if action_name == "calendar_event_update":
        allowed_keys = {
            "event_id",
            "title",
            "start_at",
            "end_at",
            "description",
            "location",
            "all_day",
            "current_title",
        }
        unknown = set(args.keys()) - allowed_keys
        if unknown:
            raise PolicyViolationError(f"Unsupported action arguments: {sorted(unknown)}")
        raw_eid = args.get("event_id")
        if not isinstance(raw_eid, str) or not raw_eid.strip():
            raise PolicyViolationError("event_id is required")
        event_id = raw_eid.strip()
        patch_keys = {"title", "start_at", "end_at", "description", "location", "all_day"}
        if not any(k in args for k in patch_keys):
            raise PolicyViolationError("At least one event field to update is required")
        canonical_evt: dict[str, Any] = {"event_id": event_id}
        if "current_title" in args:
            canonical_evt["current_title"] = cal.validate_title(args["current_title"])
        if "title" in args:
            canonical_evt["title"] = cal.validate_title(args["title"])
        if "start_at" in args:
            canonical_evt["start_at"] = cal.normalize_iso_datetime(
                args["start_at"], field="start_at"
            )
        if "end_at" in args:
            canonical_evt["end_at"] = cal.normalize_iso_datetime(
                args["end_at"], field="end_at"
            )
        if "description" in args:
            canonical_evt["description"] = cal.validate_notes(
                args["description"], field="description"
            )
        if "location" in args:
            canonical_evt["location"] = cal.validate_location(args["location"])
        if "all_day" in args:
            if not isinstance(args["all_day"], bool):
                raise PolicyViolationError("all_day must be a boolean")
            canonical_evt["all_day"] = args["all_day"]
        if not for_execution:
            store = cal.CalendarTasksStore(cfg.resolved_calendar_db_path())
            existing = store.get_event(event_id)
            if existing is None:
                raise PolicyViolationError(f"Local calendar event {event_id!r} not found")
            if "current_title" in canonical_evt and (
                canonical_evt["current_title"] != existing["title"]
            ):
                raise PolicyViolationError("current_title does not match target event")
            eff_start = canonical_evt.get("start_at", existing["start_at"])
            eff_end = canonical_evt.get("end_at", existing["end_at"])
            if datetime.fromisoformat(eff_end) < datetime.fromisoformat(eff_start):
                raise PolicyViolationError("end_at must not precede start_at")
            canonical_evt["current_title"] = existing["title"]
        return canonical_evt

    if action_name == "calendar_event_delete":
        allowed_keys = {"event_id", "title", "start_at"}
        unknown = set(args.keys()) - allowed_keys
        if unknown:
            raise PolicyViolationError(f"Unsupported action arguments: {sorted(unknown)}")
        raw_eid = args.get("event_id")
        if not isinstance(raw_eid, str) or not raw_eid.strip():
            raise PolicyViolationError("event_id is required")
        event_id = raw_eid.strip()
        canonical_del: dict[str, Any] = {"event_id": event_id}
        if "title" in args:
            canonical_del["title"] = cal.validate_title(args["title"])
        if "start_at" in args:
            canonical_del["start_at"] = cal.normalize_iso_datetime(
                args["start_at"], field="start_at"
            )
        if not for_execution:
            store = cal.CalendarTasksStore(cfg.resolved_calendar_db_path())
            existing = store.get_event(event_id)
            if existing is None:
                raise PolicyViolationError(f"Local calendar event {event_id!r} not found")
            if "title" in canonical_del and canonical_del["title"] != existing["title"]:
                raise PolicyViolationError("title does not match target event")
            if "start_at" in canonical_del and canonical_del["start_at"] != existing["start_at"]:
                raise PolicyViolationError("start_at does not match target event")
            canonical_del["title"] = existing["title"]
            canonical_del["start_at"] = existing["start_at"]
        return canonical_del

    raise PolicyViolationError(f"Unsupported calendar action: {action_name!r}")


def execute_calendar_action(
    *,
    approval_id: str,
    action_name: str,
    validated_args: dict[str, Any],
    now_iso: str,
    idempotency_key: str,
    cfg: BridgeConfig,
    denied_exc_cls: type[Exception],
) -> dict[str, Any]:
    """Execute a validated local calendar or task action."""
    cal = _load_calendar_module_or_deny(for_execution=True, denied_exc_cls=denied_exc_cls)
    store = cal.CalendarTasksStore(cfg.resolved_calendar_db_path())

    if action_name == "calendar_task_create":
        record = store.create_task(
            title=validated_args["title"],
            notes=validated_args["notes"],
            priority=validated_args["priority"],
            due_at=validated_args["due_at"],
            tags=validated_args["tags"],
        )
        return {
            "executed": True,
            "approval_id": approval_id,
            "action_name": action_name,
            "task": record,
            "executed_at": now_iso,
            "idempotency_key": idempotency_key,
            "idempotent_replay": False,
        }

    if action_name == "calendar_task_update":
        task_id = str(validated_args["task_id"])
        existing_task = store.get_task(task_id)
        if existing_task is None:
            raise denied_exc_cls(f"Task {task_id!r} no longer exists")
        if "current_title" in validated_args and (
            validated_args["current_title"] != existing_task["title"]
        ):
            raise denied_exc_cls("Target task title changed since approval")
        update_kwargs: dict[str, Any] = {
            "title": validated_args.get("title"),
            "notes": validated_args.get("notes"),
            "status": validated_args.get("status"),
            "priority": validated_args.get("priority"),
            "tags": validated_args.get("tags"),
        }
        if "due_at" in validated_args:
            update_kwargs["due_at"] = validated_args["due_at"]
        record = store.update_task(task_id, **update_kwargs)
        return {
            "executed": True,
            "approval_id": approval_id,
            "action_name": action_name,
            "task": record,
            "executed_at": now_iso,
            "idempotency_key": idempotency_key,
            "idempotent_replay": False,
        }

    if action_name == "calendar_task_complete":
        task_id = str(validated_args["task_id"])
        existing_task = store.get_task(task_id)
        if existing_task is None:
            raise denied_exc_cls(f"Task {task_id!r} no longer exists")
        if "title" in validated_args and validated_args["title"] != existing_task["title"]:
            raise denied_exc_cls("Target task title changed since approval")
        record = store.complete_task(task_id)
        return {
            "executed": True,
            "approval_id": approval_id,
            "action_name": action_name,
            "task": record,
            "executed_at": now_iso,
            "idempotency_key": idempotency_key,
            "idempotent_replay": False,
        }

    if action_name == "calendar_event_create":
        evt = store.create_event(
            title=validated_args["title"],
            start_at=validated_args["start_at"],
            end_at=validated_args["end_at"],
            description=validated_args["description"],
            location=validated_args["location"],
            all_day=validated_args["all_day"],
        )
        return {
            "executed": True,
            "approval_id": approval_id,
            "action_name": action_name,
            "event": evt,
            "executed_at": now_iso,
            "idempotency_key": idempotency_key,
            "idempotent_replay": False,
        }

    if action_name == "calendar_event_update":
        event_id = str(validated_args["event_id"])
        existing_evt = store.get_event(event_id)
        if existing_evt is None:
            raise denied_exc_cls(f"Local calendar event {event_id!r} no longer exists")
        if "current_title" in validated_args and (
            validated_args["current_title"] != existing_evt["title"]
        ):
            raise denied_exc_cls("Target event title changed since approval")
        evt = store.update_event(
            event_id,
            title=validated_args.get("title"),
            start_at=validated_args.get("start_at"),
            end_at=validated_args.get("end_at"),
            description=validated_args.get("description"),
            location=validated_args.get("location"),
            all_day=validated_args.get("all_day"),
        )
        return {
            "executed": True,
            "approval_id": approval_id,
            "action_name": action_name,
            "event": evt,
            "executed_at": now_iso,
            "idempotency_key": idempotency_key,
            "idempotent_replay": False,
        }

    if action_name == "calendar_event_delete":
        event_id = str(validated_args["event_id"])
        existing_evt = store.get_event(event_id)
        if existing_evt is None:
            raise denied_exc_cls(f"Local calendar event {event_id!r} no longer exists")
        if "title" in validated_args and validated_args["title"] != existing_evt["title"]:
            raise denied_exc_cls("Target event title changed since approval")
        deleted = store.delete_event(event_id)
        return {
            "executed": True,
            "approval_id": approval_id,
            "action_name": action_name,
            "deleted": deleted,
            "executed_at": now_iso,
            "idempotency_key": idempotency_key,
            "idempotent_replay": False,
        }

    raise denied_exc_cls(f"Unsupported calendar action: {action_name!r}")
