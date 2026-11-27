"""
Ordered handler registry for StageSync.

Contributors: to add a new synced data type, import your handler here and append
an instance in dependency order!
"""

from __future__ import annotations

from typing import Dict, List

from .actions import ActionHandler
from .armatures import ArmatureHandler
from .base import BaseSyncHandler
from .cameras_lights import CameraHandler, LightHandler
from .collections import CollectionHandler
from .grease_pencil import GreasePencilHandler
from .images import ImageHandler
from .materials import MaterialHandler
from .meshes import MeshHandler
from .modifiers import ModifierHandler
from .objects import ObjectHandler


def create_default_handlers() -> List[BaseSyncHandler]:
    """Return handlers in dependency-safe sync order matching `protocol.SYNC_ORDER`."""
    return [
        CollectionHandler(),
        ImageHandler(),
        MaterialHandler(),
        MeshHandler(),
        CameraHandler(),
        LightHandler(),
        ArmatureHandler(),
        GreasePencilHandler(),
        ActionHandler(),
        ObjectHandler(),
        ModifierHandler(),
    ]


def handlers_by_type(handlers: List[BaseSyncHandler]) -> Dict[str, BaseSyncHandler]:
    return {h.entity_type: h for h in handlers}
