"""Clean 3D Viewport N-Panel UI for StageSync v0.2.0 (Blender 5.3)."""

from __future__ import annotations

import bpy

from ..core.p2p import find_dumbpipe_binary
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
        if mgr.is_p2p and mgr.invite_link:
            copy_row = box.row(align=True)
            copy_row.scale_y = 1.15
            copy_row.operator("stagesync.copy_invite", text="Copy P2P Invite Link", icon="COPYDOWN")
        elif mgr.is_hosting:
            box.label(text=f"Hosting LAN server on port {s.port}", icon="NETWORK_DRIVE")

        if mgr.last_error:
            err_row = box.row()
            err_row.alert = True
            err_row.label(text=mgr.last_error[:64], icon="ERROR")

        # 2. Disconnected: P2P Invite Link OR Direct/LAN Server Form
        if not mgr.is_connected and not mgr.client.is_running:
            col = layout.column(align=True)
            col.prop(s, "user_name")
            col.prop(s, "user_color")
            col.separator()

            mode_row = layout.row(align=True)
            mode_row.prop(s, "connection_mode", expand=True)

            if s.connection_mode == "P2P":
                p2p_box = layout.box()
                if find_dumbpipe_binary() is None:
                    warn = p2p_box.row()
                    warn.alert = True
                    warn.label(text="Iroh P2P binary missing (use OS zip)", icon="ERROR")
                p2p_box.prop(s, "room_name")
                p2p_box.prop(s, "room_password")
                p2p_box.prop(s, "viewer_only")

                host_row = p2p_box.row()
                host_row.scale_y = 1.3
                host_row.operator("stagesync.host_p2p", text="Host P2P Room & Copy Link", icon="WORLD")

                p2p_box.separator()
                p2p_box.prop(s, "invite_link")
                join_row = p2p_box.row(align=True)
                join_row.scale_y = 1.2
                op_paste = join_row.operator("stagesync.join_p2p", text="Paste & Join", icon="PASTEDOWN")
                op_paste.use_clipboard = True
                op_join = join_row.operator("stagesync.join_p2p", text="Join Link", icon="URL")
                op_join.use_clipboard = False
            else:
                lan_box = layout.box()
                lan_box.prop(s, "host")
                lan_box.prop(s, "port")
                lan_box.prop(s, "room_name")
                lan_box.prop(s, "room_password")
                lan_box.prop(s, "viewer_only")

                btn_row = lan_box.row(align=True)
                btn_row.scale_y = 1.25
                btn_row.operator("stagesync.host_room", icon="PLAY")
                btn_row.operator("stagesync.connect", icon="URL")

        # 3. Connected: Session Controls, Live Role Toggle, Collaborators & Large Assets
        else:
            row = layout.row(align=True)
            row.scale_y = 1.25
            pause_label = "Resume" if mgr.is_paused else "Pause"
            pause_icon = "PLAY" if mgr.is_paused else "PAUSE"
            row.operator("stagesync.toggle_pause", text=pause_label, icon=pause_icon)
            row.operator("stagesync.disconnect", text="Leave", icon="X")

            # Live Role Switcher: let any collaborator watch read-only or toggle editing on live!
            role_row = layout.row(align=True)
            role_row.scale_y = 1.15
            if s.viewer_only:
                role_row.operator(
                    "stagesync.toggle_viewer_only",
                    text="Viewer-Only (Click to Edit)",
                    icon="HIDE_OFF",
                )
            else:
                role_row.operator(
                    "stagesync.toggle_viewer_only",
                    text="Can Edit (Click for View-Only)",
                    icon="GREASEPENCIL",
                )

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

            # Large Assets Available (> auto_download_mb) — 1-click download on demand!
            if mgr.blobs.deferred:
                dl_box = layout.box()
                hdr_row = dl_box.row(align=True)
                hdr_row.label(
                    text=f"Large Assets ({len(mgr.blobs.deferred)})",
                    icon="IMPORT",
                )
                op_all = hdr_row.operator("stagesync.download_blob", text="All", icon="SORT_ASC")
                op_all.blob_hash = "*"

                for b_hash, item in list(mgr.blobs.deferred.items())[:8]:
                    arow = dl_box.row(align=True)
                    label = f"{item.name[:20]} ({item.size_mb:.1f} MB)"
                    arow.label(text=label)
                    if item.downloading:
                        arow.label(text=f"{item.progress_pct}%")
                    else:
                        op_one = arow.operator("stagesync.download_blob", text="Get", icon="IMPORT")
                        op_one.blob_hash = b_hash

        # 4. Unsupported Data Notice (safe transparency)
        unsupported = mgr.count_unsupported_objects(context.scene)
        if unsupported > 0:
            note = layout.box()
            note.label(text=f"{unsupported} local-only object(s) (untouched)", icon="INFO")

        # 5. Ergonomics & Feature Toggles
        opt_box = layout.box()
        opt_box.prop(s, "show_presence")
        opt_box.prop(s, "use_soft_locks")
        opt_box.prop(s, "stream_mesh_edits")
        if s.stream_mesh_edits:
            opt_box.prop(s, "stream_mesh_max_verts")
        opt_box.prop(s, "sync_timeline")
        opt_box.prop(s, "auto_download_mb")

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
            sub.prop(s, "sync_fonts")
            sub.prop(s, "sync_sounds")
            sub.prop(s, "sync_libraries")
            if s.sync_libraries:
                sub.prop(s, "library_sync_mode")
            sub.prop(s, "sync_cameras_lights")
            sub.prop(s, "sync_actions")
            sub.prop(s, "sync_armatures")
            sub.prop(s, "sync_modifiers")
            sub.prop(s, "sync_grease_pencil")
