"""Pydantic models and validation for external MCP servers, 2026-07-28 Tasks, and Elicitations."""

from __future__ import annotations

import re
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from bridge.policy import (
    PolicyViolationError,
    validate_mcp_http_url,
    validate_mcp_server_id,
    validate_mcp_stdio_command,
)
from bridge.policy_patterns import contains_secret_like_material

TOOL_NAME_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_.:-]{0,127}$")
ENV_VAR_NAME_RE = re.compile(r"^[A-Z_][A-Z0-9_]{0,63}$")
MAX_ELICITATION_PROPERTIES = 20

FORBIDDEN_ELICITATION_KEYWORDS: tuple[str, ...] = (
    "password",
    "passwd",
    "passphrase",
    "secret",
    "api_key",
    "apikey",
    "token",
    "bearer",
    "credential",
    "private_key",
    "ssh_key",
    "auth_header",
    "oauth",
)


def validate_mcp_tool_name(tool_name: str) -> str:
    """Validate an external MCP tool identifier."""
    cleaned = str(tool_name or "").strip()
    if not TOOL_NAME_RE.fullmatch(cleaned):
        raise PolicyViolationError(f"Invalid external MCP tool name: {tool_name!r}")
    return cleaned


def _contains_forbidden_secret_field(*texts: Any) -> bool:
    combined = " ".join(str(t or "") for t in texts).lower()
    normalized = re.sub(r"[^a-z0-9]+", "_", combined)
    for kw in FORBIDDEN_ELICITATION_KEYWORDS:
        if kw in normalized or kw.replace("_", "") in combined:
            return True
    return False


def validate_elicitation_form_schema(schema: dict[str, Any] | None) -> dict[str, Any]:
    """Validate MCP Form-mode requestedSchema and reject any credential/secret fields."""
    if not isinstance(schema, dict):
        raise PolicyViolationError("Elicitation form requestedSchema must be a JSON object")
    schema_type = schema.get("type", "object")
    if schema_type != "object":
        raise PolicyViolationError("Elicitation form requestedSchema type must be 'object'")
    props = schema.get("properties")
    if not isinstance(props, dict) or not props:
        raise PolicyViolationError("Elicitation form requestedSchema must define non-empty properties")
    if len(props) > MAX_ELICITATION_PROPERTIES:
        raise PolicyViolationError(
            f"Elicitation form exceeds maximum {MAX_ELICITATION_PROPERTIES} properties"
        )

    sanitized_props: dict[str, dict[str, Any]] = {}
    for prop_name, prop_spec in props.items():
        if not isinstance(prop_name, str) or not prop_name.strip() or len(prop_name) > 64:
            raise PolicyViolationError("Invalid property name in elicitation schema")
        if not isinstance(prop_spec, dict):
            raise PolicyViolationError(f"Invalid property definition for {prop_name!r}")
        if prop_spec.get("format") == "password" or _contains_forbidden_secret_field(
            prop_name,
            prop_spec.get("title"),
            prop_spec.get("description"),
        ):
            raise PolicyViolationError(
                f"Credential or secret field {prop_name!r} is strictly prohibited in MCP Form elicitation"
            )
        p_type = prop_spec.get("type", "string")
        if p_type not in {"string", "number", "integer", "boolean", "array"}:
            raise PolicyViolationError(
                f"Unsupported MCP Form property type {p_type!r} for {prop_name!r}"
            )
        clean_spec: dict[str, Any] = {
            "type": p_type,
        }
        for opt in ("title", "description", "default", "enum", "minimum", "maximum", "minLength", "maxLength", "format", "items"):
            if opt in prop_spec:
                clean_spec[opt] = prop_spec[opt]
        sanitized_props[prop_name] = clean_spec

    required = schema.get("required") or []
    if not isinstance(required, list) or any(not isinstance(r, str) for r in required):
        raise PolicyViolationError("Elicitation schema 'required' must be a list of strings")
    return {
        "type": "object",
        "properties": sanitized_props,
        "required": [r for r in required if r in sanitized_props],
        "additionalProperties": False,
    }


def validate_elicitation_url(raw_url: str) -> str:
    """Validate an MCP URL-mode elicitation target without prefetching or opening it."""
    from urllib.parse import urlsplit

    candidate = str(raw_url or "").strip()
    if not candidate or len(candidate) > 1024 or any(ch.isspace() for ch in candidate):
        raise PolicyViolationError("Invalid elicitation URL")
    parsed = urlsplit(candidate)
    if parsed.scheme.lower() not in {"http", "https"}:
        raise PolicyViolationError("Elicitation URL must use http or https")
    if parsed.username or parsed.password or not parsed.netloc:
        raise PolicyViolationError("Elicitation URL must not contain userinfo and needs a host")
    if contains_secret_like_material(candidate):
        raise PolicyViolationError("Elicitation URL contains secret-like material")
    return parsed.geturl()


