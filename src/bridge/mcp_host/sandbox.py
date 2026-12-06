"""Policy sandbox, schema validation, and output sanitization for external MCP tools."""

from __future__ import annotations

import json
from typing import Any, Literal

from bridge.audit import redact_text, redact_value
from bridge.mcp_host.models import McpServerConfig, validate_mcp_tool_name
from bridge.policy import PolicyViolationError


def validate_json_schema_value(
    value: Any,
    schema: dict[str, Any] | None,
    *,
    path: str = "arguments",
) -> Any:
    """Validate arguments/form input against a bounded JSON Schema subset."""
    if not schema or not isinstance(schema, dict):
        return value

    expected_type = schema.get("type")
    if "enum" in schema and isinstance(schema["enum"], list):
        if value not in schema["enum"]:
            raise PolicyViolationError(
                f"{path} must be one of {schema['enum']!r}"
            )

    if expected_type == "object":
        if not isinstance(value, dict):
            raise PolicyViolationError(f"{path} must be a JSON object")
        props = schema.get("properties") or {}
        required = schema.get("required") or []
        for req_key in required:
            if req_key not in value or value[req_key] is None:
                raise PolicyViolationError(f"{path}.{req_key} is required")
        if schema.get("additionalProperties") is False and isinstance(props, dict):
            unknown = set(value.keys()) - set(props.keys())
            if unknown:
                raise PolicyViolationError(
                    f"{path} contains unsupported properties: {sorted(unknown)}"
                )
        out: dict[str, Any] = {}
        for k, v in value.items():
            sub_schema = props.get(k) if isinstance(props, dict) else None
            out[k] = (
                validate_json_schema_value(v, sub_schema, path=f"{path}.{k}")
                if isinstance(sub_schema, dict)
                else v
            )
        return out

    if expected_type == "string":
        if not isinstance(value, str):
            raise PolicyViolationError(f"{path} must be a string")
        min_len = schema.get("minLength")
        max_len = schema.get("maxLength")
        if isinstance(min_len, int) and len(value) < min_len:
            raise PolicyViolationError(f"{path} must be at least {min_len} characters")
        if isinstance(max_len, int) and len(value) > max_len:
            raise PolicyViolationError(f"{path} exceeds {max_len} characters")
        if len(value) > 16384:
            raise PolicyViolationError(f"{path} exceeds maximum string length")
        return value

    if expected_type == "integer":
        if isinstance(value, bool) or not isinstance(value, int):
            raise PolicyViolationError(f"{path} must be an integer")
        return _check_numeric_bounds(value, schema, path)

    if expected_type == "number":
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise PolicyViolationError(f"{path} must be a number")
        return _check_numeric_bounds(value, schema, path)

    if expected_type == "boolean":
        if not isinstance(value, bool):
            raise PolicyViolationError(f"{path} must be a boolean")
        return value

    if expected_type == "array":
        if not isinstance(value, list):
            raise PolicyViolationError(f"{path} must be an array")
        if len(value) > 200:
            raise PolicyViolationError(f"{path} exceeds 200 items")
        item_schema = schema.get("items")
        if isinstance(item_schema, dict):
            return [
                validate_json_schema_value(item, item_schema, path=f"{path}[{idx}]")
                for idx, item in enumerate(value)
            ]
        return value

    return value


def _check_numeric_bounds(
    value: int | float, schema: dict[str, Any], path: str
) -> int | float:
    minimum = schema.get("minimum")
    maximum = schema.get("maximum")
    if isinstance(minimum, (int, float)) and value < minimum:
        raise PolicyViolationError(f"{path} must be >= {minimum}")
    if isinstance(maximum, (int, float)) and value > maximum:
        raise PolicyViolationError(f"{path} must be <= {maximum}")
    return value


def resolve_effective_tool_policy(
    server: McpServerConfig,
    tool_name: str,
    *,
    read_only_hint: bool | None = None,
    destructive_hint: bool | None = None,
) -> tuple[bool, Literal["read_only", "approval_gated"]]:
    """Resolve effective enable state and safety mode for one external MCP tool."""
    canonical = validate_mcp_tool_name(tool_name)
    if not server.enabled:
        return False, "approval_gated"

    override = server.tool_policies.get(canonical)
    if override is not None and not override.enabled:
        return False, "approval_gated"

    # Server-side invariant: tools marked destructive or non-read-only MUST remain approval_gated.
    if destructive_hint is True or read_only_hint is False:
        return True, "approval_gated"

    if override is not None:
        return True, override.mode
    return True, server.default_mode


def cap_and_sanitize_mcp_result(
    *,
    server_id: str,
    tool_name: str,
    raw_payload: Any,
    max_bytes: int,
) -> dict[str, Any]:
    """Redact credentials, cap payload size, and tag external MCP output as untrusted."""
    redacted = redact_value(raw_payload)
    wrapped: dict[str, Any] = {
        "source": f"mcp:{server_id}:{tool_name}",
        "server_id": server_id,
        "tool_name": tool_name,
        "untrusted_data": True,
        "result": redacted,
    }
    encoded = json.dumps(wrapped, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    if len(encoded) <= max_bytes:
        return wrapped

    preview_text = redact_text(
        json.dumps(redacted, ensure_ascii=False)[: max(256, max_bytes // 2)]
    )
    return {
        "source": f"mcp:{server_id}:{tool_name}",
        "server_id": server_id,
        "tool_name": tool_name,
        "untrusted_data": True,
        "truncated": True,
        "max_bytes": max_bytes,
        "preview": preview_text,
    }
