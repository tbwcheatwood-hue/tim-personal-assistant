"""Local Knowledge Vault (explicit folder allowlist, SQLite FTS5 + optional local embeddings)."""

from bridge.vault.indexer import VAULT_ALLOWED_EXTENSIONS, VaultIndexer, embed_texts_lm_studio
from bridge.vault.retriever import VaultRetriever
from bridge.vault.store import VaultStore

__all__ = [
    "VAULT_ALLOWED_EXTENSIONS",
    "VaultIndexer",
    "VaultRetriever",
    "VaultStore",
    "embed_texts_lm_studio",
]
