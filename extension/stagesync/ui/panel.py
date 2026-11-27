"""Clean 3D Viewport N-Panel UI for StageSync (Blender 5.3)."""

from __future__ import annotations

import bpy

from ..core.sync_manager import get_manager


class STAGESYNC_PT_main(bpy.types.Panel):
    bl_label = "StageSync"
    bl_idname = "STAGESYNC_PT_main"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "StageSync"

    def draw(self, context: bpy.types.Context) -> None:
        layout = self.layout
        s = context.window_manager.stagesync
        mgr = get_manager()

        # 1. Status Header
        box = layout.box()
        row = box.row(align=True)
        icon = "RADIOBUT_ON" if mgr.is_connected else "RADIOBUT_OFF"
        row.label(text=mgr.status_message, icon=icon)
        if mgr.is_hosting:
            box.label(text=f"Hosting locally on port {s.port}", icon="NETWORK_DRIVE")
        if mgr.last_error:
            err_row = box.row()
            err_row.alert = True
            err_row.label(text=mgr.last_error[:64], icon="ERROR")

        # 2. Connection Form / Live Session Controls
        if not mgr.is_connected and not mgr.client.is_running:
            col = layout.column(align=True)
            col.prop(s, "user_name")
            col.prop(s, "user_color")
            col.separator()
            col.prop(s, "host")
            col.prop(s, "port")
            col.prop(s, "room_name")
            col.prop(s, "room_password")
            col.prop(s, "viewer_only")
            col.separator()

            btn_row = layout.row(align=True)
            btn_row.scale_y = 1.3
            btn_row.operator("stagesync.host_room", icon="PLAY")
            btn_row.operator("stagesync.connect", icon="URL")
        else:
            row = layout.row(align=True)
            row.scale_y = 1.25
            pause_label = "Resume" if mgr.is_paused else "Pause"
            pause_icon = "PLAY" if mgr.is_paused else "PAUSE"
            row.operator("stagesync.toggle_pause", text=pause_label, icon=pause_icon)
            row.operator("stagesync.disconnect", text="Leave", icon="X")

            row2 = layout.row(align=True)
            row2.operator("stagesync.resync", icon="FILE_REFRESH")
            if not s.viewer_only:
                row2.operator("stagesync.push_scene", icon="EXPORT")

            # Collaborators Roster
            peer_box = layout.box()
            peer_box.label(text=f"Collaborators ({len(mgr.peers)})", icon="COMMUNITY")
            for cid, peer in mgr.peers.items():
                prow = peer_box.row(align=True)
                tag = peer.get("name", cid[:6])
                if cid == mgr.client_id:
                    tag += " (You)"
                elif peer.get("viewer_only"):
                    tag += " (Viewer)"
                prow.label(text=tag, icon="USER")
                if cid != mgr.client_id:
                    op = prow.operator("stagesync.jump_to_peer", text="", icon="VIEW_CAMERA")
                    op.client_id = cid

            if mgr.locks:
                lock_box = layout.box()
                lock_box.label(text=f"Active Soft Locks ({len(mgr.locks)})", icon="LOCKED")

        # 3. Unsupported Data Notice (safe transparency)
        unsupported = mgr.count_unsupported_objects(context.scene)
        if unsupported > 0:
            note = layout.box()
            note.label(text=f"{unsupported} local-only object(s) (untouched)", icon="INFO")

        # 4. Ergonomics & Feature Toggles
        opt_box = layout.box()
        opt_box.prop(s, "show_presence")
        opt_box.prop(s, "use_soft_locks")
        opt_box.prop(s, "sync_timeline")

        hdr = opt_box.row()
        arrow = "TRIA_DOWN" if s.show_sync_options else "TRIA_RIGHT"
        hdr.prop(s, "show_sync_options", text="Synced Data Types", icon=arrow, emboss=False)
        if s.show_sync_options:
            sub = opt_box.column(align=True)
            sub.prop(s, "sync_collections")
            sub.prop(s, "sync_objects")
            sub.prop(s, "sync_meshes")
            sub.prop(s, "sync_materials")
            sub.prop(s, "sync_images")
            if s.sync_images:
                sub.prop(s, "max_image_mb")
            sub.prop(s, "sync_cameras_lights")
            sub.prop(s, "sync_actions")
            sub.prop(s, "sync_armatures")
            sub.prop(s, "sync_modifiers")
            sub.prop(s, "sync_grease_pencil")
