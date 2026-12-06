"""External MCP stdio and Streamable HTTP transports wrapping official mcp ClientSession."""

from __future__ import annotations

import os
from collections.abc import Awaitable, Callable
from contextlib import AsyncExitStack
from typing import Any, Protocol

import httpx
import mcp.types as mcp_types
from mcp import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client
from mcp.client.streamable_http import streamable_http_client
from pydantic import TypeAdapter

from bridge.audit import redact_text
from bridge.mcp_host.models import McpServerConfig
from bridge.orchestrator.secrets import get_secret, mcp_token_secret_name
from bridge.policy import PolicyViolationError
from bridge.version import get_version

_SAFE_BASE_ENV_KEYS = (
    "PATH",
    "HOME",
    "LANG",
    "LC_ALL",
    "LC_CTYPE",
    "TERM",
    "TMP",
    "TEMP",
    "TMPDIR",
    "SYSTEMROOT",
    "USERPROFILE",
)
_BLOCKED_CHILD_ENV_KEYS = frozenset(
    {
        "BRIDGE_DESKTOP_TOKEN",
        "GEMINI_API_KEY",
        "GOOGLE_API_KEY",
        "TEMU_BORG_API_KEY",
        "TIM_EMAIL_IMAP_PASSWORD",
        "TIM_EMAIL_GMAIL_OAUTH_TOKEN",
        "TIM_PEER_SYNC_TOKEN",
    }
)


class ExternalMcpSession(Protocol):
    """Protocol implemented by live MCP sessions and offline mock test transports."""

    protocol_version: str | None
    tasks_supported: bool
    elicitation_supported: bool

    async def connect(self) -> None: ...

    async def close(self) -> None: ...

    async def list_tools(self) -> list[dict[str, Any]]: ...

    async def call_tool(
        self, name: str, arguments: dict[str, Any], *, meta: dict[str, Any] | None = None
    ) -> dict[str, Any]: ...

    async def get_task(self, task_id: str) -> dict[str, Any]: ...

    async def get_task_payload(self, task_id: str) -> dict[str, Any]: ...

    async def update_task(self, task_id: str, payload: dict[str, Any]) -> dict[str, Any]: ...

    async def cancel_task(self, task_id: str) -> dict[str, Any]: ...


ElicitationCallback = Callable[
    [str, dict[str, Any]],
    Awaitable[dict[str, Any]],
]


def build_isolated_stdio_env(config: McpServerConfig) -> dict[str, str]:
    """Construct minimal isolated environment for an external stdio MCP subprocess."""
    env: dict[str, str] = {}
    for base_key in _SAFE_BASE_ENV_KEYS:
        val = os.environ.get(base_key)
        if val is not None:
            env[base_key] = val
    for extra_key in config.env_keys:
        if extra_key in _BLOCKED_CHILD_ENV_KEYS or extra_key.startswith("mcp_token_"):
            continue
        val = os.environ.get(extra_key)
        if val is not None:
            env[extra_key] = val
    return env


def _build_http_headers(config: McpServerConfig) -> dict[str, str]:
    headers: dict[str, str] = {"User-Agent": f"tim-personal-assistant/{get_version()}"}
    secret_name = mcp_token_secret_name(config.server_id)
    token, _source = get_secret(secret_name)
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return headers


def _normalize_call_result(raw_result: Any) -> dict[str, Any]:
    if hasattr(raw_result, "model_dump"):
        dumped = raw_result.model_dump(by_alias=True, exclude_none=True)
    elif isinstance(raw_result, dict):
        dumped = dict(raw_result)
    else:
        dumped = {"value": str(raw_result)}

    if isinstance(dumped.get("task"), dict):
        return {"kind": "task", "task": dumped["task"]}
    return {
        "kind": "result",
        "content": dumped.get("content", []),
        "structuredContent": dumped.get("structuredContent"),
        "isError": bool(dumped.get("isError", False)),
    }


