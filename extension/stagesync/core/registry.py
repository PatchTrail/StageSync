"""
Stable UID Registry and Modular Handler Registry for StageSync (Blender 5.3+).

Uses a registered Blender ID property (`bpy.types.ID.stagesync_uid`) instead of
legacy dictionary subscripting for full Blender 5.0-5.3 API compliance.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from typing import Any, Dict, List, Optional, Tuple


def ensure_uid(datablock: Any) -> str:
    """Return existing stable StageSync UID on a Blender ID block, or mint a new one."""
    uid = getattr(datablock, "stagesync_uid", "")
    if not uid:
        uid = uuid.uuid4().hex[:16]
        datablock.stagesync_uid = uid
    return uid


def set_uid(datablock: Any, uid: str) -> None:
    if getattr(datablock, "stagesync_uid", "") != uid:
        datablock.stagesync_uid = uid


def payload_digest(data: Dict[str, Any], binary: bytes = b"") -> str:
    """Fast deterministic content hash used to skip unchanged entities & prevent echo loops."""
    h = hashlib.blake2b(digest_size=16)
    h.update(json.dumps(data, sort_keys=True, separators=(",", ":")).encode("utf-8"))
    if binary:
        h.update(b"\x00")
        h.update(binary)
    return h.hexdigest()


class SyncRegistry:
    """Tracks known UIDs, last synced digests, and local binary texture blobs."""

    def __init__(self) -> None:
        # (entity_type, entity_id) -> last synced blake2b digest
        self.digests: Dict[Tuple[str, str], str] = {}
        # blob_hash -> raw bytes (for images synced across the room)
        self.blobs: Dict[str, bytes] = {}
        self.uploaded_blobs: set[str] = set()

    def clear(self) -> None:
        self.digests.clear()
        self.blobs.clear()
        self.uploaded_blobs.clear()

    def has_changed(self, entity_type: str, entity_id: str, digest: str) -> bool:
        return self.digests.get((entity_type, entity_id)) != digest

    def mark_synced(self, entity_type: str, entity_id: str, digest: str) -> None:
        self.digests[(entity_type, entity_id)] = digest

    def forget(self, entity_type: str, entity_id: str) -> None:
        self.digests.pop((entity_type, entity_id), None)

    def known_ids_of_type(self, entity_type: str) -> List[str]:
        return [eid for (etype, eid) in self.digests.keys() if etype == entity_type]

    def store_blob(self, blob_hash: str, raw: bytes) -> None:
        self.blobs[blob_hash] = raw
        self.uploaded_blobs.add(blob_hash)

    def get_blob(self, blob_hash: str) -> Optional[bytes]:
        return self.blobs.get(blob_hash)
