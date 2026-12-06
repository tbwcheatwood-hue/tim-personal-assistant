"""Attachment upload, preview, removal, and clearing routes."""

from __future__ import annotations

from typing import Any
from urllib.parse import unquote

from starlette.requests import Request
from starlette.responses import Response
from starlette.routing import Route

from bridge.audit import redact_text
from bridge.desktop_api.common import DesktopBridgeContext, _json_response
from bridge.policy import PolicyViolationError


def build_attachment_routes(ctx: DesktopBridgeContext, _audit: Any) -> list[Route]:
    """Build Starlette routes for bounded attachment staging and preview."""

    async def attachment_upload(request: Request) -> Response:
        import bridge.desktop_api as _pkg

        max_bytes = _pkg.MAX_ATTACHMENT_BYTES
        chunks: list[bytes] = []
        total = 0
        async for chunk in request.stream():
            total += len(chunk)
            if total > max_bytes:
                return _json_response(
                    {"error": f"Attachment exceeds {max_bytes // (1024 * 1024)} MiB limit"},
                    status_code=413,
                )
            chunks.append(chunk)
        raw_filename = unquote(request.headers.get("x-attachment-filename", "attachment.bin"))
        mime_hint = request.headers.get("x-attachment-mime")
        try:
            meta = await ctx.attachments.stage_bytes(
                filename=raw_filename,
                data=b"".join(chunks),
                mime_hint=mime_hint,
            )
            return _json_response(meta)
        except PolicyViolationError as exc:
            return _json_response({"error": redact_text(str(exc))}, status_code=400)

    async def attachment_preview(request: Request) -> Response:
        att_id = str(request.path_params.get("attachment_id", "")).strip()
        preview = ctx.attachments.get_preview(att_id)
        if preview is None:
            return _json_response({"error": "Attachment not found"}, status_code=404)
        return _json_response(preview)

    async def attachment_delete(request: Request) -> Response:
        att_id = str(request.path_params.get("attachment_id", "")).strip()
        return _json_response({"removed": ctx.attachments.remove(att_id)})

    async def attachments_clear(_request: Request) -> Response:
        return _json_response({"cleared_count": ctx.attachments.clear()})

    return [
        Route("/api/attachments/upload", attachment_upload, methods=["POST"]),
        Route("/api/attachments/clear", attachments_clear, methods=["POST"]),
        Route("/api/attachments/{attachment_id}/preview", attachment_preview, methods=["GET"]),
        Route("/api/attachments/{attachment_id}", attachment_delete, methods=["DELETE"]),
    ]
