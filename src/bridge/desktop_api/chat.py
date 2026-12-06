"""Chat streaming, stop, model inventory, and persistent thread routes."""

from __future__ import annotations

import asyncio
import inspect
import logging
import time
from collections.abc import AsyncIterator
from typing import Any

from starlette.requests import Request
from starlette.responses import Response, StreamingResponse
from starlette.routing import Route

from bridge.attachments import MAX_ATTACHMENTS_PER_TURN
from bridge.audit import redact_text
from bridge.desktop_api.common import (
    DesktopBridgeContext,
    _json_response,
    _read_bounded_json,
    _sse_frame,
)
from bridge.policy import PolicyViolationError

_LOG = logging.getLogger(__name__)


def build_chat_routes(ctx: DesktopBridgeContext, audit: Any) -> list[Route]:
    """Build Starlette routes for model discovery, chat streaming, and thread persistence."""

    async def models(_request: Request) -> Response:
        return _json_response(await ctx.router.list_models())

    async def list_or_search_threads(request: Request) -> Response:
        q = request.query_params.get("q", "").strip()
        pinned_only = request.query_params.get("pinned_only", "").strip().lower() in {
            "1",
            "true",
            "yes",
        }
        raw_limit = request.query_params.get("limit", "50").strip()
        try:
            limit = int(raw_limit)
        except ValueError:
            return _json_response({"error": "limit must be an integer"}, status_code=400)
        if q:
            items = ctx.conversations.search_threads(q, limit=limit)
            if pinned_only:
                items = [item for item in items if item.get("pinned")]
        else:
            items = ctx.conversations.list_threads(limit=limit, pinned_only=pinned_only)
        return _json_response({"threads": items, "count": len(items), "query": q})

    async def create_thread_route(request: Request) -> Response:
        try:
            body = await _read_bounded_json(request)
        except PolicyViolationError as exc:
            return _json_response({"error": redact_text(str(exc))}, status_code=400)
        title = str(body.get("title", "New Chat"))
        provider = str(body.get("provider", ctx.settings.default_provider))
        model = str(body.get("model", ""))
        raw_tid = body.get("thread_id")
        if raw_tid is not None and not isinstance(raw_tid, str):
            return _json_response({"error": "thread_id must be a string"}, status_code=400)
        try:
            thread = ctx.conversations.create_thread(
                title=title,
                provider=provider,
                model=model,
                thread_id=raw_tid,
            )
            return _json_response(thread, status_code=201)
        except PolicyViolationError as exc:
            return _json_response({"error": redact_text(str(exc))}, status_code=400)

    async def get_thread_route(request: Request) -> Response:
        thread_id = str(request.path_params.get("thread_id", ""))
        try:
            thread = ctx.conversations.get_thread(thread_id)
        except PolicyViolationError as exc:
            return _json_response({"error": redact_text(str(exc))}, status_code=400)
        if thread is None:
            return _json_response({"error": "Thread not found"}, status_code=404)
        return _json_response(thread)

    async def update_thread_route(request: Request) -> Response:
        thread_id = str(request.path_params.get("thread_id", ""))
        try:
            body = await _read_bounded_json(request)
            if "title" not in body and "pinned" not in body:
                raise PolicyViolationError("Provide 'title' and/or 'pinned' to update")
            updated: dict[str, Any] | None = None
            if "title" in body:
                updated = ctx.conversations.rename_thread(thread_id, str(body["title"]))
            if "pinned" in body:
                updated = ctx.conversations.pin_thread(thread_id, body["pinned"])
            assert updated is not None
            return _json_response(updated)
        except PolicyViolationError as exc:
            msg = redact_text(str(exc))
            code = 404 if "not found" in msg.lower() else 400
            return _json_response({"error": msg}, status_code=code)

    async def delete_thread_route(request: Request) -> Response:
        thread_id = str(request.path_params.get("thread_id", ""))
        try:
            deleted = ctx.conversations.delete_thread(thread_id)
            return _json_response({"deleted": deleted, "thread_id": thread_id})
        except PolicyViolationError as exc:
            return _json_response({"error": redact_text(str(exc))}, status_code=400)

    async def export_thread_route(request: Request) -> Response:
        thread_id = str(request.path_params.get("thread_id", ""))
        fmt = request.query_params.get("format", "markdown").strip().lower()
        try:
            exported = ctx.conversations.export_thread(thread_id, fmt=fmt)
            return _json_response(exported)
        except PolicyViolationError as exc:
            msg = redact_text(str(exc))
            code = 404 if "not found" in msg.lower() else 400
            return _json_response({"error": msg}, status_code=code)

    async def chat_stream(request: Request) -> Response:
        import bridge.desktop_api as _pkg

        try:
            body = await _read_bounded_json(request)
        except PolicyViolationError as exc:
            return _json_response({"error": redact_text(str(exc))}, status_code=400)

        provider = str(body.get("provider", "gemini"))
        model = str(body.get("model", ""))
        message = body.get("message", "")
        session_id = body.get("session_id")
        raw_att_ids = body.get("attachment_ids")
        raw_routing_mode = body.get("routing_mode")
        routing_mode = (
            raw_routing_mode.strip()
            if isinstance(raw_routing_mode, str) and raw_routing_mode.strip()
            else None
        )
        raw_vault_ns = body.get("vault_namespace")
        vault_namespace = (
            raw_vault_ns.strip()
            if isinstance(raw_vault_ns, str) and raw_vault_ns.strip()
            else None
        )
        raw_req_id = body.get("request_id")
        req_key = (
            raw_req_id.strip()[:64]
            if isinstance(raw_req_id, str) and raw_req_id.strip()
            else f"srv_{time.monotonic_ns()}"
        )
        if session_id is not None and not isinstance(session_id, str):
            return _json_response({"error": "session_id must be a string"}, status_code=400)
        att_ids: list[str] = []
        if raw_att_ids is not None:
            if not isinstance(raw_att_ids, list) or len(raw_att_ids) > MAX_ATTACHMENTS_PER_TURN:
                return _json_response(
                    {
                        "error": (
                            f"attachment_ids must list at most {MAX_ATTACHMENTS_PER_TURN} IDs"
                        )
                    },
                    status_code=400,
                )
            for item in raw_att_ids:
                if not isinstance(item, str) or not item.strip():
                    return _json_response(
                        {"error": "Each attachment_id must be a non-empty string"},
                        status_code=400,
                    )
                att_ids.append(item.strip()[:64])
        if not isinstance(message, str) or (not message.strip() and not att_ids):
            return _json_response(
                {"error": "message must be a non-empty string"}, status_code=400
            )
        normalized_msg = message if message.strip() else "Please inspect the attached file(s)."

        attachment_metas: list[dict[str, Any]] = []
        if att_ids:
            try:
                for rec in ctx.attachments.resolve_many(att_ids):
                    attachment_metas.append(rec.to_meta_dict())
            except PolicyViolationError:
                attachment_metas = []

        cancel_loop = asyncio.get_running_loop()
        cancel_event = asyncio.Event()
        ctx.active_chat_cancels[req_key] = (cancel_loop, cancel_event)

        async def _event_gen() -> AsyncIterator[str]:
            keepalive_interval = _pkg.SSE_KEEPALIVE_INTERVAL_SECONDS
            stream_kwargs: dict[str, Any] = {
                "provider": provider,
                "model": model,
                "message": normalized_msg,
                "session_id": session_id,
                "attachment_ids": att_ids or None,
            }
            try:
                sig_params = inspect.signature(ctx.router.stream_chat).parameters
                if "routing_mode" in sig_params and routing_mode is not None:
                    stream_kwargs["routing_mode"] = routing_mode
                if "vault_namespace" in sig_params and vault_namespace is not None:
                    stream_kwargs["vault_namespace"] = vault_namespace
            except (TypeError, ValueError):
                pass
            stream = ctx.router.stream_chat(**stream_kwargs)

            async def _next_event() -> dict[str, Any]:
                return await stream.__anext__()

            active_thread_id: str | None = (
                session_id.strip() if isinstance(session_id, str) and session_id.strip() else None
            )
            routed_provider = provider
            routed_model = model
            user_persisted = False
            assistant_chunks: list[str] = []
            tool_map: dict[str, dict[str, Any]] = {}
            tool_order: list[str] = []
            warnings_list: list[str] = []
            stream_error: str | None = None
            was_stopped = False

            def _ensure_user_persisted() -> None:
                nonlocal user_persisted
                if user_persisted or not active_thread_id:
                    return
                try:
                    ctx.conversations.append_message(
                        thread_id=active_thread_id,
                        message_id=f"usr_{req_key}",
                        role="user",
                        content=normalized_msg,
                        provider=provider,
                        model=model,
                        attachments=attachment_metas or None,
                    )
                    user_persisted = True
                except Exception as exc:
                    _LOG.debug("Failed persisting user turn: %s", type(exc).__name__)

            next_task: asyncio.Task[dict[str, Any]] | None = None
            cancel_task: asyncio.Task[bool] = asyncio.create_task(cancel_event.wait())
            try:
                while True:
                    if next_task is None:
                        next_task = asyncio.create_task(_next_event())
                    done, _ = await asyncio.wait(
                        {next_task, cancel_task},
                        timeout=keepalive_interval,
                        return_when=asyncio.FIRST_COMPLETED,
                    )
                    if cancel_task in done:
                        was_stopped = True
                        yield _sse_frame("stopped", {"type": "stopped", "request_id": req_key})
                        break
                    if not done:
                        yield ": keepalive\n\n"
                        continue
                    try:
                        event = next_task.result()
                    except StopAsyncIteration:
                        next_task = None
                        break
                    next_task = None

                    if event.get("session_id") and active_thread_id is None:
                        active_thread_id = str(event["session_id"]).strip()
                    if active_thread_id and not user_persisted:
                        _ensure_user_persisted()

                    ev_type = str(event.get("type", "message"))
                    if ev_type == "session":
                        if event.get("provider"):
                            routed_provider = str(event["provider"])
                        if event.get("model"):
                            routed_model = str(event["model"])
                    if ev_type == "text_delta" and isinstance(event.get("text"), str):
                        assistant_chunks.append(event["text"])
                    elif ev_type == "tool_call" and event.get("call_id") and event.get("name"):
                        cid = str(event["call_id"])
                        if cid not in tool_map:
                            tool_order.append(cid)
                        tool_map[cid] = {
                            "call_id": cid,
                            "name": str(event["name"]),
                            "arguments": event.get("arguments") or {},
                        }
                    elif ev_type == "tool_result" and event.get("call_id"):
                        cid = str(event["call_id"])
                        entry = tool_map.setdefault(
                            cid,
                            {
                                "call_id": cid,
                                "name": str(event.get("name", "tool")),
                                "arguments": {},
                            },
                        )
                        if cid not in tool_order:
                            tool_order.append(cid)
                        entry["result"] = event.get("result")
                        entry["untrusted_data"] = event.get("untrusted_data")
                    elif ev_type == "warning" and event.get("warning"):
                        warnings_list.append(str(event["warning"]))
                    elif ev_type == "error":
                        stream_error = str(event.get("error") or "Unknown stream error")
                    elif ev_type == "stopped":
                        was_stopped = True

                    yield _sse_frame(ev_type, event)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                err = redact_text(f"Chat stream failed: {type(exc).__name__}: {exc}")
                stream_error = err
                audit.record(
                    "desktop_api.chat_stream",
                    outcome="error",
                    actor="operator",
                    details={"provider": provider, "error": err},
                )
                yield _sse_frame("error", {"type": "error", "error": err})
            finally:
                ctx.active_chat_cancels.pop(req_key, None)
                if active_thread_id:
                    _ensure_user_persisted()
                    assistant_text = "".join(assistant_chunks)
                    tools_list = [tool_map[cid] for cid in tool_order]
                    if (
                        assistant_text.strip()
                        or tools_list
                        or warnings_list
                        or stream_error
                        or was_stopped
                    ):
                        try:
                            ctx.conversations.append_message(
                                thread_id=active_thread_id,
                                message_id=req_key,
                                role="assistant",
                                content=assistant_text,
                                provider=routed_provider,
                                model=routed_model,
                                tools=tools_list,
                                warnings=warnings_list,
                                error=stream_error,
                                stopped=was_stopped,
                            )
                        except Exception as exc:
                            _LOG.debug(
                                "Failed persisting assistant turn: %s", type(exc).__name__
                            )
                if not cancel_task.done():
                    cancel_task.cancel()
                    try:
                        await cancel_task
                    except (asyncio.CancelledError, Exception) as exc:
                        _LOG.debug("Cancelled cancel-wait task cleanup: %s", type(exc).__name__)
                if next_task is not None and not next_task.done():
                    next_task.cancel()
                    try:
                        await next_task
                    except (asyncio.CancelledError, StopAsyncIteration, Exception) as exc:
                        _LOG.debug("Cancelled SSE task cleanup: %s", type(exc).__name__)
                aclose = getattr(stream, "aclose", None)
                if callable(aclose):
                    try:
                        await aclose()
                    except Exception as exc:
                        _LOG.debug("Error closing chat stream: %s", type(exc).__name__)

        return StreamingResponse(
            _event_gen(),
            media_type="text/event-stream",
            headers={
                "X-Content-Type-Options": "nosniff",
                "X-Frame-Options": "DENY",
                "Referrer-Policy": "no-referrer",
                "Cache-Control": "no-store",
                "X-Accel-Buffering": "no",
            },
        )

    async def chat_stop(request: Request) -> Response:
        try:
            body = await _read_bounded_json(request)
        except PolicyViolationError as exc:
            return _json_response({"error": redact_text(str(exc))}, status_code=400)

        req_id = body.get("request_id")
        cur_loop = asyncio.get_running_loop()
        cancelled = 0

        def _signal_entry(entry: tuple[asyncio.AbstractEventLoop, asyncio.Event]) -> None:
            target_loop, ev = entry
            if target_loop is cur_loop:
                ev.set()
            else:
                target_loop.call_soon_threadsafe(ev.set)

        if isinstance(req_id, str) and req_id.strip():
            entry = ctx.active_chat_cancels.get(req_id.strip()[:64])
            if entry is not None:
                _signal_entry(entry)
                cancelled = 1
        else:
            for entry in list(ctx.active_chat_cancels.values()):
                _signal_entry(entry)
                cancelled += 1

        audit.record(
            "desktop_api.chat_stop",
            outcome="stopped",
            actor="operator",
            details={"cancelled_count": cancelled},
        )
        return _json_response({"stopped": cancelled > 0, "cancelled_count": cancelled})

    return [
        Route("/api/models", models, methods=["GET"]),
        Route("/api/threads", list_or_search_threads, methods=["GET"]),
        Route("/api/threads", create_thread_route, methods=["POST"]),
        Route("/api/threads/{thread_id}", get_thread_route, methods=["GET"]),
        Route("/api/threads/{thread_id}", update_thread_route, methods=["PATCH"]),
        Route("/api/threads/{thread_id}", delete_thread_route, methods=["DELETE"]),
        Route("/api/threads/{thread_id}/export", export_thread_route, methods=["GET"]),
        Route("/api/chat/stream", chat_stream, methods=["POST"]),
        Route("/api/chat/stop", chat_stop, methods=["POST"]),
    ]
