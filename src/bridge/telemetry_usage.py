"""SQLite ledger for per-turn provider/model usage, latency, throughput, and estimated API cost."""

from __future__ import annotations

import sqlite3
import threading
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterator

_USAGE_SCHEMA = """
CREATE TABLE IF NOT EXISTS usage_turns (
    turn_id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL,
    created_at TEXT NOT NULL,
    provider TEXT NOT NULL,
    model TEXT NOT NULL,
    routing_mode TEXT NOT NULL,
    routing_reason TEXT NOT NULL,
    prompt_tokens INTEGER NOT NULL DEFAULT 0,
    completion_tokens INTEGER NOT NULL DEFAULT 0,
    total_tokens INTEGER NOT NULL DEFAULT 0,
    usage_estimated INTEGER NOT NULL DEFAULT 0,
    tokens_per_sec REAL NOT NULL DEFAULT 0.0,
    first_token_latency_ms REAL NOT NULL DEFAULT 0.0,
    total_latency_ms REAL NOT NULL DEFAULT 0.0,
    estimated_cost_usd REAL NOT NULL DEFAULT 0.0,
    status TEXT NOT NULL DEFAULT 'ok'
);

CREATE INDEX IF NOT EXISTS idx_usage_created ON usage_turns(created_at DESC);
CREATE INDEX IF NOT EXISTS idx_usage_provider ON usage_turns(provider, created_at DESC);
"""


def compute_estimated_cost(
    *,
    provider: str,
    prompt_tokens: int,
    completion_tokens: int,
    gemini_input_cost_per_1m: float = 0.35,
    gemini_output_cost_per_1m: float = 1.05,
) -> float:
    """Estimate USD API spend (local providers cost $0.00)."""
    if provider != "gemini":
        return 0.0
    in_cost = (max(0, prompt_tokens) / 1_000_000.0) * max(0.0, float(gemini_input_cost_per_1m))
    out_cost = (max(0, completion_tokens) / 1_000_000.0) * max(
        0.0, float(gemini_output_cost_per_1m)
    )
    return round(in_cost + out_cost, 6)


