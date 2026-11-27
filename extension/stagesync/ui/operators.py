"""
Blender operators for StageSync v0.2.0:
  - 1-click Iroh P2P hosting + clipboard invite links
  - 1-click Paste & Join P2P invite
  - Direct / LAN room hosting & joining
  - On-demand download of deferred large assets (> auto_download_mb)
  - Pause/Resume, Resync, Push Scene, and Jump to Teammate's View
"""

from __future__ import annotations

import bpy
from bpy.props import StringProperty
from mathutils import Matrix, Vector

from ..core.sync_manager import get_manager


class STAGESYNC_OT_host_p2p(bpy.types.Operator):
    bl_idname = "stagesync.host_p2p"
    bl_label = "Host P2P Room"
    bl_description = "Host an encrypted Iroh P2P room and copy a shareable invite link to your clipboard"

    def execute(self, context: bpy.types.Context) -> set[str]:
        s = context.window_manager.stagesync
        mgr = get_manager()
        try:
            link = mgr.host_p2p_room(
                room=s.room_name,
                user_name=s.user_name,
                color=tuple(s.user_color),
                password=s.room_password,
            )
            context.window_manager.clipboard = link
            self.report({"INFO"}, "P2P room live! Invite link copied to clipboard.")
            return {"FINISHED"}
        except Exception as exc:
            self.report({"ERROR"}, f"Could not host P2P room: {exc}")
            return {"CANCELLED"}


class STAGESYNC_OT_copy_invite(bpy.types.Operator):
    bl_idname = "stagesync.copy_invite"
    bl_label = "Copy Invite Link"
    bl_description = "Copy the current P2P invite link to your clipboard to share with teammates"

    def execute(self, context: bpy.types.Context) -> set[str]:
        mgr = get_manager()
        if not mgr.invite_link:
            self.report({"WARNING"}, "No active P2P invite link")
            return {"CANCELLED"}
        context.window_manager.clipboard = mgr.invite_link
        self.report({"INFO"}, "Invite link copied to clipboard!")
        return {"FINISHED"}


class STAGESYNC_OT_join_p2p(bpy.types.Operator):
    bl_idname = "stagesync.join_p2p"
    bl_label = "Join Invite Link"
    bl_description = "Connect directly P2P to the Host using the invite link"

    use_clipboard: bpy.props.BoolProperty(default=False)

    def execute(self, context: bpy.types.Context) -> set[str]:
        s = context.window_manager.stagesync
        mgr = get_manager()
        link = context.window_manager.clipboard.strip() if self.use_clipboard else s.invite_link.strip()
        if self.use_clipboard and link:
            s.invite_link = link
        try:
            room = mgr.join_p2p_invite(
                invite_text=link,
                user_name=s.user_name,
                color=tuple(s.user_color),
                password=s.room_password,
                viewer_only=s.viewer_only,
            )
            self.report({"INFO"}, f"Connecting P2P to room '{room}'...")
            return {"FINISHED"}
        except Exception as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}


class STAGESYNC_OT_host_room(bpy.types.Operator):
    bl_idname = "stagesync.host_room"
    bl_label = "Host LAN Room"
    bl_description = "Start a local LAN/TCP StageSync room server inside Blender"

    def execute(self, context: bpy.types.Context) -> set[str]:
        s = context.window_manager.stagesync
        mgr = get_manager()
        try:
            mgr.host_and_connect(
                port=s.port,
                room=s.room_name,
                user_name=s.user_name,
                color=tuple(s.user_color),
                password=s.room_password,
            )
            self.report({"INFO"}, f"Hosting LAN room '{s.room_name}' on port {s.port}")
            return {"FINISHED"}
        except Exception as exc:
            self.report({"ERROR"}, f"Could not host LAN room: {exc}")
            return {"CANCELLED"}


class STAGESYNC_OT_connect(bpy.types.Operator):
    bl_idname = "stagesync.connect"
    bl_label = "Join Server"
    bl_description = "Connect to an existing LAN or dedicated StageSync server"

    def execute(self, context: bpy.types.Context) -> set[str]:
        s = context.window_manager.stagesync
        mgr = get_manager()
        try:
            mgr.connect(
                host=s.host.strip() or "127.0.0.1",
                port=s.port,
                room=s.room_name,
                user_name=s.user_name,
                color=tuple(s.user_color),
                password=s.room_password,
                viewer_only=s.viewer_only,
            )
            self.report({"INFO"}, f"Connecting to {s.host}:{s.port} ({s.room_name})...")
            return {"FINISHED"}
        except Exception as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}


