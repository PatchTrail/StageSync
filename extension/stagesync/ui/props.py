"""Blender 5.3 PropertyGroup for StageSync v0.2.0 UI settings."""

from __future__ import annotations

import getpass
import bpy
from bpy.props import (
    BoolProperty,
    EnumProperty,
    FloatProperty,
    FloatVectorProperty,
    IntProperty,
    StringProperty,
)


class StageSyncSettings(bpy.types.PropertyGroup):
    # --- Connection Mode ---
    connection_mode: EnumProperty(
        name="Mode",
        description="Choose Direct P2P Invite Links (internet, zero setup) or a Direct LAN / Dedicated Server",
        items=(
            ("P2P", "P2P Invite Link", "Connect directly over the internet via Iroh P2P (no IP or router setup)"),
            ("DIRECT", "Direct / LAN Server", "Connect to a local network or standalone dedicated StageSync server"),
        ),
        default="P2P",
    )

    # P2P Invite Link input
    invite_link: StringProperty(
        name="Invite Link",
        description="Paste a stagesync://p2p/... invite link shared by the Host",
        default="",
    )

    # Direct / LAN Server fields
    host: StringProperty(
        name="Server IP / Host",
        description="Hostname or IP address of a standalone StageSync server",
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
        description="Room name to host or join",
        default="studio",
    )
    room_password: StringProperty(
        name="Password (Optional)",
        description="Leave blank for 1-click invite links, or set a password for extra protection",
        default="",
        subtype="PASSWORD",
    )

    # Identity & Role
    user_name: StringProperty(
        name="Your Name",
        description="Display name shown to teammates in the 3D Viewport",
        default=getpass.getuser()[:24] or "Artist",
    )
    user_color: FloatVectorProperty(
        name="Color",
        description="Viewport camera frustum & soft-lock highlight color",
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
        description="Draw collaborator camera cones, floating names, and locked object outlines",
        default=True,
    )
    use_soft_locks: BoolProperty(
        name="Soft Object Locking",
        description="Soft-lock selected objects automatically so teammates don't overwrite your edits",
        default=True,
    )
    stream_mesh_edits: BoolProperty(
        name="Stream Mesh Edits Live",
        description="Broadcast your Edit Mode vertex/face changes in real time so teammates in Object Mode or Viewer-Only mode can watch as you model",
        default=True,
    )
    stream_mesh_max_verts: IntProperty(
        name="Live-Stream Max Verts",
        description="Meshes above this vertex count fall back to syncing when exiting Edit Mode so heavy sculpts stay smooth",
        default=50000,
        min=1000,
        max=500000,
    )
    sync_timeline: BoolProperty(
        name="Sync Timeline Frame",
        description="Follow teammates' current timeline frame",
        default=False,
    )

    # Large Asset Streaming Controls
    auto_download_mb: FloatProperty(
        name="Auto-Download Limit (MB)",
        description="Assets up to this size download automatically; larger files show a 1-click Download button (0 = auto-download all)",
        default=25.0,
        min=0.0,
        max=2048.0,
    )
    library_sync_mode: EnumProperty(
        name="Linked .blend Mode",
        description="How external linked .blend asset libraries are shared across Windows, macOS, and Linux",
        items=(
            ("AUTO_SYNC", "Auto-Sync Files", "Transfer linked .blend files into the local room cache and remap OS paths automatically"),
            ("SHARED_FOLDER", "Shared Folder", "Normalize relative // paths across OSes for teams using Drive/Dropbox/Syncthing"),
        ),
        default="AUTO_SYNC",
    )

    # Per-Handler Sync Toggles
    show_sync_options: BoolProperty(name="Synced Data Types", default=False)
    sync_collections: BoolProperty(name="Collections & Hierarchy", default=True)
    sync_objects: BoolProperty(name="Objects & Transforms", default=True)
    sync_meshes: BoolProperty(name="Meshes & UVs", default=True)
    sync_materials: BoolProperty(name="Materials & Shaders", default=True)
    sync_images: BoolProperty(name="Textures, HDRIs & Movies", default=True)
    sync_fonts: BoolProperty(name="Custom Fonts & 3D Text", default=True)
    sync_sounds: BoolProperty(name="Audio / Sound Clips", default=True)
    sync_libraries: BoolProperty(name="Linked .blend Libraries", default=True)
    sync_cameras_lights: BoolProperty(name="Cameras & Lights", default=True)
    sync_actions: BoolProperty(name="Animation (Slotted Actions)", default=True)
    sync_armatures: BoolProperty(name="Armatures & Pose Bones", default=True)
    sync_modifiers: BoolProperty(name="Modifiers", default=True)
    sync_grease_pencil: BoolProperty(name="Grease Pencil v3", default=True)
