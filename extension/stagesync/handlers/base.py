"""
Base class and shared context for all StageSync modular data-block handlers.

Contributor guide:
  To add real-time sync for a new Blender 5.3 data type, subclass `BaseSyncHandler`,
  implement the 5 abstract methods below, and register an instance in `handlers/__init__.py`.
  If your data type references external files (textures, fonts, audio, `.blend` libraries),
  use `ctx.publish_blob()` in `serialize()` and `ctx.resolve_blob_path()` in `apply()` —
  StageSync automatically handles chunking, SHA-256 deduplication, local disk caching,
  and deferred large-asset downloads for you!
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any, Callable, Dict, Iterable, Optional, Tuple

from ..core.blobs import BlobCache
from ..core.registry import SyncRegistry, ensure_uid


@dataclass
class SyncContext:
    """Shared context passed to every handler's `serialize`, `apply`, and `delete`."""

    scene: Any
    registry: SyncRegistry
    blobs: BlobCache
    settings: Any
    send_frame: Callable[[Dict[str, Any], bytes], Any]

    def publish_blob(self, raw: bytes, meta: Dict[str, Any]) -> str:
        """Hash, cache locally, and stream a binary file to the room in 1 MB chunks."""
        return self.blobs.send_chunked(raw, meta, self.send_frame)

    def resolve_blob_path(self, blob_hash: str, ext: str = "") -> Optional[str]:
        """Return the local cached path for `blob_hash`, or None if still downloading/deferred."""
        if not blob_hash:
            return None
        return self.blobs.get_cached_path(blob_hash, ext)


def find_datablock_by_uid(collection: Iterable[Any], uid: str) -> Optional[Any]:
    """Locate a Blender ID block by its Blender 5.3 native `stagesync_uid` attribute."""
    for item in collection:
        if getattr(item, "stagesync_uid", "") == uid:
            return item
    return None


class BaseSyncHandler(ABC):
    """Abstract base interface for one Blender data-block sync handler."""

    entity_type: str = ""
    pref_flag: str = ""

    def is_enabled(self, settings: Any) -> bool:
        """Check whether the user enabled this data category in the StageSync panel."""
        if not self.pref_flag or settings is None:
            return True
        return bool(getattr(settings, self.pref_flag, True))

    def get_uid(self, item: Any) -> str:
        return ensure_uid(item)

    @abstractmethod
    def iter_local(self, ctx: SyncContext) -> Iterable[Any]:
        """Yield all local Blender data-blocks of this type eligible for sync."""

    @abstractmethod
    def find_by_uid(self, uid: str) -> Optional[Any]:
        """Find an existing Blender data-block matching `uid`, or return None."""

    @abstractmethod
    def serialize(self, item: Any, ctx: SyncContext) -> Optional[Tuple[Dict[str, Any], bytes]]:
        """Serialize a Blender data-block into `(json_dict, optional_binary_bytes)`."""

    @abstractmethod
    def apply(self, uid: str, data: Dict[str, Any], binary: bytes, ctx: SyncContext) -> Optional[Any]:
        """Create or update the Blender data-block identified by `uid`."""

    @abstractmethod
    def delete(self, uid: str, ctx: SyncContext) -> None:
        """Delete the Blender data-block identified by `uid` if it exists."""
