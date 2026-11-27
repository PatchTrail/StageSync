"""
Ordered handler registry for StageSync (v0.2.0).

Contributors: to add a new synced data type, import your handler here and insert
an instance in dependency order matching `protocol.SYNC_ORDER`.
"""

from __future__ import annotations

from typing import Dict, List

from .actions import ActionHandler
from .armatures import ArmatureHandler
from .base import BaseSyncHandler
from .cameras_lights import CameraHandler, LightHandler
from .collections import CollectionHandler
from .fonts import FontHandler, TextCurveHandler
from .grease_pencil import GreasePencilHandler
from .images import ImageHandler
from .libraries import LibraryHandler
from .materials import MaterialHandler
from .meshes import MeshHandler
from .modifiers import ModifierHandler
from .objects import ObjectHandler
from .sounds import SoundHandler


def create_default_handlers() -> List[BaseSyncHandler]:
    """Return handlers in dependency-safe order (assets -> data-blocks -> objects -> modifiers)."""
    return [
        CollectionHandler(),
        LibraryHandler(),
        FontHandler(),
        ImageHandler(),
        SoundHandler(),
        MaterialHandler(),
        MeshHandler(),
        TextCurveHandler(),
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
