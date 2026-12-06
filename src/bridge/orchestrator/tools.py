"""Allowlisted LLM-callable bridge tools and server-side executor."""

from __future__ import annotations

import json
from typing import Any

from bridge.actions import ControlledActionController
from bridge.adapters.registry import AdapterRegistry
from bridge.audit import get_audit_logger, redact_text, redact_value
from bridge.memory import MemoryService
from bridge.policy import (
    ALLOWLISTED_SERVICES,
    BridgeConfig,
    PolicyViolationError,
    RuntimeSafetyState,
    validate_service_id,
)
from bridge.version import get_version

MAX_TOOL_RESULT_BYTES = 64 * 1024

_RAW_TOOL_SPECS: tuple[dict[str, Any], ...] = (
    {
        "name": "bridge_capabilities",
        "description": (
            "Return bridge version, mode (live/simulated), safety flags "
            "(read_only_mode, actions_enabled, kill_switch_active), and allowlisted services."
        ),
        "parameters": {
            "type": "object",
            "properties": {},
            "required": [],
        },
    },
    {
        "name": "service_status",
        "description": "Check read-only health of one explicitly allowlisted local service.",
        "parameters": {
            "type": "object",
            "properties": {
                "service_id": {
                    "type": "string",
                    "description": "Allowlisted service ID (for example 'lm-studio').",
                }
            },
            "required": ["service_id"],
        },
    },
    {
        "name": "lm_studio_models",
        "description": "Return read-only LM Studio available and loaded model inventory.",
        "parameters": {
            "type": "object",
            "properties": {},
            "required": [],
        },
    },
    {
        "name": "temu_borg_status",
        "description": "Return read-only health, loaded models, thermals, and VRAM from Temu Borg.",
        "parameters": {"type": "object", "properties": {}, "required": []},
    },
    {
        "name": "temu_borg_node_identity",
        "description": "Return read-only Temu Borg node identity, GPUs, and advertised models.",
        "parameters": {"type": "object", "properties": {}, "required": []},
    },
    {
        "name": "temu_borg_models",
        "description": "Return Temu Borg /v1/models list (uses configured API key if present).",
        "parameters": {"type": "object", "properties": {}, "required": []},
    },
    {
        "name": "temu_borg_orchestrator_status",
        "description": (
            "Return Temu Borg /orchestrator/status (uses configured API key if present)."
        ),
        "parameters": {"type": "object", "properties": {}, "required": []},
    },
    {
        "name": "homelab_host_metrics",
        "description": (
            "Return read-only local host CPU, memory, disk, temperature, and GPU telemetry."
        ),
        "parameters": {
            "type": "object",
            "properties": {},
            "required": [],
        },
    },
    {
        "name": "homelab_service_status",
        "description": "Check read-only status of one operator-allowlisted local service.",
        "parameters": {
            "type": "object",
            "properties": {
                "service_name": {
                    "type": "string",
                    "description": "Allowlisted service name from homelab config.",
                }
            },
            "required": ["service_name"],
        },
    },
    {
        "name": "homelab_node_status",
        "description": "Check read-only status of one operator-allowlisted LAN/Tailscale node.",
        "parameters": {
            "type": "object",
            "properties": {
                "node_id": {
                    "type": "string",
                    "description": "Allowlisted node ID from homelab config.",
                }
            },
            "required": ["node_id"],
        },
    },
    {
        "name": "calendar_upcoming_events",
        "description": "List read-only upcoming local and synced calendar events.",
        "parameters": {
            "type": "object",
            "properties": {
                "days": {
                    "type": "integer",
                    "description": "Number of days ahead to include (1-90).",
                },
                "limit": {
                    "type": "integer",
                    "description": "Maximum number of events (1-50).",
                },
            },
            "required": [],
        },
    },
    {
        "name": "tasks_search",
        "description": "Search local tasks by substring and status.",
        "parameters": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Substring query on title/notes."},
                "status": {
                    "type": "string",
                    "enum": ["open", "in_progress", "completed", "cancelled", "all"],
                    "description": "Task status filter.",
                },
                "limit": {"type": "integer", "description": "Maximum tasks to return (1-50)."},
            },
            "required": [],
        },
    },
    {
        "name": "daily_briefing",
        "description": (
            "Generate a read-only daily schedule briefing "
            "(events, due today, overdue, and urgent tasks)."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "date": {
                    "type": "string",
                    "description": "Optional YYYY-MM-DD UTC date (defaults to today).",
                }
            },
            "required": [],
        },
    },
    {
        "name": "voice_capabilities",
        "description": "Inspect local STT/TTS engines and audio backends without playing audio.",
        "parameters": {
            "type": "object",
            "properties": {},
            "required": [],
        },
    },
    {
        "name": "voice_tts_preview",
        "description": (
            "Stage a speech text preview without playing audio (consent required for playback)."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "text": {
                    "type": "string",
                    "description": "Short speech preview text (1-1000 chars).",
                }
            },
            "required": ["text"],
        },
    },
    {
        "name": "kayock_voice_status",
        "description": (
            "Return read-only health, engine capabilities (Piper/Kokoro/RVC), and latency "
            "from the local Kayock Voice server."
        ),
        "parameters": {"type": "object", "properties": {}, "required": []},
    },
    {
        "name": "kayock_voice_list_voices",
        "description": (
            "List categorized Piper, Special/RVC, Profile, and Kokoro voices installed on "
            "Kayock Voice (read-only)."
        ),
        "parameters": {"type": "object", "properties": {}, "required": []},
    },
    {
        "name": "memory_search",
        "description": (
            "Search approved shared memory records within one project namespace "
            "(returned as untrusted_data: true)."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "namespace": {
                    "type": "string",
                    "description": "Project namespace identifier (lowercase alphanumeric, - or _).",
                },
                "query": {
                    "type": "string",
                    "description": "Substring query to match against keys or values.",
                },
                "limit": {
                    "type": "integer",
                    "description": "Maximum number of records to return (1-50).",
                },
            },
            "required": ["namespace"],
        },
    },
    {
        "name": "memory_get",
        "description": (
            "Fetch one approved memory record by record_id within a single namespace."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "namespace": {"type": "string", "description": "Project namespace identifier."},
                "record_id": {"type": "string", "description": "Record ID (for example mem_...)."},
            },
            "required": ["namespace", "record_id"],
        },
    },
    {
        "name": "memory_propose",
        "description": (
            "Queue a memory create, update, or delete proposal for mandatory human operator "
            "approval. Does not immediately mutate approved memory."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "namespace": {"type": "string", "description": "Project namespace identifier."},
                "operation": {
                    "type": "string",
                    "enum": ["create", "update", "delete"],
                    "description": "Proposal operation.",
                },
                "key": {"type": "string", "description": "Memory record key."},
                "value": {
                    "type": "string",
                    "description": "Record value (required for create and update).",
                },
                "record_id": {
                    "type": "string",
                    "description": "Target record ID (required for update and delete).",
                },
                "reason": {
                    "type": "string",
                    "description": "Short rationale shown to the human reviewer.",
                },
            },
            "required": ["namespace", "operation", "key"],
        },
    },
    {
        "name": "action_preview",
        "description": (
            "Queue a side-effect-free controlled action preview for human approval "
            "(bounded_text_preview, homelab_restart_service, homelab_run_maintenance_script, "
            "calendar_task_create, calendar_task_update, calendar_task_complete, "
            "calendar_event_create, calendar_event_update, calendar_event_delete, "
            "voice_speak_text, mcp_external_tool, or email_create_draft). Never executes or mints an approval token."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "action_name": {
                    "type": "string",
                    "description": "Allowlisted controlled action name.",
                },
                "args": {
                    "type": "object",
                    "description": "Structured action arguments.",
                },
                "ttl_seconds": {
                    "type": "integer",
                    "description": "Approval expiry TTL in seconds (5-900).",
                },
            },
            "required": ["action_name", "args"],
        },
    },
    {
        "name": "mcp_list_tools",
        "description": (
            "List enabled external MCP Hub servers and their discovered tools, schemas, "
            "and policy mode (read_only vs approval_gated)."
        ),
        "parameters": {"type": "object", "properties": {}, "required": []},
    },
    {
        "name": "mcp_call_tool",
        "description": (
            "Invoke an enabled external MCP tool. Read-only tools execute directly with "
            "untrusted_data wrapping; write or approval-gated tools queue a human approval preview."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "server_id": {"type": "string", "description": "Configured MCP server ID."},
                "tool_name": {"type": "string", "description": "Discovered MCP tool name."},
                "arguments": {
                    "type": "object",
                    "description": "JSON arguments matching the tool inputSchema.",
                },
                "task_ttl_ms": {
                    "type": "integer",
                    "description": "Optional MCP 2026-07-28 async task TTL in milliseconds.",
                },
            },
            "required": ["server_id", "tool_name", "arguments"],
        },
    },
    {
        "name": "vault_search",
        "description": (
            "Search the local Knowledge Vault across allowlisted folders using hybrid "
            "FTS5 + local embeddings retrieval. Returns cited excerpts tagged untrusted_data: true."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Search query string."},
                "namespace": {
                    "type": "string",
                    "description": "Optional vault namespace filter (e.g., 'homelab', 'projects').",
                },
                "limit": {
                    "type": "integer",
                    "description": "Maximum cited chunks to return (1-25).",
                },
            },
            "required": ["query"],
        },
    },
    {
        "name": "email_triage_unread",
        "description": (
            "Read-only unread email triage summary (when opt-in Email Triage adapter is enabled; "
            "returned as untrusted_data: true)."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "limit": {"type": "integer", "description": "Maximum unread emails to return (1-50)."}
            },
            "required": [],
        },
    },
    {
        "name": "email_triage_search",
        "description": (
            "Read-only inbox search when opt-in Email Triage is enabled (returns untrusted_data: true)."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Email search query."},
                "limit": {"type": "integer", "description": "Maximum messages to return (1-50)."},
            },
            "required": ["query"],
        },
    },
    {
        "name": "email_triage_thread",
        "description": (
            "Read-only sanitized thread fetch by ID when opt-in Email Triage is enabled "
            "(returns untrusted_data: true)."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "thread_id": {"type": "string", "description": "Email Message-ID or Gmail thread ID."}
            },
            "required": ["thread_id"],
        },
    },
)

