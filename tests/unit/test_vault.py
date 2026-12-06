"""Unit tests for the Local Knowledge Vault (folder allowlist, SHA-256 indexing, FTS5/hybrid RAG)."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import pytest
from pypdf import PdfWriter

from bridge.actions import ControlledActionController
from bridge.adapters.registry import create_default_registry
from bridge.memory import MemoryService
from bridge.orchestrator.tools import BridgeToolExecutor
from bridge.policy import (
    BridgeConfig,
    PolicyViolationError,
    RuntimeSafetyState,
    validate_vault_folder_path,
)
from bridge.vault import VaultIndexer, VaultRetriever, VaultStore


class _OfflineEmbClient:
    async def __aenter__(self) -> _OfflineEmbClient:
        return self

    async def __aexit__(self, *args: Any) -> None:
        return None

    async def post(self, url: str, json: Any = None) -> Any:
        raise OSError("LM Studio offline")


class _FakeEmbResp:
    def __init__(self, vectors: list[list[float]]) -> None:
        self.status_code = 200
        self._vectors = vectors

    def json(self) -> dict[str, Any]:
        return {
            "data": [
                {"index": idx, "embedding": vec}
                for idx, vec in enumerate(self._vectors)
            ]
        }


def _semantic_vec(text: str) -> list[float]:
    low = text.lower()
    if "gpu" in low or "cuda" in low or "thermals" in low or "graphics" in low:
        return [1.0, 0.0, 0.0]
    if "backup" in low or "snapshot" in low or "restore" in low:
        return [0.0, 1.0, 0.0]
    return [0.0, 0.0, 1.0]


class _OnlineEmbClient:
    async def __aenter__(self) -> _OnlineEmbClient:
        return self

    async def __aexit__(self, *args: Any) -> None:
        return None

    async def post(self, url: str, json: dict[str, Any]) -> _FakeEmbResp:
        texts = list(json.get("input", []))
        return _FakeEmbResp([_semantic_vec(t) for t in texts])


def test_vault_rejects_system_and_secret_directories(tmp_path: Path) -> None:
    store = VaultStore(tmp_path / "vault.db")
    with pytest.raises(PolicyViolationError):
        store.add_folder("/etc", "homelab")
    with pytest.raises(PolicyViolationError):
        store.add_folder(str(Path.home()), "projects")
    ssh_dir = tmp_path / ".ssh"
    ssh_dir.mkdir()
    with pytest.raises(PolicyViolationError):
        store.add_folder(str(ssh_dir), "homelab")


def test_vault_incremental_indexing_offline_and_hybrid_search(tmp_path: Path) -> None:
    notes_dir = tmp_path / "homelab_docs"
    notes_dir.mkdir()
    (notes_dir / "gpu.md").write_text(
        "# Node Thermals\nRTX thermal headroom stays under 72C during CUDA inference.\nLine three details.",
        encoding="utf-8",
    )
    (notes_dir / "backup.py").write_text(
        "# Backup helper\ndef run_snapshot():\n    return 'encrypted'\n",
        encoding="utf-8",
    )
    (notes_dir / ".env").write_text("SECRET_TOKEN=must_never_be_indexed\n", encoding="utf-8")

    # Also generate a tiny empty PDF to test safe extraction handling
    pdf_path = notes_dir / "blank.pdf"
    writer = PdfWriter()
    writer.add_blank_page(width=200, height=200)
    with pdf_path.open("wb") as fh:
        writer.write(fh)

    store = VaultStore(tmp_path / "vault.db")
    folder = store.add_folder(str(notes_dir), "homelab")
    assert folder["namespace"] == "homelab"

    async def run_scenario() -> None:
        # 1. Offline embeddings -> honest FTS5-only mode
        offline_indexer = VaultIndexer(
            store,
            lm_base_url_getter=lambda: "http://127.0.0.1:1234",
            embedding_model_getter=lambda: "nomic-embed",
            chunk_size_getter=lambda: 800,
            client_factory=lambda: _OfflineEmbClient(),
        )
        stat1 = await offline_indexer.index_folders()
        assert stat1["embeddings_status"] == "offline_fts_only"
        assert stat1["file_count"] == 2  # .env ignored, blank pdf has 0 text chunks -> skipped
        assert stat1["chunk_count"] >= 2

        offline_ret = VaultRetriever(
            store,
            lm_base_url_getter=lambda: "http://127.0.0.1:1234",
            embedding_model_getter=lambda: "nomic-embed",
            client_factory=lambda: _OfflineEmbClient(),
        )
        fts_res = await offline_ret.search("CUDA inference", namespace="homelab")
        assert fts_res["retrieval_mode"] == "fts5_only"
        assert fts_res["embeddings_online"] is False
        assert len(fts_res["results"]) == 1
        assert fts_res["results"][0]["file_path"].endswith("gpu.md")
        assert fts_res["results"][0]["start_line"] == 1
        assert fts_res["results"][0]["untrusted_data"] is True

        # Ensure .env secrets are never indexed anywhere
        secret_res = await offline_ret.search("SECRET_TOKEN")
        assert secret_res["results"] == []

        # 2. Re-index unchanged files with SHA-256 skip check
        stat2 = await offline_indexer.index_folders()
        assert stat2["skipped_unchanged"] == 2
        assert stat2["indexed_chunks"] == 0

        # 3. Modify file + online embeddings -> SHA change triggers re-index & hybrid search
        (notes_dir / "gpu.md").write_text(
            "# Node Thermals\nRTX CUDA headroom stays below 70C.\nThermal curve updated.",
            encoding="utf-8",
        )
        online_indexer = VaultIndexer(
            store,
            lm_base_url_getter=lambda: "http://127.0.0.1:1234",
            embedding_model_getter=lambda: "nomic-embed",
            chunk_size_getter=lambda: 800,
            client_factory=lambda: _OnlineEmbClient(),
        )
        stat3 = await online_indexer.index_folders()
        assert stat3["embeddings_status"] == "hybrid_ready"
        assert stat3["skipped_unchanged"] == 1
        assert stat3["indexed_chunks"] >= 1

        online_ret = VaultRetriever(
            store,
            lm_base_url_getter=lambda: "http://127.0.0.1:1234",
            embedding_model_getter=lambda: "nomic-embed",
            client_factory=lambda: _OnlineEmbClient(),
        )
        # Query uses "graphics" (only semantic vector matches [1,0,0], proving cosine hybrid works)
        hyb_res = await online_ret.search("graphics card", namespace="homelab")
        assert hyb_res["retrieval_mode"] == "hybrid"
        assert hyb_res["embeddings_online"] is True
        assert any(r["file_path"].endswith("gpu.md") for r in hyb_res["results"])

        # Tool executor integration check
        cfg = BridgeConfig(mode="live", memory_db_path=tmp_path / "mem.db")
        executor = BridgeToolExecutor(
            base_config=cfg,
            safety_state=RuntimeSafetyState(cfg),
            registry=create_default_registry(),
            memory=MemoryService(tmp_path / "mem.db"),
            actions=ControlledActionController(tmp_path / "actions.db", config=cfg),
            vault_retriever=online_ret,
        )
        tool_res, queued = await executor.execute(
            "vault_search",
            {"query": "CUDA headroom", "namespace": "homelab", "limit": 5},
        )
        assert queued is None
        assert tool_res["untrusted_data"] is True
        assert tool_res["results"][0]["file_path"].endswith("gpu.md")

    asyncio.run(run_scenario())


def test_vault_rejects_traversal_and_symlink_escapes(tmp_path: Path) -> None:
    real_dir = tmp_path / "notes"
    real_dir.mkdir()
    outside_file = tmp_path / "secret.txt"
    outside_file.write_text("TOP SECRET OUTSIDE VAULT\n", encoding="utf-8")
    outside_dir = tmp_path / "outside_dir"
    outside_dir.mkdir()
    (outside_dir / "hidden.md").write_text("hidden outside dir\n", encoding="utf-8")

    # Traversal segments rejected
    traversal_arg = f"{real_dir}/../notes"
    with pytest.raises(PolicyViolationError, match="traversal"):
        validate_vault_folder_path(traversal_arg)

    # Symlink root folder rejected
    symlink_root = tmp_path / "notes_link"
    try:
        symlink_root.symlink_to(real_dir, target_is_directory=True)
    except OSError:
        pytest.skip("symlinks not permitted in test environment")

    with pytest.raises(PolicyViolationError, match="symlink"):
        validate_vault_folder_path(symlink_root)

    # Symlink file & symlink subdirectory inside approved folder are skipped by indexer
    (real_dir / "safe.md").write_text("safe local note\n", encoding="utf-8")
    (real_dir / "escape_file.md").symlink_to(outside_file)
    (real_dir / "escape_dir").symlink_to(outside_dir, target_is_directory=True)

    store = VaultStore(tmp_path / "vault.db")
    store.add_folder(str(real_dir), namespace="safe")
    indexer = VaultIndexer(
        store,
        lm_base_url_getter=lambda: "http://127.0.0.1:1234",
        embedding_model_getter=lambda: "nomic-embed",
        chunk_size_getter=lambda: 800,
        client_factory=lambda: _OfflineEmbClient(),
    )
    collected = indexer._collect_folder_files(real_dir)
    names = {p.name for p in collected}
    assert "safe.md" in names
    assert "escape_file.md" not in names
    assert "hidden.md" not in names