class STAGESYNC_OT_disconnect(bpy.types.Operator):
    bl_idname = "stagesync.disconnect"
    bl_label = "Leave Room"
    bl_description = "Leave the StageSync room and cleanly stop any local P2P tunnel or server"

    def execute(self, context: bpy.types.Context) -> set[str]:
        get_manager().disconnect()
        self.report({"INFO"}, "Disconnected from StageSync")
        return {"FINISHED"}


class STAGESYNC_OT_toggle_pause(bpy.types.Operator):
    bl_idname = "stagesync.toggle_pause"
    bl_label = "Pause / Resume Sync"
    bl_description = "Temporarily pause outbound syncing while staying connected"

    def execute(self, context: bpy.types.Context) -> set[str]:
        mgr = get_manager()
        mgr.is_paused = not mgr.is_paused
        self.report({"INFO"}, f"StageSync {'paused' if mgr.is_paused else 'resumed'}")
        return {"FINISHED"}


class STAGESYNC_OT_toggle_viewer_only(bpy.types.Operator):
    bl_idname = "stagesync.toggle_viewer_only"
    bl_label = "Toggle Viewer-Only / Can Edit"
    bl_description = "Switch live between watching (read-only) and editing the shared scene without reconnecting"

    def execute(self, context: bpy.types.Context) -> set[str]:
        s = context.window_manager.stagesync
        new_state = not s.viewer_only
        get_manager().set_viewer_only(new_state)
        mode_msg = "Viewer-Only (read-only)" if new_state else "Editing enabled"
        self.report({"INFO"}, f"StageSync role: {mode_msg}")
        return {"FINISHED"}


class STAGESYNC_OT_resync(bpy.types.Operator):
    bl_idname = "stagesync.resync"
    bl_label = "Resync Room"
    bl_description = "Pull the latest compacted snapshot from the StageSync room"

    def execute(self, context: bpy.types.Context) -> set[str]:
        get_manager().request_resync()
        self.report({"INFO"}, "Requested fresh room snapshot")
        return {"FINISHED"}


class STAGESYNC_OT_push_scene(bpy.types.Operator):
    bl_idname = "stagesync.push_scene"
    bl_label = "Push Full Scene"
    bl_description = "Re-broadcast all enabled local scene items to the room"

    def execute(self, context: bpy.types.Context) -> set[str]:
        get_manager().push_full_scene_now()
        self.report({"INFO"}, "Pushed full scene to room")
        return {"FINISHED"}


class STAGESYNC_OT_download_blob(bpy.types.Operator):
    bl_idname = "stagesync.download_blob"
    bl_label = "Download Large Asset"
    bl_description = "Download this large asset (HDRI, video, audio, or linked .blend) on demand"

    blob_hash: StringProperty(default="")

    def execute(self, context: bpy.types.Context) -> set[str]:
        mgr = get_manager()
        if self.blob_hash == "*":
            mgr.request_all_deferred_blobs()
            self.report({"INFO"}, "Downloading all large assets...")
        elif self.blob_hash:
            mgr.request_deferred_blob(self.blob_hash)
            self.report({"INFO"}, "Downloading asset...")
        return {"FINISHED"}


class STAGESYNC_OT_jump_to_peer(bpy.types.Operator):
    bl_idname = "stagesync.jump_to_peer"
    bl_label = "Jump to Teammate's View"
    bl_description = "Move your 3D Viewport camera to match this teammate's view"

    client_id: StringProperty(default="")

    def execute(self, context: bpy.types.Context) -> set[str]:
        mgr = get_manager()
        pres = mgr.peer_presence.get(self.client_id)
        if not pres or not pres.get("view_matrix"):
            self.report({"INFO"}, "No viewport camera received from this teammate yet")
            return {"CANCELLED"}
        rv3d = getattr(context.space_data, "region_3d", None)
        if rv3d is None:
            return {"CANCELLED"}
        inv_mat = Matrix(pres["view_matrix"])
        rv3d.view_matrix = inv_mat.inverted()
        look_at = pres.get("look_at")
        if look_at and len(look_at) == 3:
            rv3d.view_location = Vector(look_at)
        return {"FINISHED"}


OPERATORS = (
    STAGESYNC_OT_host_p2p,
    STAGESYNC_OT_copy_invite,
    STAGESYNC_OT_join_p2p,
    STAGESYNC_OT_host_room,
    STAGESYNC_OT_connect,
    STAGESYNC_OT_disconnect,
    STAGESYNC_OT_toggle_pause,
    STAGESYNC_OT_toggle_viewer_only,
    STAGESYNC_OT_resync,
    STAGESYNC_OT_push_scene,
    STAGESYNC_OT_download_blob,
    STAGESYNC_OT_jump_to_peer,
)
