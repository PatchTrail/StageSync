"""
StageSync Blender Sync Coordinator (v0.2.0).

Orchestrates:
  - Direct P2P internet rooms via Iroh (`dumbpipe`) with shareable invite links
  - Direct LAN / dedicated server connections
  - Chunked binary asset streaming, local per-room caching, and deferred large-asset pulls
  - Dependency-ordered sync across all 15 modular Blender 5.3 handlers with echo-loop guard
  - Soft object locking and real-time viewport presence
"""

from __future__ import annotations

import logging
import time
from typing import Any, Dict, List, Optional, Set, Tuple

import bpy

from ..handlers import create_default_handlers, handlers_by_type
from ..handlers.base import SyncContext
from ..handlers.objects import SUPPORTED_OBJECT_TYPES
from .blobs import BlobCache
from .client import StageSyncClient
from .p2p import IrohP2PBridge, decode_invite_link, encode_invite_link
from .registry import SyncRegistry, ensure_uid, payload_digest
from .server import ThreadedStageSyncServer


log = logging.getLogger("stagesync.manager")


class SyncManager:
    """Singleton controller bridging Blender's main thread and StageSync networking."""

    def __init__(self) -> None:
        self.server: Optional[ThreadedStageSyncServer] = None
        self.p2p = IrohP2PBridge()
        self.client = StageSyncClient()
        self.registry = SyncRegistry()
        self.blobs = BlobCache()
        self.handlers = create_default_handlers()
        self.handler_map = handlers_by_type(self.handlers)

        self.is_hosting: bool = False
        self.is_p2p: bool = False
        self.is_connected: bool = False
        self.is_paused: bool = False
        self.status_message: str = "Disconnected"
        self.last_error: str = ""
        self.room_name: str = ""
        self.client_id: str = ""
        self.invite_link: str = ""

        # Live collaborator state
        self.peers: Dict[str, Dict[str, Any]] = {}
        self.locks: Dict[str, str] = {}
        self.peer_presence: Dict[str, Dict[str, Any]] = {}

        # Internal sync bookkeeping
        self._my_locked_uids: Set[str] = set()
        self._applying_remote: bool = False
        self._in_snapshot: bool = False
        self._snapshot_entity_count: int = 0
        self._dirty: bool = True
        self._last_scan_ts: float = 0.0
        self._last_presence_ts: float = 0.0
        self._timer_registered: bool = False
        self._depsgraph_hooked: bool = False
        # Latest remote upserts keyed by (entity_type, entity_id) so dependent items
        # (e.g. a Material waiting on a deferred Image) can cleanly re-link once downloaded.
        self._recent_remote_entities: Dict[Tuple[str, str], Tuple[Dict[str, Any], bytes]] = {}

    def _get_settings(self) -> Any:
        wm = getattr(bpy.context, "window_manager", None)
        return getattr(wm, "stagesync", None) if wm is not None else None

    # ------------------------------------------------------------------
    # LIFECYCLE: P2P HOST, P2P JOIN, LAN HOST, DIRECT JOIN, DISCONNECT
    # ------------------------------------------------------------------
    def host_p2p_room(
        self,
        room: str,
        user_name: str,
        color: Tuple[float, float, float],
        password: str = "",
    ) -> str:
        """
        Start an embedded local StageSync server + Iroh P2P tunnel, connect locally,
        and return a shareable `stagesync://p2p/...` invite link for teammates.
        """
        if not getattr(bpy.app, "online_access", True):
            raise RuntimeError(
                "Blender is in Offline Mode (Preferences -> System -> Allow Online Access is off)."
            )

        self.disconnect()
        # Bind embedded server strictly to localhost; external access enters via encrypted Iroh P2P.
        srv = ThreadedStageSyncServer(host="127.0.0.1", port=0)
        srv.start()
        self.server = srv
        try:
            ticket = self.p2p.start_host(srv.bound_port)
        except Exception:
            srv.stop()
            self.server = None
            raise

        self.is_hosting = True
        self.is_p2p = True
        self.invite_link = encode_invite_link(ticket, room, password_required=bool(password))
        self.connect(
            host="127.0.0.1",
            port=srv.bound_port,
            room=room,
            user_name=user_name,
            color=color,
            password=password,
            viewer_only=False,
            _preserve_host_state=True,
        )
        return self.invite_link

    def join_p2p_invite(
        self,
        invite_text: str,
        user_name: str,
        color: Tuple[float, float, float],
        password: str = "",
        viewer_only: bool = False,
    ) -> str:
        """
        Decode a `stagesync://p2p/...` invite link, open a local Iroh P2P tunnel to the
        Host, and join the room automatically. Returns the joined room name.
        """
        if not getattr(bpy.app, "online_access", True):
            raise RuntimeError(
                "Blender is in Offline Mode (Preferences -> System -> Allow Online Access is off)."
            )

        ticket, room_name, pw_req = decode_invite_link(invite_text)
        if pw_req and not password:
            raise RuntimeError("This invite requires a Room Password — enter it in the Password box first.")

        self.disconnect()
        local_port = self.p2p.start_client(ticket)
        self.is_p2p = True
        self.invite_link = invite_text.strip()
        self.connect(
            host="127.0.0.1",
            port=local_port,
            room=room_name,
            user_name=user_name,
            color=color,
            password=password,
            viewer_only=viewer_only,
            _preserve_host_state=True,
        )
        return room_name

    def host_and_connect(
        self,
        port: int,
        room: str,
        user_name: str,
        color: Tuple[float, float, float],
        password: str = "",
        bind_host: str = "0.0.0.0",
    ) -> None:
        """Start an embedded LAN/TCP StageSync server and join immediately."""
        self.disconnect()
        srv = ThreadedStageSyncServer(host=bind_host, port=port)
        srv.start()
        self.server = srv
        self.is_hosting = True
        self.is_p2p = False
        self.connect(
            host="127.0.0.1",
            port=srv.bound_port,
            room=room,
            user_name=user_name,
            color=color,
            password=password,
            viewer_only=False,
            _preserve_host_state=True,
        )

    def connect(
        self,
        host: str,
        port: int,
        room: str,
        user_name: str,
        color: Tuple[float, float, float],
        password: str = "",
        viewer_only: bool = False,
        _preserve_host_state: bool = False,
    ) -> None:
        is_local = host.strip().lower() in ("127.0.0.1", "localhost", "::1")
        if not is_local and not getattr(bpy.app, "online_access", True):
            raise RuntimeError(
                "Blender is in Offline Mode (Preferences -> System -> Allow Online Access is off)."
            )

        if not _preserve_host_state:
            self.disconnect()

        self.registry.clear()
        self.blobs.reset_for_room(room)
        self._recent_remote_entities.clear()
        self.peers.clear()
        self.locks.clear()
        self.peer_presence.clear()
        self._my_locked_uids.clear()
        self.last_error = ""
        self.is_paused = False
        self.room_name = room
        self.status_message = (
            f"Connecting P2P to '{room}'..." if self.is_p2p else f"Connecting to {host}:{port}..."
        )

        self.client.connect(
            host=host,
            port=port,
            room=room,
            user_name=user_name,
            color=color,
            password=password,
            viewer_only=viewer_only,
        )
        self._ensure_hooks()

    def disconnect(self) -> None:
        self._remove_hooks()
        if self.client.is_connected:
            try:
                self.client.send({"type": "lock_release", "entity_id": "*"})
            except Exception:
                pass
        self.client.disconnect()
        self.p2p.stop()
        if self.server is not None:
            self.server.stop()
            self.server = None
        self.is_hosting = False
        self.is_p2p = False
        self.is_connected = False
        self.is_paused = False
        self.client_id = ""
        self.invite_link = ""
        self.peers.clear()
        self.locks.clear()
        self.peer_presence.clear()
        self._my_locked_uids.clear()
        self.registry.clear()
        self._recent_remote_entities.clear()
        self.blobs.deferred.clear()
        self.blobs.pending_entities.clear()
        self.status_message = "Disconnected"
        self._redraw_viewports()

    def request_resync(self) -> None:
        if self.is_connected:
            self.client.send({"type": "resync_request"})

    def push_full_scene_now(self) -> None:
        if not self.is_connected or self.is_paused:
            return
        self.registry.digests.clear()
        self._dirty = True
        self._scan_and_push_local(force=True)

    def request_deferred_blob(self, blob_hash: str) -> None:
        """Manually pull a large asset that exceeded `auto_download_mb`."""
        if not self.is_connected or not blob_hash:
            return
        self.blobs.mark_download_started(blob_hash)
        self.client.send({"type": "blob_get", "blob_hash": blob_hash})
        self._redraw_viewports()

    def request_all_deferred_blobs(self) -> None:
        for b_hash, item in list(self.blobs.deferred.items()):
            if not item.downloading:
                self.request_deferred_blob(b_hash)

    def set_viewer_only(self, viewer_only: bool) -> None:
        """
        Switch the local participant live between Viewer-Only (read-only observer)
        and Can-Edit mode without disconnecting from the room.
        """
        settings = self._get_settings()
        if settings is not None:
            settings.viewer_only = bool(viewer_only)
        if viewer_only:
            self._my_locked_uids.clear()
        if self.is_connected:
            self.client.send({"type": "set_role", "viewer_only": bool(viewer_only)})
        self._redraw_viewports()

    # ------------------------------------------------------------------
    # BLENDER HOOKS (TIMER + DEPSGRAPH)
    # ------------------------------------------------------------------
    def _ensure_hooks(self) -> None:
        if not self._depsgraph_hooked:
            if self._on_depsgraph_update not in bpy.app.handlers.depsgraph_update_post:
                bpy.app.handlers.depsgraph_update_post.append(self._on_depsgraph_update)
            self._depsgraph_hooked = True
        if not self._timer_registered:
            bpy.app.timers.register(self._tick, first_interval=0.08, persistent=True)
            self._timer_registered = True

    def _remove_hooks(self) -> None:
        if self._depsgraph_hooked:
            if self._on_depsgraph_update in bpy.app.handlers.depsgraph_update_post:
                bpy.app.handlers.depsgraph_update_post.remove(self._on_depsgraph_update)
            self._depsgraph_hooked = False
        if self._timer_registered:
            try:
                if bpy.app.timers.is_registered(self._tick):
                    bpy.app.timers.unregister(self._tick)
            except Exception:
                pass
            self._timer_registered = False

    def _on_depsgraph_update(self, scene: Any, depsgraph: Any = None) -> None:
        if not self._applying_remote:
            self._dirty = True

    def _make_ctx(self) -> SyncContext:
        return SyncContext(
            scene=bpy.context.scene,
            registry=self.registry,
            blobs=self.blobs,
            settings=self._get_settings(),
            send_frame=self.client.send,
        )

    def _tick(self) -> Optional[float]:
        if not self.client.is_running and not self.is_connected:
            self._process_inbox()
            self._timer_registered = False
            return None

        self._process_inbox()

        if self.is_connected and not self.is_paused and not self._in_snapshot:
            now = time.monotonic()
            settings = self._get_settings()
            viewer_only = bool(getattr(settings, "viewer_only", False)) if settings else False

            active_obj = getattr(bpy.context, "active_object", None)
            in_live_edit = (
                active_obj is not None
                and getattr(active_obj, "mode", "OBJECT") == "EDIT"
                and bool(getattr(settings, "stream_mesh_edits", True)) if settings else False
            )
            scan_interval = 0.2 if in_live_edit else 0.45

            if not viewer_only and (self._dirty or (now - self._last_scan_ts) >= scan_interval):
                self._sync_soft_locks()
                self._scan_and_push_local(force=False)
                self._last_scan_ts = now
                self._dirty = False

            if (now - self._last_presence_ts) >= 0.2:
                self._broadcast_presence()
                self._last_presence_ts = now

        return 0.1

    # ------------------------------------------------------------------
    # INBOUND PROCESSING (REMOTE -> BLENDER)
    # ------------------------------------------------------------------
    def _process_inbox(self) -> None:
        frames = self.client.drain_inbox()
        if not frames:
            return
        ctx = self._make_ctx()
        need_redraw = False

        for frame in frames:
            mtype = frame.msg_type
            hdr = frame.header

            if mtype == "welcome":
                self.is_connected = True
                self.client_id = str(hdr.get("client_id", ""))
                self.room_name = str(hdr.get("room", self.room_name))
                self._update_peers(hdr.get("peers", []))
                self.locks = dict(hdr.get("locks", {}))
                mode_tag = "P2P" if self.is_p2p else "Room"
                self.status_message = f"{mode_tag} '{self.room_name}' ({len(self.peers)} online)"
                need_redraw = True

            elif mtype == "snapshot_begin":
                self._in_snapshot = True
                self._snapshot_entity_count = int(hdr.get("entity_count", 0))
                self.status_message = f"Syncing '{self.room_name}'..."

            elif mtype == "snapshot_end":
                self._in_snapshot = False
                mode_tag = "P2P" if self.is_p2p else "Room"
                self.status_message = f"{mode_tag} '{self.room_name}' ({len(self.peers)} online)"
                settings = self._get_settings()
                viewer_only = bool(getattr(settings, "viewer_only", False)) if settings else False
                if self._snapshot_entity_count == 0 and not viewer_only:
                    self._scan_and_push_local(force=True)
                need_redraw = True

            elif mtype == "blob_announce":
                b_hash = str(hdr.get("blob_hash", ""))
                size = int(hdr.get("size", 0))
                meta = hdr.get("meta") if isinstance(hdr.get("meta"), dict) else {}
                auto_mb = float(getattr(ctx.settings, "auto_download_mb", 25.0)) if ctx.settings else 25.0
                if b_hash and self.blobs.handle_announcement(b_hash, size, meta, auto_mb):
                    self.client.send({"type": "blob_get", "blob_hash": b_hash})
                need_redraw = True

            elif mtype == "blob_chunk":
                b_hash = str(hdr.get("blob_hash", ""))
                idx = int(hdr.get("index", 0))
                total = int(hdr.get("total", 1))
                meta = hdr.get("meta") if isinstance(hdr.get("meta"), dict) else {}
                try:
                    completed = self.blobs.receive_chunk(b_hash, idx, total, meta, frame.binary)
                except Exception as exc:
                    self.last_error = f"Asset download error: {exc}"
                    completed = None
                if completed is not None:
                    self._on_blob_ready(b_hash, ctx)
                need_redraw = True

            elif mtype == "blob_data":
                # Backwards-compatible single-frame blob delivery
                b_hash = str(hdr.get("blob_hash", ""))
                meta = hdr.get("meta") if isinstance(hdr.get("meta"), dict) else {}
                if b_hash and frame.binary:
                    self.blobs.store_bytes(b_hash, frame.binary, meta)
                    self._on_blob_ready(b_hash, ctx)
                    need_redraw = True

            elif mtype == "upsert":
                self._apply_remote_upsert(hdr, frame.binary, ctx)
                need_redraw = True

            elif mtype == "delete":
                self._apply_remote_delete(hdr, ctx)
                need_redraw = True

            elif mtype == "peers":
                self._update_peers(hdr.get("peers", []))
                self.locks = dict(hdr.get("locks", {}))
                left_id = hdr.get("left_client_id")
                if left_id:
                    self.peer_presence.pop(str(left_id), None)
                if self.is_connected:
                    mode_tag = "P2P" if self.is_p2p else "Room"
                    self.status_message = f"{mode_tag} '{self.room_name}' ({len(self.peers)} online)"
                need_redraw = True

            elif mtype == "locks_state":
                self.locks = dict(hdr.get("locks", {}))
                need_redraw = True

            elif mtype == "lock_denied":
                self.last_error = str(hdr.get("reason", "Object is locked by a teammate"))
                need_redraw = True

            elif mtype == "presence":
                sender = str(hdr.get("sender", ""))
                if sender and sender != self.client_id:
                    self.peer_presence[sender] = {
                        "view_pos": hdr.get("view_pos"),
                        "view_matrix": hdr.get("view_matrix"),
                        "look_at": hdr.get("look_at"),
                        "selected_uids": hdr.get("selected_uids", []),
                        "frame": hdr.get("frame"),
                        "ts": time.monotonic(),
                    }
                    settings = self._get_settings()
                    if settings and getattr(settings, "sync_timeline", False):
                        remote_frame = hdr.get("frame")
                        if isinstance(remote_frame, int) and remote_frame != ctx.scene.frame_current:
                            self._applying_remote = True
                            try:
                                ctx.scene.frame_set(remote_frame)
                            finally:
                                self._applying_remote = False
                    need_redraw = True

            elif mtype == "error":
                self.last_error = str(hdr.get("message", "Server error"))
                self.status_message = f"Error: {self.last_error}"
                need_redraw = True

            elif mtype == "disconnected":
                reason = str(hdr.get("reason", "Connection closed"))
                self.is_connected = False
                self.status_message = f"Disconnected ({reason})"
                if reason and reason != "Disconnected":
                    self.last_error = reason
                self.peers.clear()
                self.peer_presence.clear()
                self.locks.clear()
                need_redraw = True

        if need_redraw:
            self._redraw_viewports()

    def _on_blob_ready(self, blob_hash: str, ctx: SyncContext) -> None:
        """
        Re-apply any entities that were waiting on `blob_hash` (e.g. an Image, Font,
        Sound, or Library) and then re-link downstream Materials / TextCurves that
        referenced those newly loaded assets.
        """
        waiting = self.blobs.pop_pending_entities(blob_hash)
        if not waiting:
            return
        relinked_types: Set[str] = set()
        for etype, eid, data, binary in waiting:
            self._apply_remote_upsert(
                {"entity_type": etype, "entity_id": eid, "data": data}, binary, ctx
            )
            relinked_types.add(etype)

        # Re-link Materials if an Image just arrived, or TextCurves if a Font just arrived
        dependent_map = {"image": "material", "font": "text_curve"}
        for src_type in relinked_types:
            dep_type = dependent_map.get(src_type)
            if not dep_type:
                continue
            for (etype, eid), (edata, ebin) in list(self._recent_remote_entities.items()):
                if etype == dep_type:
                    self._apply_remote_upsert(
                        {"entity_type": etype, "entity_id": eid, "data": edata}, ebin, ctx
                    )

    def _update_peers(self, peer_list: List[Dict[str, Any]]) -> None:
        self.peers = {str(p["client_id"]): p for p in peer_list if "client_id" in p}

    def _apply_remote_upsert(self, hdr: Dict[str, Any], binary: bytes, ctx: SyncContext) -> None:
        etype = str(hdr.get("entity_type", ""))
        eid = str(hdr.get("entity_id", ""))
        data = hdr.get("data")
        handler = self.handler_map.get(etype)
        if handler is None or not isinstance(data, dict) or not handler.is_enabled(ctx.settings):
            return

        self._recent_remote_entities[(etype, eid)] = (data, binary)

        self._applying_remote = True
        try:
            applied = handler.apply(eid, data, binary, ctx)
            # If this entity references a blob that is still streaming or deferred,
            # queue it so it automatically applies the instant the blob finishes!
            b_hash = str(data.get("blob_hash", ""))
            if applied is None and b_hash:
                self.blobs.defer_entity_for_blob(b_hash, etype, eid, data, binary)
                return

            digest = payload_digest(data, binary)
            self.registry.mark_synced(etype, eid, digest)
            item = handler.find_by_uid(eid)
            if item is not None:
                res = handler.serialize(item, ctx)
                if res is not None:
                    self.registry.mark_synced(etype, eid, payload_digest(res[0], res[1]))
        except Exception as exc:
            log.exception("Failed applying %s (%s): %s", etype, eid, exc)
            self.last_error = f"Apply {etype} error: {exc}"
        finally:
            self._applying_remote = False

    def _apply_remote_delete(self, hdr: Dict[str, Any], ctx: SyncContext) -> None:
        etype = str(hdr.get("entity_type", ""))
        eid = str(hdr.get("entity_id", ""))
        self._recent_remote_entities.pop((etype, eid), None)
        handler = self.handler_map.get(etype)
        if handler is None or not handler.is_enabled(ctx.settings):
            return
        self._applying_remote = True
        try:
            handler.delete(eid, ctx)
            self.registry.forget(etype, eid)
        except Exception as exc:
            log.exception("Failed deleting %s (%s): %s", etype, eid, exc)
        finally:
            self._applying_remote = False

    # ------------------------------------------------------------------
    # OUTBOUND SCANNING (BLENDER -> REMOTE)
    # ------------------------------------------------------------------
    def _is_locked_by_other(self, uid: str) -> bool:
        holder = self.locks.get(uid)
        return holder is not None and holder != self.client_id

    def _scan_and_push_local(self, force: bool = False) -> None:
        ctx = self._make_ctx()
        for handler in self.handlers:
            if not handler.is_enabled(ctx.settings):
                continue

            seen_uids: Set[str] = set()
            for item in list(handler.iter_local(ctx)):
                try:
                    uid = handler.get_uid(item)
                    seen_uids.add(uid)
                    if self._is_locked_by_other(uid):
                        continue
                    serialized = handler.serialize(item, ctx)
                    if serialized is None:
                        continue
                    data, binary = serialized
                    digest = payload_digest(data, binary)
                    if force or self.registry.has_changed(handler.entity_type, uid, digest):
                        self.registry.mark_synced(handler.entity_type, uid, digest)
                        self.client.send(
                            {
                                "type": "upsert",
                                "entity_type": handler.entity_type,
                                "entity_id": uid,
                                "data": data,
                            },
                            binary,
                        )
                except Exception as exc:
                    log.exception("Failed serializing %s: %s", handler.entity_type, exc)
                    self.last_error = f"Sync {handler.entity_type} warning: {exc}"

            if not force:
                for known_uid in list(self.registry.known_ids_of_type(handler.entity_type)):
                    if known_uid not in seen_uids and not self._is_locked_by_other(known_uid):
                        self.registry.forget(handler.entity_type, known_uid)
                        self.client.send(
                            {
                                "type": "delete",
                                "entity_type": handler.entity_type,
                                "entity_id": known_uid,
                            }
                        )

    def _sync_soft_locks(self) -> None:
        settings = self._get_settings()
        if settings and not getattr(settings, "use_soft_locks", True):
            return
        selected = getattr(bpy.context, "selected_objects", None) or []
        desired: Set[str] = set()
        for obj in selected:
            uid = ensure_uid(obj)
            if not self._is_locked_by_other(uid):
                desired.add(uid)
            # While actively editing a mesh in Edit Mode, also soft-lock its mesh data-block
            # so teammates stay in Object Mode / Viewer-Only and watch edits cleanly in real time.
            if getattr(obj, "mode", "OBJECT") == "EDIT" and obj.data is not None:
                data_uid = ensure_uid(obj.data)
                if not self._is_locked_by_other(data_uid):
                    desired.add(data_uid)

        for uid in desired - self._my_locked_uids:
            self.client.send({"type": "lock_acquire", "entity_id": uid})
        for uid in self._my_locked_uids - desired:
            self.client.send({"type": "lock_release", "entity_id": uid})
        self._my_locked_uids = desired

    def _broadcast_presence(self) -> None:
        view_pos = None
        view_mat = None
        look_at = None

        wm = getattr(bpy.context, "window_manager", None)
        if wm is not None:
            for win in wm.windows:
                for area in win.screen.areas:
                    if area.type == "VIEW_3D":
                        rv3d = area.spaces.active.region_3d
                        if rv3d is not None:
                            inv = rv3d.view_matrix.inverted()
                            view_pos = [round(float(v), 4) for v in inv.translation]
                            view_mat = [[round(float(x), 4) for x in row] for row in inv]
                            look_at = [round(float(v), 4) for v in rv3d.view_location]
                            break
                if view_pos is not None:
                    break

        selected_uids = [
            ensure_uid(obj) for obj in (getattr(bpy.context, "selected_objects", None) or [])
        ]
        frame_cur = int(bpy.context.scene.frame_current) if bpy.context.scene else 1
        self.client.send(
            {
                "type": "presence",
                "view_pos": view_pos,
                "view_matrix": view_mat,
                "look_at": look_at,
                "selected_uids": selected_uids,
                "frame": frame_cur,
            }
        )

    def count_unsupported_objects(self, scene: Any) -> int:
        if scene is None:
            return 0
        return sum(1 for o in scene.objects if o.type not in SUPPORTED_OBJECT_TYPES)

    def _redraw_viewports(self) -> None:
        wm = getattr(bpy.context, "window_manager", None)
        if wm is None:
            return
        for win in wm.windows:
            for area in win.screen.areas:
                if area.type == "VIEW_3D":
                    area.tag_redraw()


_MANAGER: Optional[SyncManager] = None


def get_manager() -> SyncManager:
    global _MANAGER
    if _MANAGER is None:
        _MANAGER = SyncManager()
    return _MANAGER
