"""
Base class for all StageSync modular data-block handlers.

To add sync support for a new Blender 5.3 data type, subclass `BaseSyncHandler`,
implement the 5 methods below, and register it in `handlers/__init__.py`.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any, Callable, Dict, Iterable, Optional, Tuple

from ..core.registry import SyncRegistry, ensure_uid


@dataclass
class SyncContext:
    """Shared context passed to every handler's serialize / apply / delete methods."""

    scene: Any
    registry: SyncRegistry
    settings: Any
    send_blob: Callable[[str, Dict[str, Any], bytes], None]


def find_datablock_by_uid(collection: Iterable[Any], uid: str) -> Optional[Any]:
    for item in collection:
        if getattr(item, "stagesync_uid", "") == uid:
            return item
    return None


class BaseSyncHandler(ABC):
    entity_type: str = ""
    pref_flag: str = ""

    def is_enabled(self, settings: Any) -> bool:
        if not self.pref_flag or settings is None:
            return True
        return bool(getattr(settings, self.pref_flag, True))

    def get_uid(self, item: Any) -> str:
        return ensure_uid(item)

    @abstractmethod
    def iter_local(self, ctx: SyncContext) -> Iterable[Any]:
        """Yield all local Blender data-blocks of this type that should be synced."""

    @abstractmethod
    def find_by_uid(self, uid: str) -> Optional[Any]:
        """Find an existing Blender data-block matching `uid`, or return None."""

    @abstractmethod
    def serialize(self, item: Any, ctx: SyncContext) -> Optional[Tuple[Dict[str, Any], bytes]]:
        """Serialize a Blender data-block into (json_dict, optional_binary_bytes)."""

    @abstractmethod
    def apply(self, uid: str, data: Dict[str, Any], binary: bytes, ctx: SyncContext) -> Optional[Any]:
        """Create or update the Blender data-block identified by `uid`."""

    @abstractmethod
    def delete(self, uid: str, ctx: SyncContext) -> None:
        """Delete the Blender data-block identified by `uid` if it exists."""
