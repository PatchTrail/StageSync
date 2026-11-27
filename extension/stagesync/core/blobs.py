"""
Chunked Binary Asset Manager & Per-Room Local Disk Cache for StageSync (v0.2.0).

Solves cross-OS consistency for:
  - Textures & large HDRIs / movie textures (`.png`, `.jpg`, `.exr`, `.hdr`, `.mp4`, ...)
  - Custom Fonts (`.ttf`, `.otf`)
  - Audio Clips (`.wav`, `.mp3`, `.ogg`, `.flac`)
  - Linked External `.blend` Libraries

Key features:
  1. Deduplicated by SHA-256 hash — identical assets never transfer twice.
  2. Streams in 1 MB chunks (`blob_put_chunk` / `blob_chunk`) so huge files don't
     freeze live viewport edits.
  3. Caches completed files on disk per room (`<temp>/stagesync_cache/<room>/`),
     surviving reconnects and keeping Blender RAM low.
  4. Respects the user's `auto_download_mb` threshold: small files auto-pull
     silently; oversized assets appear under "Large Assets Available" with a
     1-click Download button and auto-apply to waiting Blender data-blocks once done.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import math
import os
import tempfile
from typing import Any, Callable, Dict, List, Optional, Tuple

from .protocol import BLOB_CHUNK_SIZE, sha256_hex


@dataclass
class DeferredBlob:
    """Represents a large room asset waiting for the user to click Download (or in progress)."""

    blob_hash: str
    name: str
    size: int
    ext: str
    kind: str  # "image" | "font" | "sound" | "library"
    downloading: bool = False
    received_chunks: int = 0
    total_chunks: int = 1

    @property
    def size_mb(self) -> float:
        return self.size / (1024.0 * 1024.0)

    @property
    def progress_pct(self) -> int:
        if not self.downloading or self.total_chunks <= 0:
            return 0
        return min(99, int((self.received_chunks / self.total_chunks) * 100))


@dataclass
class _InboundBlobAssembly:
    blob_hash: str
    total_chunks: int
    meta: Dict[str, Any]
    chunks: Dict[int, bytes] = field(default_factory=dict)


class BlobCache:
    """Manages local per-room disk caching, chunked transfers, and deferred asset queues."""

    def __init__(self, room_name: str = "default") -> None:
        self.room_name = room_name
        self.cache_dir = self._make_cache_dir(room_name)
        # blob_hash -> local absolute file path (once cached on disk)
        self.paths: Dict[str, str] = {}
        # blob_hash -> metadata dict
        self.meta: Dict[str, Dict[str, Any]] = {}
        # Hashes already uploaded by this client during the current session
        self.uploaded: set[str] = set()
        # Hashes currently waiting for user click or downloading in background
        self.deferred: Dict[str, DeferredBlob] = {}
        # In-flight chunked downloads keyed by blob_hash
        self._inbound: Dict[str, _InboundBlobAssembly] = {}
        # Entities waiting on a blob hash to finish downloading before they can apply
        # blob_hash -> list of (entity_type, entity_id, data_dict, binary)
        self.pending_entities: Dict[str, List[Tuple[str, str, Dict[str, Any], bytes]]] = {}

    @staticmethod
    def _make_cache_dir(room_name: str) -> str:
        slug = hashlib.sha256((room_name or "default").encode("utf-8")).hexdigest()[:12]
        path = os.path.join(tempfile.gettempdir(), "stagesync_cache", slug)
        os.makedirs(path, exist_ok=True)
        return path

    def reset_for_room(self, room_name: str) -> None:
        self.room_name = room_name
        self.cache_dir = self._make_cache_dir(room_name)
        self.paths.clear()
        self.meta.clear()
        self.uploaded.clear()
        self.deferred.clear()
        self._inbound.clear()
        self.pending_entities.clear()

    def _target_path(self, blob_hash: str, ext: str) -> str:
        clean_ext = ext if ext.startswith(".") else (f".{ext}" if ext else ".bin")
        # Keep extension strictly safe for filenames on Windows, macOS, and Linux
        safe_ext = "".join(ch for ch in clean_ext.lower() if ch.isalnum() or ch == ".")[:12] or ".bin"
        return os.path.join(self.cache_dir, f"{blob_hash}{safe_ext}")

    def get_cached_path(self, blob_hash: str, ext: str = "") -> Optional[str]:
        """Return local disk path if this blob is already cached (memory map or prior session)."""
        if blob_hash in self.paths and os.path.isfile(self.paths[blob_hash]):
            return self.paths[blob_hash]
        if ext:
            candidate = self._target_path(blob_hash, ext)
            if os.path.isfile(candidate):
                self.paths[blob_hash] = candidate
                return candidate
        # Scan cache directory prefix match when extension wasn't provided
        if os.path.isdir(self.cache_dir):
            for fname in os.listdir(self.cache_dir):
                if fname.startswith(blob_hash):
                    full = os.path.join(self.cache_dir, fname)
                    if os.path.isfile(full):
                        self.paths[blob_hash] = full
                        return full
        return None

    def get_bytes(self, blob_hash: str, ext: str = "") -> Optional[bytes]:
        path = self.get_cached_path(blob_hash, ext)
        if not path:
            return None
        with open(path, "rb") as f:
            return f.read()

    def store_bytes(self, blob_hash: str, raw: bytes, meta: Dict[str, Any]) -> str:
        """Atomically persist raw asset bytes into the per-room disk cache."""
        ext = str(meta.get("ext", ".bin"))
        dest = self._target_path(blob_hash, ext)
        if not os.path.isfile(dest):
            tmp = f"{dest}.part"
            with open(tmp, "wb") as f:
                f.write(raw)
            os.replace(tmp, dest)
        self.paths[blob_hash] = dest
        self.meta[blob_hash] = dict(meta)
        self.uploaded.add(blob_hash)
        self.deferred.pop(blob_hash, None)
        return dest

    def send_chunked(
        self,
        raw: bytes,
        meta: Dict[str, Any],
        send_fn: Callable[[Dict[str, Any], bytes], Any],
    ) -> str:
        """
        Hash, cache locally, and stream a binary asset to the server in 1 MB chunks
        (if not already uploaded during this session). Returns the SHA-256 blob_hash.
        """
        blob_hash = sha256_hex(raw)
        if blob_hash in self.uploaded:
            return blob_hash

        self.store_bytes(blob_hash, raw, meta)
        total_size = len(raw)
        total_chunks = max(1, math.ceil(total_size / BLOB_CHUNK_SIZE))

        for idx in range(total_chunks):
            start = idx * BLOB_CHUNK_SIZE
            chunk = raw[start : start + BLOB_CHUNK_SIZE]
            send_fn(
                {
                    "type": "blob_put_chunk",
                    "blob_hash": blob_hash,
                    "index": idx,
                    "total": total_chunks,
                    "size": total_size,
                    "meta": meta if idx == 0 else {},
                },
                chunk,
            )
        return blob_hash

    def handle_announcement(
        self,
        blob_hash: str,
        size: int,
        meta: Dict[str, Any],
        auto_download_mb: float,
    ) -> bool:
        """
        Process a `blob_announce` from the server.
        Returns True if the client should immediately request `blob_get`, or False if
        already cached locally / deferred for user click.
        """
        ext = str(meta.get("ext", ".bin"))
        self.meta[blob_hash] = dict(meta)

        # Already on disk from an earlier session or our own upload -> zero download!
        if self.get_cached_path(blob_hash, ext) is not None:
            self.deferred.pop(blob_hash, None)
            return False

        limit_bytes = int(auto_download_mb * 1024 * 1024) if auto_download_mb > 0 else 0
        should_auto = (limit_bytes == 0) or (size <= limit_bytes)

        self.deferred[blob_hash] = DeferredBlob(
            blob_hash=blob_hash,
            name=str(meta.get("name", blob_hash[:10])),
            size=int(size),
            ext=ext,
            kind=str(meta.get("kind", "asset")),
            downloading=should_auto,
            total_chunks=max(1, math.ceil(max(1, size) / BLOB_CHUNK_SIZE)),
        )
        return should_auto

    def mark_download_started(self, blob_hash: str) -> None:
        item = self.deferred.get(blob_hash)
        if item is not None:
            item.downloading = True

    def receive_chunk(
        self,
        blob_hash: str,
        index: int,
        total: int,
        meta: Dict[str, Any],
        chunk: bytes,
    ) -> Optional[Tuple[str, Dict[str, Any]]]:
        """
        Collect one inbound `blob_chunk`. When all chunks arrive and SHA-256 matches,
        saves to disk cache and returns `(local_path, final_meta)`.
        """
        asm = self._inbound.get(blob_hash)
        if asm is None or asm.total_chunks != total:
            merged_meta = dict(self.meta.get(blob_hash, {}))
            merged_meta.update(meta)
            asm = _InboundBlobAssembly(blob_hash=blob_hash, total_chunks=total, meta=merged_meta)
            self._inbound[blob_hash] = asm
        elif meta:
            asm.meta.update(meta)

        asm.chunks[index] = chunk
        if blob_hash in self.deferred:
            self.deferred[blob_hash].downloading = True
            self.deferred[blob_hash].received_chunks = len(asm.chunks)
            self.deferred[blob_hash].total_chunks = total

        if len(asm.chunks) < asm.total_chunks:
            return None

        assembled = b"".join(asm.chunks[i] for i in range(asm.total_chunks))
        self._inbound.pop(blob_hash, None)
        if sha256_hex(assembled) != blob_hash:
            raise ValueError(f"Downloaded blob '{blob_hash[:12]}' failed SHA-256 check")

        local_path = self.store_bytes(blob_hash, assembled, asm.meta)
        return local_path, asm.meta

    def defer_entity_for_blob(
        self,
        blob_hash: str,
        entity_type: str,
        entity_id: str,
        data: Dict[str, Any],
        binary: bytes,
    ) -> None:
        """Remember an entity waiting for `blob_hash` so it auto-applies when download finishes."""
        lst = self.pending_entities.setdefault(blob_hash, [])
        # Deduplicate by (entity_type, entity_id) so only the latest revision is replayed.
        lst[:] = [e for e in lst if not (e[0] == entity_type and e[1] == entity_id)]
        lst.append((entity_type, entity_id, data, binary))

    def pop_pending_entities(self, blob_hash: str) -> List[Tuple[str, str, Dict[str, Any], bytes]]:
        return self.pending_entities.pop(blob_hash, [])