class LiveMcpSession:
    """Lifecycle-managed official mcp ClientSession over stdio or Streamable HTTP."""

    def __init__(
        self,
        config: McpServerConfig,
        *,
        on_elicitation: ElicitationCallback,
    ) -> None:
        self._config = config
        self._on_elicitation = on_elicitation
        self._stack: AsyncExitStack | None = None
        self._session: ClientSession | None = None
        self.protocol_version: str | None = None
        self.tasks_supported: bool = False
        self.elicitation_supported: bool = True

    async def _sdk_elicitation_callback(
        self,
        _context: Any,
        params: mcp_types.ElicitRequestFormParams | mcp_types.ElicitRequestURLParams,
    ) -> mcp_types.ElicitResult:
        mode = getattr(params, "mode", "form")
        raw_schema = (
            getattr(params, "requestedSchema", None) if mode == "form" else None
        )
        related_task = None
        meta = getattr(params, "meta", None) or getattr(params, "_meta", None)
        if isinstance(meta, dict):
            related = meta.get("io.modelcontextprotocol/related-task")
            if isinstance(related, dict) and isinstance(related.get("taskId"), str):
                related_task = related["taskId"]
        decision = await self._on_elicitation(
            self._config.server_id,
            {
                "mode": mode,
                "message": str(getattr(params, "message", "")),
                "requested_schema": raw_schema,
                "url": getattr(params, "url", None) if mode == "url" else None,
                "task_id": related_task,
            },
        )
        action = str(decision.get("action", "cancel"))
        if action not in {"accept", "decline", "cancel"}:
            action = "cancel"
        content = decision.get("content") if action == "accept" else None
        return mcp_types.ElicitResult(action=action, content=content)  # type: ignore[arg-type]

    async def connect(self) -> None:
        if self._session is not None:
            return
        stack = AsyncExitStack()
        try:
            if self._config.transport == "stdio":
                devnull_fh = stack.enter_context(open(os.devnull, "w", encoding="utf-8"))
                params = StdioServerParameters(
                    command=self._config.command,
                    args=list(self._config.args),
                    env=build_isolated_stdio_env(self._config),
                )
                read_stream, write_stream = await stack.enter_async_context(
                    stdio_client(params, errlog=devnull_fh)
                )
            else:
                http_client = httpx.AsyncClient(
                    headers=_build_http_headers(self._config),
                    follow_redirects=False,
                    verify=True,
                    timeout=httpx.Timeout(self._config.timeout_seconds),
                )
                await stack.enter_async_context(http_client)
                read_stream, write_stream, _get_sid = await stack.enter_async_context(
                    streamable_http_client(
                        self._config.url,
                        http_client=http_client,
                        terminate_on_close=True,
                    )
                )

            session = await stack.enter_async_context(
                ClientSession(
                    read_stream,
                    write_stream,
                    read_timeout_seconds=self._config.timeout_seconds,
                    elicitation_callback=self._sdk_elicitation_callback,
                    client_info=mcp_types.Implementation(
                        name="tim-personal-assistant",
                        version=get_version(),
                    ),
                )
            )
            init_res = await session.initialize()
            self.protocol_version = str(getattr(init_res, "protocolVersion", "") or "") or None
            caps = getattr(init_res, "capabilities", None)
            self.tasks_supported = bool(caps and getattr(caps, "tasks", None) is not None)
            self._session = session
            self._stack = stack
        except Exception as exc:
            await stack.aclose()
            raise PolicyViolationError(
                f"Failed to connect to MCP server '{self._config.server_id}': "
                f"{redact_text(str(exc))}"
            ) from exc

    async def close(self) -> None:
        stack = self._stack
        self._session = None
        self._stack = None
        if stack is not None:
            try:
                await stack.aclose()
            except Exception:
                pass

    def _require_session(self) -> ClientSession:
        if self._session is None:
            raise PolicyViolationError(
                f"MCP server '{self._config.server_id}' is not connected"
            )
        return self._session

    async def list_tools(self) -> list[dict[str, Any]]:
        session = self._require_session()
        res = await session.list_tools()
        tools_out: list[dict[str, Any]] = []
        for tool in getattr(res, "tools", []) or []:
            if hasattr(tool, "model_dump"):
                tools_out.append(tool.model_dump(by_alias=True, exclude_none=True))
            elif isinstance(tool, dict):
                tools_out.append(dict(tool))
        return tools_out

    async def call_tool(
        self, name: str, arguments: dict[str, Any], *, meta: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        session = self._require_session()
        if meta and isinstance(meta.get("ttl"), int) and self.tasks_supported:
            req = mcp_types.ClientRequest(
                mcp_types.CallToolRequest(
                    params=mcp_types.CallToolRequestParams(
                        name=name,
                        arguments=arguments,
                        task=mcp_types.TaskMetadata(ttl=int(meta["ttl"])),
                    )
                )
            )
            raw = await session.send_request(
                req,
                TypeAdapter(mcp_types.CreateTaskResult | mcp_types.CallToolResult),
            )
            return _normalize_call_result(raw)

        raw = await session.call_tool(
            name,
            arguments=arguments,
            read_timeout_seconds=self._config.timeout_seconds,
            allow_input_required=True,
        )
        return _normalize_call_result(raw)

    async def get_task(self, task_id: str) -> dict[str, Any]:
        session = self._require_session()
        req = mcp_types.ClientRequest(
            mcp_types.GetTaskRequest(
                params=mcp_types.GetTaskRequestParams(taskId=task_id)
            )
        )
        res = await session.send_request(req, mcp_types.GetTaskResult)
        return res.model_dump(by_alias=True, exclude_none=True)

    async def get_task_payload(self, task_id: str) -> dict[str, Any]:
        session = self._require_session()
        req = mcp_types.ClientRequest(
            mcp_types.GetTaskPayloadRequest(
                params=mcp_types.GetTaskPayloadRequestParams(taskId=task_id)
            )
        )
        res = await session.send_request(req, mcp_types.GetTaskPayloadResult)
        return res.model_dump(by_alias=True, exclude_none=True)

    async def update_task(self, task_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        session = self._require_session()
        req = mcp_types.Request(
            method="tasks/update",
            params={"taskId": task_id, **payload},
        )
        res = await session.send_request(req, mcp_types.Result)
        if hasattr(res, "model_dump"):
            return res.model_dump(by_alias=True, exclude_none=True)
        return dict(res) if isinstance(res, dict) else {"taskId": task_id, "updated": True}

    async def cancel_task(self, task_id: str) -> dict[str, Any]:
        session = self._require_session()
        req = mcp_types.ClientRequest(
            mcp_types.CancelTaskRequest(
                params=mcp_types.CancelTaskRequestParams(taskId=task_id)
            )
        )
        res = await session.send_request(req, mcp_types.CancelTaskResult)
        return res.model_dump(by_alias=True, exclude_none=True)
