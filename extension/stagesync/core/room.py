"""
StageSync Room State, Compacted Snapshot, Soft Locks & Deduplicated Blob Store (MIT License).
"""

from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import secrets
import time
from typing import Any, Dict, List, Optional, Tuple

from .protocol import SYNC_ORDER


@dataclass
class PeerInfo:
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
    entity_type: str
    entity_id: str
    revision: int
    data: Dict[str, Any]
    binary: bytes = b""
    updated_by: str = ""
    updated_at: float = field(default_factory=time.time)


class Room:
    """Authoritative in-memory state for a single collaborative StageSync room."""

    def __init__(self, name: str, password: str = "") -> None:
        self.name = name
        self._password_hash = self._hash_pw(password) if password else ""
        self.revision: int = 0
        self.peers: Dict[str, PeerInfo] = {}
        # (entity_type, entity_id) -> StoredEntity (compacted latest state)
        self.entities: Dict[Tuple[str, str], StoredEntity] = {}
        # entity_id -> holder client_id (soft lock)
        self.locks: Dict[str, str] = {}
        # sha256 -> (meta_dict, raw_bytes)
        self.blobs: Dict[str, Tuple[Dict[str, Any], bytes]] = {}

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
        """Remove peer and release all soft locks they held. Returns released entity IDs."""
        self.peers.pop(client_id, None)
        released = [eid for eid, holder in self.locks.items() if holder == client_id]
        for eid in released:
            self.locks.pop(eid, None)
        return released

    def peer_list(self) -> List[Dict[str, Any]]:
        return [p.to_dict() for p in self.peers.values()]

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

    def put_blob(self, blob_hash: str, meta: Dict[str, Any], raw: bytes) -> bool:
        """Store blob if not already present. Returns True if newly stored."""
        if blob_hash in self.blobs:
            return False
        self.blobs[blob_hash] = (meta, raw)
        return True

    def get_blob(self, blob_hash: str) -> Optional[Tuple[Dict[str, Any], bytes]]:
        return self.blobs.get(blob_hash)

    def ordered_snapshot(self) -> List[StoredEntity]:
        """Return compacted entities sorted in dependency-safe creation order."""
        order_map = {t: idx for idx, t in enumerate(SYNC_ORDER)}
        return sorted(
            self.entities.values(),
            key=lambda e: (order_map.get(e.entity_type, len(SYNC_ORDER)), e.revision),
        )


class RoomManager:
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
