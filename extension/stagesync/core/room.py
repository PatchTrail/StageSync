"""
StageSync Room State, Compacted Snapshot, Soft Locks & Chunked Blob Store (MIT License).

Each `Room` holds the latest authoritative state of a collaborative session:
  - `entities`: compacted map of (entity_type, entity_id) -> latest revision/payload,
    so late joiners only receive the current state (never thousands of stale edits).
  - `locks`: lightweight soft locks (`entity_id -> client_id`) that prevent two artists
    from clobbering the same mesh/object simultaneously.
  - `blobs`: SHA-256 deduplicated binary store for images, fonts, sounds, and linked
    `.blend` libraries, supporting 1 MB chunked upload assembly.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import secrets
import time
from typing import Any, Dict, List, Optional, Tuple

from .protocol import SYNC_ORDER, sha256_hex


@dataclass
class PeerInfo:
    """Metadata describing one connected participant in a room."""

    client_id: str
    name: str
    color: Tuple[float, float, float]
    viewer_only: bool = False
    joined_at: float = field(default_factory=time.time)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "client_id": self.client_id,
            "name": self.name,
            "color": list(self.color),
            "viewer_only": self.viewer_only,
        }


@dataclass
class StoredEntity:
    """Latest compacted state of a single synced Blender data-block."""

    entity_type: str
    entity_id: str
    revision: int
    data: Dict[str, Any]
    binary: bytes = b""
    updated_by: str = ""
    updated_at: float = field(default_factory=time.time)


@dataclass
class _PendingBlobUpload:
    """Tracks in-flight 1 MB chunks until an uploaded asset is complete."""

    blob_hash: str
    total_chunks: int
    meta: Dict[str, Any]
    chunks: Dict[int, bytes] = field(default_factory=dict)


class Room:
    """Authoritative in-memory state for a single collaborative StageSync room."""

    def __init__(self, name: str, password: str = "") -> None:
        self.name = name
        self._password_hash = self._hash_pw(password) if password else ""
        self.revision: int = 0
        self.peers: Dict[str, PeerInfo] = {}
        # (entity_type, entity_id) -> compacted latest StoredEntity
        self.entities: Dict[Tuple[str, str], StoredEntity] = {}
        # entity_id -> holder client_id (soft lock)
        self.locks: Dict[str, str] = {}
        # sha256 -> (meta_dict, raw_bytes)
        self.blobs: Dict[str, Tuple[Dict[str, Any], bytes]] = {}
        # sha256 -> in-flight chunked upload
        self._pending_blobs: Dict[str, _PendingBlobUpload] = {}

    @staticmethod
    def _hash_pw(password: str) -> str:
        return hashlib.sha256(password.encode("utf-8")).hexdigest()

    def verify_password(self, password: str) -> bool:
        if not self._password_hash:
            return True
        return secrets.compare_digest(self._password_hash, self._hash_pw(password or ""))

    def add_peer(self, peer: PeerInfo) -> None:
        self.peers[peer.client_id] = peer

    def remove_peer(self, client_id: str) -> List[str]:
        """Remove a disconnecting peer and automatically free all soft locks they held."""
        self.peers.pop(client_id, None)
        released = [eid for eid, holder in self.locks.items() if holder == client_id]
        for eid in released:
            self.locks.pop(eid, None)
        return released

    def peer_list(self) -> List[Dict[str, Any]]:
        return [p.to_dict() for p in self.peers.values()]

    def set_peer_viewer_only(self, client_id: str, viewer_only: bool) -> List[str]:
        """
        Switch a connected peer between Viewer-Only (read-only) and Can-Edit live
        without disconnecting. Switching to Viewer-Only automatically frees any soft locks.
        """
        peer = self.peers.get(client_id)
        if peer is None:
            return []
        peer.viewer_only = bool(viewer_only)
        if peer.viewer_only:
            return self.release_all_locks(client_id)
        return []

    # --- Soft Locking ---
    def acquire_lock(self, client_id: str, entity_id: str) -> Tuple[bool, Optional[str]]:
        peer = self.peers.get(client_id)
        if peer and peer.viewer_only:
            return False, "viewer_only"
        holder = self.locks.get(entity_id)
        if holder is None or holder == client_id:
            self.locks[entity_id] = client_id
            return True, client_id
        return False, holder

    def release_lock(self, client_id: str, entity_id: str) -> bool:
        if self.locks.get(entity_id) == client_id:
            self.locks.pop(entity_id, None)
            return True
        return False

    def release_all_locks(self, client_id: str) -> List[str]:
        released = [eid for eid, holder in self.locks.items() if holder == client_id]
        for eid in released:
            self.locks.pop(eid, None)
        return released

    def can_mutate(self, client_id: str, entity_id: str) -> Tuple[bool, str]:
        peer = self.peers.get(client_id)
        if peer and peer.viewer_only:
            return False, "Viewer-only clients cannot modify room state"
        holder = self.locks.get(entity_id)
        if holder is not None and holder != client_id:
            holder_name = self.peers[holder].name if holder in self.peers else holder
            return False, f"Entity '{entity_id}' is soft-locked by {holder_name}"
        return True, ""

    # --- Entity CRUD ---
    def upsert(
        self,
        client_id: str,
        entity_type: str,
        entity_id: str,
        data: Dict[str, Any],
        binary: bytes = b"",
    ) -> Tuple[bool, Optional[StoredEntity], str]:
        ok, reason = self.can_mutate(client_id, entity_id)
        if not ok:
            return False, None, reason
        self.revision += 1
        entry = StoredEntity(
            entity_type=entity_type,
            entity_id=entity_id,
            revision=self.revision,
            data=data,
            binary=binary,
            updated_by=client_id,
        )
        self.entities[(entity_type, entity_id)] = entry
        return True, entry, ""

    def delete(
        self,
        client_id: str,
        entity_type: str,
        entity_id: str,
    ) -> Tuple[bool, int, str]:
        ok, reason = self.can_mutate(client_id, entity_id)
        if not ok:
            return False, self.revision, reason
        self.entities.pop((entity_type, entity_id), None)
        self.locks.pop(entity_id, None)
        self.revision += 1
        return True, self.revision, ""

    # --- Deduplicated Binary Blobs (Single-Frame & Chunked Streaming) ---
    def put_blob(self, blob_hash: str, meta: Dict[str, Any], raw: bytes) -> bool:
        """Store a complete blob if not already cached. Returns True when newly added."""
        if blob_hash in self.blobs:
            return False
        self.blobs[blob_hash] = (meta, raw)
        self._pending_blobs.pop(blob_hash, None)
        return True

    def put_blob_chunk(
        self,
        blob_hash: str,
        index: int,
        total: int,
        meta: Dict[str, Any],
        chunk: bytes,
    ) -> Tuple[bool, Optional[Dict[str, Any]], int]:
        """
        Receive one chunk of a streamed asset upload.
        Returns (completed_and_newly_stored, final_meta, total_size_bytes).
        """
        if blob_hash in self.blobs:
            # Already stored from an earlier upload; deduplicate silently.
            return False, None, 0
        if total < 1 or index < 0 or index >= total:
            raise ValueError(f"Invalid blob chunk index {index}/{total}")

        pending = self._pending_blobs.get(blob_hash)
        if pending is None or pending.total_chunks != total:
            pending = _PendingBlobUpload(blob_hash=blob_hash, total_chunks=total, meta=dict(meta))
            self._pending_blobs[blob_hash] = pending
        elif meta:
            pending.meta.update(meta)

        pending.chunks[index] = chunk
        if len(pending.chunks) < pending.total_chunks:
            return False, None, 0

        # Reassemble all chunks in strict index order and verify SHA-256 integrity.
        assembled = b"".join(pending.chunks[i] for i in range(pending.total_chunks))
        self._pending_blobs.pop(blob_hash, None)
        actual_hash = sha256_hex(assembled)
        if actual_hash != blob_hash:
            raise ValueError(f"Blob SHA-256 mismatch: expected {blob_hash[:12]}, got {actual_hash[:12]}")

        self.blobs[blob_hash] = (pending.meta, assembled)
        return True, pending.meta, len(assembled)

    def get_blob(self, blob_hash: str) -> Optional[Tuple[Dict[str, Any], bytes]]:
        return self.blobs.get(blob_hash)

    def list_blob_announcements(self) -> List[Dict[str, Any]]:
        """Lightweight metadata list of all blobs in the room (sent during snapshots)."""
        out: List[Dict[str, Any]] = []
        for b_hash, (meta, raw) in self.blobs.items():
            out.append({"blob_hash": b_hash, "size": len(raw), "meta": meta})
        return out

    def ordered_snapshot(self) -> List[StoredEntity]:
        """Return compacted entities sorted in dependency-safe creation order."""
        order_map = {t: idx for idx, t in enumerate(SYNC_ORDER)}
        return sorted(
            self.entities.values(),
            key=lambda e: (order_map.get(e.entity_type, len(SYNC_ORDER)), e.revision),
        )


class RoomManager:
    """Creates, authenticates, and garbage-collects collaborative rooms."""

    def __init__(self, keep_empty_rooms: bool = False) -> None:
        self.rooms: Dict[str, Room] = {}
        self.keep_empty_rooms = keep_empty_rooms

    def get_or_create(self, room_name: str, password: str = "") -> Tuple[Optional[Room], str]:
        clean = room_name.strip() or "default"
        room = self.rooms.get(clean)
        if room is None:
            room = Room(clean, password=password)
            self.rooms[clean] = room
            return room, ""
        if not room.verify_password(password):
            return None, "Incorrect room password"
        return room, ""

    def cleanup_if_empty(self, room_name: str) -> None:
        if self.keep_empty_rooms:
            return
        room = self.rooms.get(room_name)
        if room is not None and not room.peers:
            self.rooms.pop(room_name, None)