class UsageTelemetryStore:
    """Thread-safe SQLite store for Smart Model Router & Usage Telemetry metrics."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._init_db()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(str(self.db_path), timeout=5.0, isolation_level=None)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA busy_timeout = 5000;")
            conn.execute("PRAGMA journal_mode = WAL;")
            yield conn
        finally:
            conn.close()

    def _init_db(self) -> None:
        with self._lock, self._connect() as conn:
            conn.executescript(_USAGE_SCHEMA)

    def record_turn(
        self,
        *,
        session_id: str,
        provider: str,
        model: str,
        routing_mode: str,
        routing_reason: str,
        prompt_tokens: int,
        completion_tokens: int,
        total_tokens: int,
        usage_estimated: bool,
        tokens_per_sec: float,
        first_token_latency_ms: float,
        total_latency_ms: float,
        estimated_cost_usd: float,
        status: str = "ok",
    ) -> dict[str, Any]:
        """Persist one completed/failed model turn into SQLite telemetry ledger."""
        turn_id = f"trn_{uuid.uuid4().hex[:14]}"
        created_at = datetime.now(timezone.utc).isoformat()
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO usage_turns (
                    turn_id, session_id, created_at, provider, model,
                    routing_mode, routing_reason, prompt_tokens, completion_tokens,
                    total_tokens, usage_estimated, tokens_per_sec,
                    first_token_latency_ms, total_latency_ms, estimated_cost_usd, status
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    turn_id,
                    session_id,
                    created_at,
                    provider,
                    model,
                    routing_mode,
                    routing_reason,
                    max(0, int(prompt_tokens)),
                    max(0, int(completion_tokens)),
                    max(0, int(total_tokens)),
                    1 if usage_estimated else 0,
                    round(max(0.0, float(tokens_per_sec)), 2),
                    round(max(0.0, float(first_token_latency_ms)), 2),
                    round(max(0.0, float(total_latency_ms)), 2),
                    round(max(0.0, float(estimated_cost_usd)), 6),
                    status,
                ),
            )
        return {
            "turn_id": turn_id,
            "session_id": session_id,
            "created_at": created_at,
            "provider": provider,
            "model": model,
            "routing_mode": routing_mode,
            "routing_reason": routing_reason,
            "prompt_tokens": max(0, int(prompt_tokens)),
            "completion_tokens": max(0, int(completion_tokens)),
            "total_tokens": max(0, int(total_tokens)),
            "usage_estimated": bool(usage_estimated),
            "tokens_per_sec": round(max(0.0, float(tokens_per_sec)), 2),
            "first_token_latency_ms": round(max(0.0, float(first_token_latency_ms)), 2),
            "total_latency_ms": round(max(0.0, float(total_latency_ms)), 2),
            "estimated_cost_usd": round(max(0.0, float(estimated_cost_usd)), 6),
            "status": status,
        }

    def summary(self, *, days: int = 30, limit_recent: int = 24) -> dict[str, Any]:
        """Return aggregated token volume, provider breakdown, latency trends, and spend."""
        bounded_days = max(1, min(int(days), 365))
        bounded_recent = max(1, min(int(limit_recent), 100))
        since_iso = (datetime.now(timezone.utc) - timedelta(days=bounded_days)).isoformat()

        with self._lock, self._connect() as conn:
            agg = conn.execute(
                """
                SELECT
                    COUNT(*) AS total_turns,
                    COALESCE(SUM(prompt_tokens), 0) AS total_prompt_tokens,
                    COALESCE(SUM(completion_tokens), 0) AS total_completion_tokens,
                    COALESCE(SUM(total_tokens), 0) AS total_tokens,
                    COALESCE(AVG(NULLIF(tokens_per_sec, 0)), 0.0) AS avg_tokens_per_sec,
                    COALESCE(AVG(NULLIF(first_token_latency_ms, 0)), 0.0) AS avg_first_token_latency_ms,
                    COALESCE(SUM(estimated_cost_usd), 0.0) AS total_cost_usd
                FROM usage_turns
                WHERE created_at >= ?
                """,
                (since_iso,),
            ).fetchone()

            by_prov_rows = conn.execute(
                """
                SELECT
                    provider,
                    COUNT(*) AS turns,
                    COALESCE(SUM(prompt_tokens), 0) AS prompt_tokens,
                    COALESCE(SUM(completion_tokens), 0) AS completion_tokens,
                    COALESCE(SUM(total_tokens), 0) AS total_tokens,
                    COALESCE(AVG(NULLIF(tokens_per_sec, 0)), 0.0) AS avg_tokens_per_sec,
                    COALESCE(AVG(NULLIF(first_token_latency_ms, 0)), 0.0) AS avg_first_token_latency_ms,
                    COALESCE(SUM(estimated_cost_usd), 0.0) AS estimated_cost_usd
                FROM usage_turns
                WHERE created_at >= ?
                GROUP BY provider
                ORDER BY total_tokens DESC
                """,
                (since_iso,),
            ).fetchall()

            recent_rows = conn.execute(
                """
                SELECT turn_id, created_at, provider, model, routing_mode, routing_reason,
                       prompt_tokens, completion_tokens, total_tokens, tokens_per_sec,
                       first_token_latency_ms, total_latency_ms, estimated_cost_usd, status
                FROM usage_turns
                WHERE created_at >= ?
                ORDER BY created_at DESC
                LIMIT ?
                """,
                (since_iso, bounded_recent),
            ).fetchall()

        gemini_spend = sum(
            float(r["estimated_cost_usd"] or 0.0)
            for r in by_prov_rows
            if str(r["provider"]) == "gemini"
        )
        return {
            "window_days": bounded_days,
            "total_turns": int(agg["total_turns"] or 0),
            "total_prompt_tokens": int(agg["total_prompt_tokens"] or 0),
            "total_completion_tokens": int(agg["total_completion_tokens"] or 0),
            "total_tokens": int(agg["total_tokens"] or 0),
            "avg_tokens_per_sec": round(float(agg["avg_tokens_per_sec"] or 0.0), 2),
            "avg_first_token_latency_ms": round(
                float(agg["avg_first_token_latency_ms"] or 0.0), 2
            ),
            "estimated_gemini_spend_usd": round(gemini_spend, 6),
            "by_provider": [
                {
                    "provider": str(r["provider"]),
                    "turns": int(r["turns"] or 0),
                    "prompt_tokens": int(r["prompt_tokens"] or 0),
                    "completion_tokens": int(r["completion_tokens"] or 0),
                    "total_tokens": int(r["total_tokens"] or 0),
                    "avg_tokens_per_sec": round(float(r["avg_tokens_per_sec"] or 0.0), 2),
                    "avg_first_token_latency_ms": round(
                        float(r["avg_first_token_latency_ms"] or 0.0), 2
                    ),
                    "estimated_cost_usd": round(float(r["estimated_cost_usd"] or 0.0), 6),
                }
                for r in by_prov_rows
            ],
            "latency_trend": [
                {
                    "turn_id": str(r["turn_id"]),
                    "created_at": str(r["created_at"]),
                    "provider": str(r["provider"]),
                    "model": str(r["model"]),
                    "routing_mode": str(r["routing_mode"]),
                    "routing_reason": str(r["routing_reason"]),
                    "prompt_tokens": int(r["prompt_tokens"] or 0),
                    "completion_tokens": int(r["completion_tokens"] or 0),
                    "total_tokens": int(r["total_tokens"] or 0),
                    "tokens_per_sec": round(float(r["tokens_per_sec"] or 0.0), 2),
                    "first_token_latency_ms": round(
                        float(r["first_token_latency_ms"] or 0.0), 2
                    ),
                    "total_latency_ms": round(float(r["total_latency_ms"] or 0.0), 2),
                    "estimated_cost_usd": round(float(r["estimated_cost_usd"] or 0.0), 6),
                    "status": str(r["status"]),
                }
                for r in reversed(recent_rows)
            ],
        }
