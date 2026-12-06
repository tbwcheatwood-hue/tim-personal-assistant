"""Approval-gated controlled action for creating email drafts ONLY (zero send path)."""

from __future__ import annotations

from collections.abc import Callable
import re
from typing import Any

from bridge.policy import BridgeConfig, PolicyViolationError
from bridge.policy_patterns import contains_secret_like_material

EMAIL_ACTIONS: frozenset[str] = frozenset({"email_create_draft"})
_EMAIL_ADDR_RE = re.compile(r"^[a-zA-Z0-9_.+-]+@[a-zA-Z0-9-]+\.[a-zA-Z0-9-.]+$")


def validate_email_action(
    action_name: str,
    args: dict[str, Any],
    *,
    denied_exc_cls: type[Exception] = PolicyViolationError,
) -> dict[str, Any]:
    """Validate arguments for `email_create_draft` strictly (rejecting any send flags/secrets)."""
    if action_name not in EMAIL_ACTIONS:
        raise denied_exc_cls(f"Unsupported email action: {action_name!r}")
    allowed = {"to", "subject", "body", "in_reply_to"}
    unknown = set(args.keys()) - allowed
    if unknown:
        raise PolicyViolationError(
            f"Unsupported args for email_create_draft: {sorted(unknown)}"
        )

    to_addr = str(args.get("to", "")).strip()
    if not _EMAIL_ADDR_RE.fullmatch(to_addr) or len(to_addr) > 160:
        raise PolicyViolationError("Invalid recipient email address")

    subject = str(args.get("subject", "")).strip()
    if not subject or len(subject) > 200 or "\n" in subject or "\r" in subject:
        raise PolicyViolationError("subject must be 1..200 single-line characters")

    body = str(args.get("body", "")).strip()
    if not body or len(body) > 8000:
        raise PolicyViolationError("body must be 1..8000 characters")
    if contains_secret_like_material(subject) or contains_secret_like_material(body):
        raise PolicyViolationError("Secret-like content prohibited in email draft")

    out: dict[str, Any] = {
        "to": to_addr,
        "subject": subject,
        "body": body,
    }
    in_reply_to = args.get("in_reply_to")
    if in_reply_to is not None and str(in_reply_to).strip():
        clean_reply = str(in_reply_to).strip()
        if "\n" in clean_reply or "\r" in clean_reply or len(clean_reply) > 128:
            raise PolicyViolationError("Invalid in_reply_to header")
        out["in_reply_to"] = clean_reply
    return out


def execute_email_action(
    *,
    approval_id: str,
    action_name: str,
    validated_args: dict[str, Any],
    now_iso: str,
    idempotency_key: str,
    cfg: BridgeConfig,
    email_draft_runner: Callable[[dict[str, Any]], dict[str, Any]] | None,
    denied_exc_cls: type[Exception] = PermissionError,
) -> dict[str, Any]:
    """Execute an approved Drafts-only email action (zero send path)."""
    if cfg.read_only_mode:
        raise denied_exc_cls("Email draft creation is blocked in read-only mode")
    if cfg.kill_switch:
        raise denied_exc_cls("Kill switch is active; email draft creation is halted")
    if email_draft_runner is None:
        raise denied_exc_cls("Email draft runner is unavailable")

    draft_res = email_draft_runner(dict(validated_args))
    return {
        "executed": True,
        "approval_id": approval_id,
        "action_name": action_name,
        "executed_at": now_iso,
        "idempotency_key": idempotency_key,
        "idempotent_replay": False,
        "draft_only": True,
        "sent": False,
        "result": draft_res,
    }
