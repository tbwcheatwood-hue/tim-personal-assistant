"""Hybrid FTS5 + local cosine vector retriever with honest offline fallback."""

from __future__ import annotations

import json
import math
import re
from collections.abc import Callable
from typing import Any

from bridge.audit import redact_text
from bridge.policy import PolicyViolationError, validate_vault_namespace
from bridge.vault.indexer import embed_texts_lm_studio
from bridge.vault.store import VaultStore

_FTS_TOKEN_RE = re.compile(r"[a-zA-Z0-9_]{2,64}")


def _build_fts_query(raw_query: str) -> str:
    tokens = _FTS_TOKEN_RE.findall(raw_query or "")
    if not tokens:
        return ""
    deduped: list[str] = []
    for tok in tokens[:12]:
        low = tok.lower()
        if low not in deduped:
            deduped.append(low)
    return " OR ".join(f'"{tok}"*' for tok in deduped)


def _cosine_similarity(a: list[float], b: list[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = 0.0
    norm_a = 0.0
    norm_b = 0.0
    for x, y in zip(a, b, strict=True):
        dot += x * y
        norm_a += x * x
        norm_b += y * y
    if norm_a <= 0.0 or norm_b <= 0.0:
        return 0.0
    return dot / (math.sqrt(norm_a) * math.sqrt(norm_b))


class VaultRetriever:
    """Combines SQLite FTS5 BM25 search with local LM Studio cosine vector retrieval."""

    def __init__(
        self,
        store: VaultStore,
        *,
        lm_base_url_getter: Callable[[], str],
        embedding_model_getter: Callable[[], str],
        client_factory: Callable[..., Any] | None = None,
    ) -> None:
        self.store = store
        self._lm_base_url_getter = lm_base_url_getter
        self._embedding_model_getter = embedding_model_getter
        self._client_factory = client_factory

    async def search(
        self,
        query: str,
        *,
        namespace: str | None = None,
        limit: int = 8,
    ) -> dict[str, Any]:
        """Search indexed Knowledge Vault chunks, degrading honestly to FTS5 if embeddings offline."""
        clean_query = str(query or "").strip()
        if not clean_query:
            raise PolicyViolationError("Vault search query must not be empty")
        if len(clean_query) > 512:
            raise PolicyViolationError("Vault search query exceeds 512 characters")
        clean_ns = validate_vault_namespace(namespace) if namespace and namespace.strip() else None
        bounded_limit = max(1, min(int(limit), 25))

        fts_expr = _build_fts_query(clean_query)
        fts_hits = self.store.fts_search(fts_expr, namespace=clean_ns, limit=bounded_limit * 3)

        candidates: dict[str, dict[str, Any]] = {}
        for rank, row in enumerate(fts_hits):
            cid = str(row["chunk_id"])
            # Convert rank + negative bm25 into bounded [0..1] lexical relevance
            raw_bm25 = float(row.get("bm25_score") or 0.0)
            lex_score = min(1.0, (1.0 / (1.0 + max(0.0, -raw_bm25))) * 0.5 + 0.5 / (1 + rank))
            candidates[cid] = {
                "chunk_id": cid,
                "namespace": str(row["namespace"]),
                "file_path": str(row["file_path"]),
                "start_line": int(row["start_line"]),
                "end_line": int(row["end_line"]),
                "page_number": row.get("page_number"),
                "content": str(row["content"]),
                "lex_score": lex_score,
                "vec_score": 0.0,
            }

        query_vec: list[float] | None = None
        emb_error: str | None = None
        embedded_chunks = self.store.list_embedded_chunks(namespace=clean_ns, limit=600)
        if embedded_chunks:
            vecs, emb_error = await embed_texts_lm_studio(
                [clean_query],
                base_url=self._lm_base_url_getter(),
                model=self._embedding_model_getter(),
                timeout_seconds=3.0,
                client_factory=self._client_factory,
            )
            if vecs and vecs[0]:
                query_vec = vecs[0]

        hybrid_active = bool(query_vec and embedded_chunks)
        if hybrid_active and query_vec is not None:
            for row in embedded_chunks:
                raw_json = row.get("embedding_json")
                if not isinstance(raw_json, str):
                    continue
                try:
                    vec = json.loads(raw_json)
                except json.JSONDecodeError:
                    continue
                if not isinstance(vec, list):
                    continue
                sim = max(0.0, _cosine_similarity(query_vec, [float(v) for v in vec]))
                if sim <= 0.15 and str(row["chunk_id"]) not in candidates:
                    continue
                cid = str(row["chunk_id"])
                entry = candidates.setdefault(
                    cid,
                    {
                        "chunk_id": cid,
                        "namespace": str(row["namespace"]),
                        "file_path": str(row["file_path"]),
                        "start_line": int(row["start_line"]),
                        "end_line": int(row["end_line"]),
                        "page_number": row.get("page_number"),
                        "content": str(row["content"]),
                        "lex_score": 0.0,
                        "vec_score": sim,
                    },
                )
                entry["vec_score"] = max(float(entry["vec_score"]), sim)

        ranked: list[dict[str, Any]] = []
        for item in candidates.values():
            score = (
                (0.55 * float(item["lex_score"]) + 0.45 * float(item["vec_score"]))
                if hybrid_active
                else float(item["lex_score"])
            )
            ranked.append(
                {
                    "chunk_id": item["chunk_id"],
                    "namespace": item["namespace"],
                    "file_path": item["file_path"],
                    "start_line": item["start_line"],
                    "end_line": item["end_line"],
                    "page_number": item["page_number"],
                    "excerpt": redact_text(item["content"][:900]),
                    "score": round(score, 4),
                    "untrusted_data": True,
                }
            )
        ranked.sort(key=lambda r: r["score"], reverse=True)
        return {
            "query": clean_query,
            "namespace": clean_ns,
            "retrieval_mode": "hybrid" if hybrid_active else "fts5_only",
            "embeddings_online": bool(query_vec is not None),
            "embeddings_note": (
                None
                if hybrid_active
                else (
                    emb_error
                    or (
                        "No local chunk embeddings stored yet; using FTS5 lexical retrieval"
                        if not embedded_chunks
                        else "Local embeddings offline; degraded to FTS5 lexical retrieval"
                    )
                )
            ),
            "results": ranked[:bounded_limit],
            "untrusted_data": True,
        }