class McpToolPolicy(BaseModel):
    """Per-tool enable/approval policy override."""

    model_config = ConfigDict(extra="forbid")

    enabled: bool = True
    mode: Literal["read_only", "approval_gated"] = "approval_gated"


class McpServerConfig(BaseModel):
    """Persisted non-secret definition for an external MCP server."""

    model_config = ConfigDict(extra="forbid")

    server_id: str
    name: str
    transport: Literal["stdio", "http"] = "stdio"
    enabled: bool = True
    command: str = ""
    args: list[str] = Field(default_factory=list)
    env_keys: list[str] = Field(default_factory=list)
    url: str = ""
    default_mode: Literal["read_only", "approval_gated"] = "approval_gated"
    tool_policies: dict[str, McpToolPolicy] = Field(default_factory=dict)
    timeout_seconds: float = Field(default=30.0, ge=2.0, le=120.0)
    max_response_bytes: int = Field(default=64 * 1024, ge=1024, le=256 * 1024)
    notes: str = ""

    @field_validator("server_id")
    @classmethod
    def _validate_id(cls, value: str) -> str:
        return validate_mcp_server_id(value)

    @field_validator("name")
    @classmethod
    def _validate_name(cls, value: str) -> str:
        cleaned = str(value or "").strip()
        if not cleaned or len(cleaned) > 80:
            raise ValueError("Server name must be 1..80 characters")
        return cleaned

    @field_validator("env_keys")
    @classmethod
    def _validate_env_keys(cls, value: list[str]) -> list[str]:
        out: list[str] = []
        for item in value:
            key = str(item or "").strip()
            if not ENV_VAR_NAME_RE.fullmatch(key):
                raise ValueError(f"Invalid env var allowlist name: {item!r}")
            if key not in out:
                out.append(key)
        return out

    @field_validator("notes")
    @classmethod
    def _validate_notes(cls, value: str) -> str:
        cleaned = str(value or "").strip()
        if len(cleaned) > 300:
            raise ValueError("notes exceed 300 characters")
        return cleaned

    @model_validator(mode="after")
    def _validate_transport_and_secrets(self) -> McpServerConfig:
        if self.transport == "stdio":
            cmd, clean_args = validate_mcp_stdio_command(self.command, self.args)
            self.command = cmd
            self.args = clean_args
            self.url = ""
        else:
            self.url = validate_mcp_http_url(self.url)
            self.command = ""
            self.args = []

        for text in (self.name, self.command, *self.args, self.url, self.notes):
            if text and contains_secret_like_material(text):
                raise ValueError("Secret-like tokens must be stored in OS keyring, not MCP config")
        return self


class McpDiscoveredTool(BaseModel):
    """Metadata for a discovered external MCP tool and its effective safety mode."""

    model_config = ConfigDict(extra="forbid")

    server_id: str
    name: str
    description: str = ""
    input_schema: dict[str, Any] = Field(default_factory=dict)
    enabled: bool = True
    effective_mode: Literal["read_only", "approval_gated"] = "approval_gated"
    read_only_hint: bool | None = None
    destructive_hint: bool | None = None


class McpTaskRecord(BaseModel):
    """MCP 2026-07-28 Task state record."""

    model_config = ConfigDict(extra="forbid")

    task_id: str
    server_id: str
    tool_name: str
    status: Literal["working", "input_required", "completed", "failed", "cancelled"]
    status_message: str | None = None
    created_at: str
    last_updated_at: str
    ttl_ms: int | None = None
    poll_interval_ms: int | None = None
    result: dict[str, Any] | None = None
    error: str | None = None


class McpElicitationRequest(BaseModel):
    """MCP 2026-07-28 Form/URL elicitation prompt waiting for or resolved by user."""

    model_config = ConfigDict(extra="forbid")

    elicitation_id: str
    server_id: str
    task_id: str | None = None
    mode: Literal["form", "url"]
    message: str
    requested_schema: dict[str, Any] | None = None
    url: str | None = None
    status: Literal["pending", "accepted", "declined", "cancelled", "expired"] = "pending"
    created_at: str
    response_action: Literal["accept", "decline", "cancel"] | None = None
    url_consent_granted: bool = False


class McpServerStatus(BaseModel):
    """Runtime status snapshot for one configured external MCP server (zero secrets)."""

    model_config = ConfigDict(extra="forbid")

    server_id: str
    name: str
    transport: Literal["stdio", "http"]
    enabled: bool
    status: Literal["live", "unavailable", "disabled"]
    last_error: str | None = None
    command: str = ""
    args: list[str] = Field(default_factory=list)
    env_keys: list[str] = Field(default_factory=list)
    url: str = ""
    default_mode: Literal["read_only", "approval_gated"] = "approval_gated"
    timeout_seconds: float = 30.0
    max_response_bytes: int = 64 * 1024
    notes: str = ""
    token_configured: bool = False
    protocol_version: str | None = None
    tasks_supported: bool = False
    elicitation_supported: bool = False
    tools: list[McpDiscoveredTool] = Field(default_factory=list)
