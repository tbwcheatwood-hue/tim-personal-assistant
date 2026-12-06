"""Encrypted Snapshots (AES-256-GCM + Argon2id) and optional Tailscale Peer Sync."""

from bridge.sync.peer_sync import PeerSyncManager
from bridge.sync.snapshot import (
    SNAPSHOT_MAGIC,
    export_encrypted_snapshot,
    restore_encrypted_snapshot,
)

__all__ = [
    "PeerSyncManager",
    "SNAPSHOT_MAGIC",
    "export_encrypted_snapshot",
    "restore_encrypted_snapshot",
]
