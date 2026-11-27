"""
StageSync v0.3.0 — Free, Open-Source Real-Time Collaboration Extension for Blender 5.3+.

Features direct internet P2P via Iroh (`dumbpipe`), real-time Edit Mode mesh streaming
for Object-Mode & Viewer-Only teammates, live View-Only <-> Edit role switching,
and full cross-OS scene & asset synchronization.
Licensed under GPL-3.0-or-later (bundled protocol/room/server under MIT; Iroh dumbpipe MIT/Apache-2.0).
"""

from __future__ import annotations

import bpy
from bpy.props import PointerProperty, StringProperty

from .core.sync_manager import get_manager
from .ui.operators import OPERATORS
from .ui.panel import STAGESYNC_PT_main
from .ui.props import StageSyncSettings
from .viewport.overlay import register_overlay, unregister_overlay


_CLASSES = (
    StageSyncSettings,
    *OPERATORS,
    STAGESYNC_PT_main,
)


def register() -> None:
    for cls in _CLASSES:
        bpy.utils.register_class(cls)

    bpy.types.WindowManager.stagesync = PointerProperty(type=StageSyncSettings)
    # Blender 5.3 native typed ID properties (zero legacy dict-style bpy.props access):
    #   - stagesync_uid       : stable UUID surviving object renames across all ID types
    #   - stagesync_blob_hash : SHA-256 hash of synced Image / Font / Sound / Library file
    bpy.types.ID.stagesync_uid = StringProperty(name="StageSync UID", default="")
    bpy.types.ID.stagesync_blob_hash = StringProperty(name="StageSync Blob Hash", default="")
    register_overlay()


def unregister() -> None:
    get_manager().disconnect()
    unregister_overlay()

    if hasattr(bpy.types.ID, "stagesync_blob_hash"):
        del bpy.types.ID.stagesync_blob_hash
    if hasattr(bpy.types.ID, "stagesync_uid"):
        del bpy.types.ID.stagesync_uid
    if hasattr(bpy.types.WindowManager, "stagesync"):
        del bpy.types.WindowManager.stagesync

    for cls in reversed(_CLASSES):
        bpy.utils.unregister_class(cls)
