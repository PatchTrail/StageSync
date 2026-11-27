"""Blender 5.3 PropertyGroup for StageSync UI settings."""

from __future__ import annotations

import getpass
import bpy
from bpy.props import BoolProperty, FloatProperty, FloatVectorProperty, IntProperty, StringProperty


class StageSyncSettings(bpy.types.PropertyGroup):
    # Connection & Room
    host: StringProperty(
        name="Server IP / Host",
        description="Hostname or IP address of the StageSync room server",
        default="127.0.0.1",
    )
    port: IntProperty(
        name="Port",
        description="TCP port of the StageSync server",
        default=8765,
        min=1024,
        max=65535,
    )
    room_name: StringProperty(
        name="Room",
        description="Room name to create or join",
        default="studio",
    )
    room_password: StringProperty(
        name="Password",
        description="Optional room password",
        default="",
        subtype="PASSWORD",
    )
    user_name: StringProperty(
        name="Your Name",
        description="Display name shown to teammates in the viewport",
        default=getpass.getuser()[:24] or "Artist",
    )
    user_color: FloatVectorProperty(
        name="Color",
        description="Viewport frustum & lock highlight color",
        subtype="COLOR",
        size=3,
        min=0.0,
        max=1.0,
        default=(0.20, 0.72, 1.0),
    )
    viewer_only: BoolProperty(
        name="Viewer-Only Mode",
        description="Watch and fly around live without modifying the shared scene",
        default=False,
    )

    # Collaboration Ergonomics
    show_presence: BoolProperty(
        name="Show Teammate Viewports",
        description="Display collaborator camera cones, names, and locked object boxes",
        default=True,
    )
    use_soft_locks: BoolProperty(
        name="Soft Object Locking",
        description="Automatically soft-lock selected objects so teammates don't overwrite your edits",
        default=True,
    )
    sync_timeline: BoolProperty(
        name="Sync Timeline Frame",
        description="Follow teammates' current timeline frame",
        default=False,
    )

    # Per-Handler Sync Toggles (isolated so users can customize or toggle any category)
    show_sync_options: BoolProperty(name="Sync Options", default=False)
    sync_collections: BoolProperty(name="Collections & Hierarchy", default=True)
    sync_objects: BoolProperty(name="Objects & Transforms", default=True)
    sync_meshes: BoolProperty(name="Meshes & UVs", default=True)
    sync_materials: BoolProperty(name="Materials & Shaders", default=True)
    sync_images: BoolProperty(name="Auto-Send Texture Images", default=True)
    max_image_mb: FloatProperty(
        name="Max Texture Size (MB)",
        description="Skip auto-sending individual image files larger than this limit",
        default=25.0,
        min=1.0,
        max=60.0,
    )
    sync_cameras_lights: BoolProperty(name="Cameras & Lights", default=True)
    sync_actions: BoolProperty(name="Animation (Slotted Actions)", default=True)
    sync_armatures: BoolProperty(name="Armatures & Pose Bones", default=True)
    sync_modifiers: BoolProperty(name="Modifiers", default=True)
    sync_grease_pencil: BoolProperty(name="Grease Pencil v3", default=True)
