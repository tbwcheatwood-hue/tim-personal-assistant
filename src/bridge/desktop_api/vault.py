"""Starlette routes for Local Knowledge Vault folder allowlist, indexing, and search."""

from __future__ import annotations

from typing import Any

from starlette.requests import Request
from starlette.responses import Response
from starlette.routing import Route

from bridge.audit import redact_text
from bridge.desktop_api.common import DesktopBridgeContext, _json_response, _read_bounded_json
from bridge.policy import PolicyViolationError


def build_vault_routes(ctx: DesktopBridgeContext, audit: Any) -> list[Route]:
    """Build Starlette routes for Knowledge Vault administration and retrieval."""

    async def list_folders(_request: Request) -> Response:
        return _json_response(
            {
                "folders": ctx.vault_store.list_folders(),
                "status": ctx.vault_indexer.status(),
            }
        )

    async def add_folder(request: Request) -> Response:
        try:
            body = await _read_bounded_json(request)
            path = str(body.get("path", "")).strip()
            namespace = str(body.get("namespace", "")).strip()
            folder = ctx.vault_store.add_folder(path, namespace)
            audit.record(
                "vault.folder.add",
                outcome="added",
                actor="operator",
                details={"folder_id": folder["folder_id"], "namespace": folder["namespace"]},
            )
            return _json_response({"folder": folder, "status": ctx.vault_indexer.status()})
        except PolicyViolationError as exc:
            return _json_response({"error": redact_text(str(exc))}, status_code=400)

    async def delete_folder(request: Request) -> Response:
        folder_id = str(request.path_params.get("folder_id", "")).strip()
        removed = ctx.vault_store.remove_folder(folder_id)
        if not removed:
            return _json_response({"error": "Vault folder not found"}, status_code=404)
        audit.record(
            "vault.folder.remove",
            outcome="removed",
            actor="operator",
            details={"folder_id": folder_id},
        )
        return _json_response({"removed": True, "status": ctx.vault_indexer.status()})

    async def trigger_index(request: Request) -> Response:
        try:
            body = await _read_bounded_json(request)
        except PolicyViolationError:
            body = {}
        raw_fid = body.get("folder_id")
        fid = str(raw_fid).strip() if isinstance(raw_fid, str) and raw_fid.strip() else None
        try:
            status = await ctx.vault_indexer.index_folders(folder_id=fid)
            return _json_response({"status": status})
        except PolicyViolationError as exc:
            return _json_response({"error": redact_text(str(exc))}, status_code=400)

    async def get_status(_request: Request) -> Response:
        return _json_response(ctx.vault_indexer.status())

    async def search_vault(request: Request) -> Response:
        try:
            body = await _read_bounded_json(request)
            query = str(body.get("query", "")).strip()
            raw_ns = body.get("namespace")
            namespace = str(raw_ns).strip() if isinstance(raw_ns, str) and raw_ns.strip() else None
            limit = body.get("limit", 8)
            if isinstance(limit, bool) or not isinstance(limit, int):
                raise PolicyViolationError("limit must be an integer")
            result = await ctx.vault_retriever.search(query, namespace=namespace, limit=limit)
            return _json_response(result)
        except PolicyViolationError as exc:
            return _json_response({"error": redact_text(str(exc))}, status_code=400)

    return [
        Route("/api/vault/folders", list_folders, methods=["GET"]),
        Route("/api/vault/folders", add_folder, methods=["POST"]),
        Route("/api/vault/folders/{folder_id:str}", delete_folder, methods=["DELETE"]),
        Route("/api/vault/index", trigger_index, methods=["POST"]),
        Route("/api/vault/status", get_status, methods=["GET"]),
        Route("/api/vault/search", search_vault, methods=["POST"]),
    ]
