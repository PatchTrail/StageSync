"""Blender operators for hosting, joining, pausing, resyncing, and jumping to teammate views."""

from __future__ import annotations

import bpy
from bpy.props import StringProperty
from mathutils import Matrix, Vector

from ..core.sync_manager import get_manager


class STAGESYNC_OT_host_room(bpy.types.Operator):
    bl_idname = "stagesync.host_room"
    bl_label = "Host Room"
    bl_description = "Start a local StageSync room server inside Blender and join immediately"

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
            self.report({"INFO"}, f"Hosting StageSync room '{s.room_name}' on port {s.port}")
            return {"FINISHED"}
        except Exception as exc:
            self.report({"ERROR"}, f"Could not host room: {exc}")
            return {"CANCELLED"}


class STAGESYNC_OT_connect(bpy.types.Operator):
    bl_idname = "stagesync.connect"
    bl_label = "Join Room"
    bl_description = "Connect to an existing StageSync server and join the specified room"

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
    bl_label = "Disconnect"
    bl_description = "Leave the StageSync room (and stop embedded server if hosting)"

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
        state = "paused" if mgr.is_paused else "resumed"
        self.report({"INFO"}, f"StageSync {state}")
        return {"FINISHED"}


class STAGESYNC_OT_resync(bpy.types.Operator):
    bl_idname = "stagesync.resync"
    bl_label = "Resync Room"
    bl_description = "Pull the latest compacted snapshot from the StageSync room server"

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
    STAGESYNC_OT_host_room,
    STAGESYNC_OT_connect,
    STAGESYNC_OT_disconnect,
    STAGESYNC_OT_toggle_pause,
    STAGESYNC_OT_resync,
    STAGESYNC_OT_push_scene,
    STAGESYNC_OT_jump_to_peer,
)
