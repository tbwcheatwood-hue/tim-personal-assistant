"""Temu Borg action boundary (strictly read-only; no mutating actions allowed)."""

from __future__ import annotations

from typing import Any

from bridge.policy import PolicyViolationError

TEMU_BORG_ACTIONS: frozenset[str] = frozenset()


def validate_temu_borg_action(
    action_name: str,
    _args: dict[str, Any],
    *,
    for_execution: bool,
    denied_exc_cls: type[Exception],
) -> dict[str, Any]:
    """Fail-closed guard: Temu Borg adapter remains strictly read-only."""
    msg = f"Temu Borg action {action_name!r} is disabled (read-only adapter)"
    raise denied_exc_cls(msg) if for_execution else PolicyViolationError(msg)


def execute_temu_borg_action(
    *,
    action_name: str,
    denied_exc_cls: type[Exception],
    **_kwargs: Any,
) -> dict[str, Any]:
    """Fail-closed guard preventing execution of Temu Borg actions."""
    raise denied_exc_cls(f"Temu Borg action {action_name!r} is disabled (read-only adapter)")