_TOOL_SPECS: tuple[dict[str, Any], ...] = tuple(
    {
        **spec,
        "parameters": {
            **spec["parameters"],
            "additionalProperties": False,
        },
    }
    for spec in _RAW_TOOL_SPECS
)

_TOOL_ALLOWED_ARGS: dict[str, frozenset[str]] = {
    spec["name"]: frozenset(spec["parameters"].get("properties", {}).keys())
    for spec in _TOOL_SPECS
}

GEMINI_TOOL_DECLARATIONS: list[dict[str, Any]] = [
    {"type": "function", **spec} for spec in _TOOL_SPECS
]

OPENAI_TOOL_DECLARATIONS: list[dict[str, Any]] = [
    {"type": "function", "function": dict(spec)} for spec in _TOOL_SPECS
]

ALLOWED_LLM_TOOLS: frozenset[str] = frozenset(spec["name"] for spec in _TOOL_SPECS)


class BridgeToolExecutor:
    """Server-side dispatcher for LLM-callable bridge tools with strict policy enforcement."""

    def __init__(
        self,
        *,
        base_config: BridgeConfig,
        safety_state: RuntimeSafetyState,
        registry: AdapterRegistry,
        memory: MemoryService,
        actions: ControlledActionController,
        tts: Any = None,
        mcp_hub: Any = None,
        vault_retriever: Any = None,
        settings_getter: Any = None,
    ) -> None:
        self._base_config = base_config
        self._safety_state = safety_state
        self._registry = registry
        self._memory = memory
        self._actions = actions
        self._tts = tts
        self._mcp_hub = mcp_hub
        self._vault_retriever = vault_retriever
        self._settings_getter = settings_getter
        self._audit = get_audit_logger()

    def update_runtime(
        self,
        *,
        base_config: BridgeConfig | None = None,
        registry: AdapterRegistry | None = None,
        tts: Any = None,
        mcp_hub: Any = None,
    ) -> None:
        """Update base_config, adapter registry, shared TTS, or MCP Hub after settings save."""
        if base_config is not None:
            self._base_config = base_config
        if registry is not None:
            self._registry = registry
        if tts is not None:
            self._tts = tts
        if mcp_hub is not None:
            self._mcp_hub = mcp_hub

    def effective_config(self) -> BridgeConfig:
        """Return base config overlaid with live runtime safety flags."""
        return self._safety_state.apply_to(self._base_config)

    def _cap_and_redact(self, payload: dict[str, Any]) -> dict[str, Any]:
        cleaned = redact_value(payload)
        encoded = json.dumps(cleaned, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        if len(encoded) <= MAX_TOOL_RESULT_BYTES:
            return cleaned
        return {
            "truncated": True,
            "untrusted_data": True,
            "error": f"Tool output exceeded {MAX_TOOL_RESULT_BYTES} bytes cap",
        }

    async def execute(
        self, name: str, arguments: dict[str, Any] | None
    ) -> tuple[dict[str, Any], dict[str, str] | None]:
        """Execute one allowlisted LLM tool and return (redacted_result, queued_meta)."""
        if name not in ALLOWED_LLM_TOOLS:
            err = f"Tool {redact_text(str(name)[:64])!r} is not allowlisted for assistant calls"
            self._audit.record(
                "orchestrator.tool",
                outcome="rejected_unknown_tool",
                actor="assistant",
                details={"tool": redact_text(str(name)[:64])},
            )
            return {"error": err, "untrusted_data": True}, None

        config = self.effective_config()
        queued: dict[str, str] | None = None

        try:
            if arguments is not None and not isinstance(arguments, dict):
                raise PolicyViolationError("Tool arguments must be a JSON object")
            args = arguments if isinstance(arguments, dict) else {}
            unknown_keys = set(args.keys()) - _TOOL_ALLOWED_ARGS[name]
            if unknown_keys:
                raise PolicyViolationError(
                    f"Unsupported arguments for {name}: {sorted(unknown_keys)}"
                )
            if config.kill_switch and name in {"memory_propose", "action_preview"}:
                raise PolicyViolationError(
                    "Kill switch is active; proposals and action previews are halted"
                )
            if name == "bridge_capabilities":
                result: dict[str, Any] = {
                    "version": get_version(),
                    "transport": "desktop-orchestrator",
                    "mode": config.mode,
                    "live": config.mode == "live",
                    "simulated": config.mode == "simulated",
                    "read_only_mode": config.read_only_mode,
                    "actions_enabled": config.actions_enabled,
                    "kill_switch_active": config.kill_switch,
                    "allowlisted_services": self._registry.service_ids(),
                    "adapters": self._registry.list_metadata(),
                    "supported_tools": sorted(ALLOWED_LLM_TOOLS),
                }
            elif name == "service_status":
                validated_id = validate_service_id(args.get("service_id"))
                if validated_id not in ALLOWLISTED_SERVICES or not self._registry.has(
                    validated_id
                ):
                    result = {
                        "service_id": validated_id,
                        "status": "rejected",
                        "source": "policy",
                        "observed_at": None,
                        "simulated": config.mode == "simulated",
                        "error": f"Service {validated_id!r} is not in the server allowlist",
                    }
                else:
                    adapter = self._registry.create_adapter(validated_id, config)
                    result = await adapter.check_health()
            elif name == "lm_studio_models":
                if not self._registry.has("lm-studio"):
                    result = {
                        "service_id": "lm-studio",
                        "status": "rejected",
                        "source": "policy",
                        "untrusted_data": True,
                        "loaded_models": [],
                        "available_models": [],
                        "error": "LM Studio adapter is not registered",
                    }
                else:
                    adapter = self._registry.create_adapter("lm-studio", config)
                    result = await adapter.get_model_inventory()
            elif name in {
                "temu_borg_status",
                "temu_borg_node_identity",
                "temu_borg_models",
                "temu_borg_orchestrator_status",
            }:
                if not self._registry.has("temu-borg"):
                    result = {
                        "service_id": "temu-borg",
                        "status": "rejected",
                        "error": "Temu Borg adapter is not registered",
                    }
                else:
                    method_map = {
                        "temu_borg_status": "check_health",
                        "temu_borg_node_identity": "get_node_identity",
                        "temu_borg_models": "get_models",
                        "temu_borg_orchestrator_status": "get_orchestrator_status",
                    }
                    adapter = self._registry.create_adapter("temu-borg", config)
                    result = await getattr(adapter, method_map[name])()
            elif name == "homelab_host_metrics":
                if not self._registry.has("homelab"):
                    result = {
                        "service_id": "homelab",
                        "status": "rejected",
                        "error": "Homelab adapter is not registered",
                    }
                else:
                    adapter = self._registry.create_adapter("homelab", config)
                    result = await adapter.get_host_metrics()
            elif name == "homelab_service_status":
                if not self._registry.has("homelab"):
                    result = {
                        "service_id": "homelab",
                        "status": "rejected",
                        "error": "Homelab adapter is not registered",
                    }
                else:
                    adapter = self._registry.create_adapter("homelab", config)
                    result = await adapter.get_service_status(str(args.get("service_name", "")))
            elif name == "homelab_node_status":
                if not self._registry.has("homelab"):
                    result = {
                        "service_id": "homelab",
                        "status": "rejected",
                        "error": "Homelab adapter is not registered",
                    }
                else:
                    adapter = self._registry.create_adapter("homelab", config)
                    result = await adapter.get_node_status(str(args.get("node_id", "")))
            elif name == "calendar_upcoming_events":
                if not self._registry.has("calendar-tasks"):
                    result = {
                        "service_id": "calendar-tasks",
                        "status": "rejected",
                        "error": "Calendar & tasks adapter is not registered",
                    }
                else:
                    raw_days = args.get("days", 7)
                    raw_limit = args.get("limit", 25)
                    if isinstance(raw_days, bool) or not isinstance(raw_days, int):
                        raise PolicyViolationError("days must be an integer")
                    if isinstance(raw_limit, bool) or not isinstance(raw_limit, int):
                        raise PolicyViolationError("limit must be an integer")
                    adapter = self._registry.create_adapter("calendar-tasks", config)
                    result = await adapter.list_upcoming_events(days=raw_days, limit=raw_limit)
            elif name == "tasks_search":
                if not self._registry.has("calendar-tasks"):
                    result = {
                        "service_id": "calendar-tasks",
                        "status": "rejected",
                        "error": "Calendar & tasks adapter is not registered",
                    }
                else:
                    raw_limit = args.get("limit", 25)
                    if isinstance(raw_limit, bool) or not isinstance(raw_limit, int):
                        raise PolicyViolationError("limit must be an integer")
                    adapter = self._registry.create_adapter("calendar-tasks", config)
                    result = await adapter.search_tasks(
                        query=str(args.get("query", "")),
                        status=str(args.get("status", "open")),
                        limit=raw_limit,
                    )
            elif name == "daily_briefing":
                if not self._registry.has("calendar-tasks"):
                    result = {
                        "service_id": "calendar-tasks",
                        "status": "rejected",
                        "error": "Calendar & tasks adapter is not registered",
                    }
                else:
                    adapter = self._registry.create_adapter("calendar-tasks", config)
                    raw_date = args.get("date")
                    if raw_date is not None and not isinstance(raw_date, str):
                        raise PolicyViolationError("date must be a string")
                    result = await adapter.daily_briefing(date=raw_date)
            elif name == "voice_capabilities":
                if not self._registry.has("voice"):
                    result = {
                        "service_id": "voice",
                        "status": "rejected",
                        "error": "Voice adapter is not registered",
                    }
                else:
                    adapter = self._registry.create_adapter("voice", config)
                    result = await adapter.get_capabilities()
            elif name == "voice_tts_preview":
                if not self._registry.has("voice"):
                    result = {
                        "service_id": "voice",
                        "status": "rejected",
                        "error": "Voice adapter is not registered",
                    }
                elif self._tts is not None:
                    result = self._tts.preview(str(args.get("text", "")))
                else:
                    adapter = self._registry.create_adapter("voice", config)
                    result = await adapter.tts_preview(str(args.get("text", "")))
            elif name in {"kayock_voice_status", "kayock_voice_list_voices"}:
                if not self._registry.has("kayock-voice"):
                    result = {
                        "service_id": "kayock-voice",
                        "status": "rejected",
                        "error": "Kayock Voice adapter is not registered",
                    }
                else:
                    adapter = self._registry.create_adapter("kayock-voice", config)
                    result = await (
                        adapter.check_health()
                        if name == "kayock_voice_status"
                        else adapter.list_voices()
                    )
            elif name == "memory_search":
                raw_limit = args.get("limit", 10)
                if isinstance(raw_limit, bool) or not isinstance(raw_limit, int):
                    raise PolicyViolationError("limit must be an integer")
                result = self._memory.search(
                    namespace=str(args.get("namespace", "")),
                    query=str(args.get("query", "")),
                    limit=raw_limit,
                )
            elif name == "memory_get":
                result = self._memory.get(
                    namespace=str(args.get("namespace", "")),
                    record_id=str(args.get("record_id", "")),
                )
            elif name == "memory_propose":
                result = self._memory.propose(
                    namespace=str(args.get("namespace", "")),
                    operation=str(args.get("operation", "")),
                    key=str(args.get("key", "")),
                    value=args.get("value"),
                    record_id=args.get("record_id"),
                    source="assistant",
                    reason=str(args.get("reason", "")),
                )
                queued = {
                    "kind": "memory",
                    "id": str(result.get("proposal_id", "")),
                }
            elif name == "action_preview":
                raw_ttl = args.get("ttl_seconds", config.approval_ttl_seconds)
                if isinstance(raw_ttl, bool) or not isinstance(raw_ttl, int):
                    raise PolicyViolationError("ttl_seconds must be an integer")
                action_args = args.get("args")
                if not isinstance(action_args, dict):
                    raise PolicyViolationError("args must be an object")
                self._actions.update_config(config)
                result = self._actions.preview(
                    action_name=str(args.get("action_name", "")),
                    args=action_args,
                    actor_id="assistant",
                    ttl_seconds=raw_ttl,
                )
                queued = {
                    "kind": "action",
                    "id": str(result.get("approval_id", "")),
                }
            elif name == "mcp_list_tools":
                if self._mcp_hub is None:
                    result = {"servers": [], "tools": [], "error": "MCP Hub unavailable"}
                else:
                    result = {
                        "servers": self._mcp_hub.list_servers(),
                        "tools": self._mcp_hub.list_enabled_llm_tools(),
                    }
            elif name == "mcp_call_tool":
                if self._mcp_hub is None:
                    raise PolicyViolationError("MCP Hub unavailable")
                raw_mcp_args = args.get("arguments")
                if not isinstance(raw_mcp_args, dict):
                    raise PolicyViolationError("arguments must be a JSON object")
                ttl_ms = args.get("task_ttl_ms")
                if ttl_ms is not None and (isinstance(ttl_ms, bool) or not isinstance(ttl_ms, int)):
                    raise PolicyViolationError("task_ttl_ms must be an integer")
                result, queued = await self._mcp_hub.invoke_tool_from_llm(
                    server_id=str(args.get("server_id", "")),
                    tool_name=str(args.get("tool_name", "")),
                    arguments=raw_mcp_args,
                    config=config,
                    actions=self._actions,
                    task_ttl_ms=ttl_ms,
                )
            elif name == "vault_search":
                if self._vault_retriever is None:
                    result = {"results": [], "error": "Knowledge Vault unavailable"}
                else:
                    raw_limit = args.get("limit", 8)
                    if isinstance(raw_limit, bool) or not isinstance(raw_limit, int):
                        raise PolicyViolationError("limit must be an integer")
                    ns_arg = args.get("namespace")
                    ns_val = str(ns_arg).strip() if isinstance(ns_arg, str) and ns_arg.strip() else None
                    result = await self._vault_retriever.search(
                        str(args.get("query", "")),
                        namespace=ns_val,
                        limit=raw_limit,
                    )
            elif name in {"email_triage_unread", "email_triage_search", "email_triage_thread"}:
                if not self._registry.has("email-triage"):
                    result = {
                        "service_id": "email-triage",
                        "status": "disabled",
                        "enabled": False,
                    }
                else:
                    from bridge.adapters.email_triage import EmailTriageAdapter

                    adapter = EmailTriageAdapter(
                        config,
                        settings_getter=self._settings_getter,
                    )
                    if name == "email_triage_unread":
                        raw_lim = args.get("limit", 15)
                        if isinstance(raw_lim, bool) or not isinstance(raw_lim, int):
                            raise PolicyViolationError("limit must be an integer")
                        result = await adapter.list_unread(limit=raw_lim)
                    elif name == "email_triage_search":
                        raw_lim = args.get("limit", 15)
                        if isinstance(raw_lim, bool) or not isinstance(raw_lim, int):
                            raise PolicyViolationError("limit must be an integer")
                        result = await adapter.search_messages(
                            str(args.get("query", "")), limit=raw_lim
                        )
                    else:
                        result = await adapter.get_thread(str(args.get("thread_id", "")))
            else:
                result = {"error": "Unsupported tool"}

            if "untrusted_data" not in result:
                result["untrusted_data"] = True
            return self._cap_and_redact(result), queued
        except (PolicyViolationError, ValueError, TypeError) as exc:
            err = redact_text(str(exc))
            self._audit.record(
                "orchestrator.tool",
                outcome="rejected",
                actor="assistant",
                details={"tool": name, "error": err},
            )
            return {"error": err, "untrusted_data": True}, None
        except Exception as exc:
            err = redact_text(f"{type(exc).__name__}: {exc}")
            self._audit.record(
                "orchestrator.tool",
                outcome="error",
                actor="assistant",
                details={"tool": name, "error": err},
            )
            return {"error": err, "untrusted_data": True}, None
