"""
StageSync Pure-Python Asyncio Room Server (MIT License).

Supports both:
  1. Standalone headless server (`python -m stagesync_server`)
  2. Embedded background thread server (`ThreadedStageSyncServer`) for 1-click "Host Room" in Blender.
"""

from __future__ import annotations

import asyncio
import logging
import threading
import uuid
from typing import Any, Dict, Optional, Tuple

from .protocol import PROTOCOL_VERSION, Frame, read_frame, sha256_hex, write_frame
from .room import PeerInfo, Room, RoomManager


log = logging.getLogger("stagesync.server")


class _ClientConn:
    def __init__(self, client_id: str, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        self.client_id = client_id
        self.reader = reader
        self.writer = writer
        self.room: Optional[Room] = None
        self.write_lock = asyncio.Lock()

    async def send(self, header: Dict[str, Any], binary: bytes = b"") -> None:
        async with self.write_lock:
            if self.writer.is_closing():
                return
            await write_frame(self.writer, header, binary)

    def close(self) -> None:
        if not self.writer.is_closing():
            self.writer.close()


class StageSyncServer:
    def __init__(
        self,
        host: str = "0.0.0.0",
        port: int = 8765,
        keep_empty_rooms: bool = False,
    ) -> None:
        self.host = host
        self.port = port
        self.room_manager = RoomManager(keep_empty_rooms=keep_empty_rooms)
        self._connections: Dict[str, _ClientConn] = {}
        self._server: Optional[asyncio.AbstractServer] = None
        self.bound_port: int = port

    async def start(self) -> None:
        self._server = await asyncio.start_server(self._handle_client, self.host, self.port)
        socks = self._server.sockets or []
        if socks:
            self.bound_port = socks[0].getsockname()[1]
        log.info("StageSync server listening on %s:%s", self.host, self.bound_port)

    async def serve_forever(self) -> None:
        if self._server is None:
            await self.start()
        assert self._server is not None
        async with self._server:
            await self._server.serve_forever()

    async def stop(self) -> None:
        for conn in list(self._connections.values()):
            conn.close()
        self._connections.clear()
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()
            self._server = None
        log.info("StageSync server stopped")

    async def _broadcast(
        self,
        room: Room,
        header: Dict[str, Any],
        binary: bytes = b"",
        exclude_client: Optional[str] = None,
    ) -> None:
        targets = [
            self._connections[cid]
            for cid in list(room.peers.keys())
            if cid != exclude_client and cid in self._connections
        ]
        for conn in targets:
            try:
                await conn.send(header, binary)
            except Exception:
                conn.close()

    async def _handle_client(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        client_id = uuid.uuid4().hex[:12]
        conn = _ClientConn(client_id, reader, writer)
        self._connections[client_id] = conn

        try:
            hello = await asyncio.wait_for(read_frame(reader), timeout=15.0)
            if hello is None or hello.msg_type != "hello":
                await conn.send({"type": "error", "message": "Expected 'hello' handshake frame"})
                return

            room_name = str(hello.header.get("room", "default")).strip() or "default"
            password = str(hello.header.get("password", ""))
            user_name = str(hello.header.get("name", f"Artist-{client_id[:4]}")).strip() or f"Artist-{client_id[:4]}"
            viewer_only = bool(hello.header.get("viewer_only", False))
            raw_col = hello.header.get("color", [0.25, 0.72, 1.0])
            color: Tuple[float, float, float] = (
                float(raw_col[0]) if len(raw_col) > 0 else 0.25,
                float(raw_col[1]) if len(raw_col) > 1 else 0.72,
                float(raw_col[2]) if len(raw_col) > 2 else 1.0,
            )

            room, err = self.room_manager.get_or_create(room_name, password=password)
            if room is None:
                await conn.send({"type": "error", "code": "auth_failed", "message": err})
                return

            peer = PeerInfo(client_id=client_id, name=user_name, color=color, viewer_only=viewer_only)
            room.add_peer(peer)
            conn.room = room

            # 1. Welcome handshake
            await conn.send(
                {
                    "type": "welcome",
                    "protocol": PROTOCOL_VERSION,
                    "client_id": client_id,
                    "room": room.name,
                    "revision": room.revision,
                    "peers": room.peer_list(),
                    "locks": dict(room.locks),
                }
            )

            # 2. Send compacted room snapshot (blobs first, then dependency-ordered entities)
            await conn.send(
                {
                    "type": "snapshot_begin",
                    "revision": room.revision,
                    "blob_count": len(room.blobs),
                    "entity_count": len(room.entities),
                }
            )
            for b_hash, (b_meta, b_raw) in list(room.blobs.items()):
                await conn.send({"type": "blob_data", "blob_hash": b_hash, "meta": b_meta}, b_raw)
            for ent in room.ordered_snapshot():
                await conn.send(
                    {
                        "type": "upsert",
                        "entity_type": ent.entity_type,
                        "entity_id": ent.entity_id,
                        "revision": ent.revision,
                        "sender": ent.updated_by,
                        "snapshot": True,
                        "data": ent.data,
                    },
                    ent.binary,
                )
            await conn.send({"type": "snapshot_end", "revision": room.revision})

            # 3. Notify other peers of updated roster
            await self._broadcast(
                room,
                {"type": "peers", "peers": room.peer_list(), "locks": dict(room.locks)},
                exclude_client=client_id,
            )

            # 4. Message loop
            while True:
                frame = await read_frame(reader)
                if frame is None:
                    break
                await self._dispatch(conn, room, frame)

        except (ConnectionError, asyncio.TimeoutError, OSError):
            pass
        except Exception as exc:
            log.warning("Client %s error: %s", client_id, exc)
            try:
                await conn.send({"type": "error", "message": str(exc)})
            except Exception:
                pass
        finally:
            self._connections.pop(client_id, None)
            if conn.room is not None:
                room = conn.room
                released = room.remove_peer(client_id)
                await self._broadcast(
                    room,
                    {
                        "type": "peers",
                        "peers": room.peer_list(),
                        "locks": dict(room.locks),
                        "left_client_id": client_id,
                        "released_locks": released,
                    },
                )
                self.room_manager.cleanup_if_empty(room.name)
            conn.close()

    async def _dispatch(self, conn: _ClientConn, room: Room, frame: Frame) -> None:
        mtype = frame.msg_type
        hdr = frame.header

        if mtype == "ping":
            await conn.send({"type": "pong", "ts": hdr.get("ts")})

        elif mtype == "upsert":
            etype = str(hdr.get("entity_type", ""))
            eid = str(hdr.get("entity_id", ""))
            data = hdr.get("data")
            if not etype or not eid or not isinstance(data, dict):
                await conn.send({"type": "error", "message": "Invalid upsert frame"})
                return
            ok, ent, reason = room.upsert(conn.client_id, etype, eid, data, frame.binary)
            if not ok or ent is None:
                await conn.send({"type": "lock_denied", "entity_id": eid, "reason": reason})
                return
            await self._broadcast(
                room,
                {
                    "type": "upsert",
                    "entity_type": etype,
                    "entity_id": eid,
                    "revision": ent.revision,
                    "sender": conn.client_id,
                    "data": data,
                },
                frame.binary,
                exclude_client=conn.client_id,
            )

        elif mtype == "delete":
            etype = str(hdr.get("entity_type", ""))
            eid = str(hdr.get("entity_id", ""))
            ok, rev, reason = room.delete(conn.client_id, etype, eid)
            if not ok:
                await conn.send({"type": "lock_denied", "entity_id": eid, "reason": reason})
                return
            await self._broadcast(
                room,
                {
                    "type": "delete",
                    "entity_type": etype,
                    "entity_id": eid,
                    "revision": rev,
                    "sender": conn.client_id,
                },
                exclude_client=conn.client_id,
            )

        elif mtype == "blob_put":
            peer = room.peers.get(conn.client_id)
            if peer and peer.viewer_only:
                return
            blob_hash = str(hdr.get("blob_hash") or sha256_hex(frame.binary))
            meta = hdr.get("meta") if isinstance(hdr.get("meta"), dict) else {}
            is_new = room.put_blob(blob_hash, meta, frame.binary)
            if is_new:
                await self._broadcast(
                    room,
                    {"type": "blob_data", "blob_hash": blob_hash, "meta": meta, "sender": conn.client_id},
                    frame.binary,
                    exclude_client=conn.client_id,
                )

        elif mtype == "blob_get":
            blob_hash = str(hdr.get("blob_hash", ""))
            found = room.get_blob(blob_hash)
            if found is not None:
                b_meta, b_raw = found
                await conn.send({"type": "blob_data", "blob_hash": blob_hash, "meta": b_meta}, b_raw)

        elif mtype == "lock_acquire":
            eid = str(hdr.get("entity_id", ""))
            if not eid:
                return
            ok, holder = room.acquire_lock(conn.client_id, eid)
            if ok:
                await self._broadcast(room, {"type": "locks_state", "locks": dict(room.locks)})
            else:
                await conn.send({"type": "lock_denied", "entity_id": eid, "holder": holder})

        elif mtype == "lock_release":
            eid = str(hdr.get("entity_id", ""))
            if eid == "*":
                room.release_all_locks(conn.client_id)
                await self._broadcast(room, {"type": "locks_state", "locks": dict(room.locks)})
            elif eid and room.release_lock(conn.client_id, eid):
                await self._broadcast(room, {"type": "locks_state", "locks": dict(room.locks)})

        elif mtype == "presence":
            # Ephemeral viewport frustum, selected objects & active timeline frame
            payload = dict(hdr)
            payload["sender"] = conn.client_id
            await self._broadcast(room, payload, exclude_client=conn.client_id)

        elif mtype == "resync_request":
            await conn.send(
                {
                    "type": "snapshot_begin",
                    "revision": room.revision,
                    "blob_count": len(room.blobs),
                    "entity_count": len(room.entities),
                }
            )
            for b_hash, (b_meta, b_raw) in list(room.blobs.items()):
                await conn.send({"type": "blob_data", "blob_hash": b_hash, "meta": b_meta}, b_raw)
            for ent in room.ordered_snapshot():
                await conn.send(
                    {
                        "type": "upsert",
                        "entity_type": ent.entity_type,
                        "entity_id": ent.entity_id,
                        "revision": ent.revision,
                        "sender": ent.updated_by,
                        "snapshot": True,
                        "data": ent.data,
                    },
                    ent.binary,
                )
            await conn.send({"type": "snapshot_end", "revision": room.revision})


class ThreadedStageSyncServer:
    """Runs StageSyncServer in a background daemon thread (ideal for Blender's Host Room button)."""

    def __init__(self, host: str = "0.0.0.0", port: int = 8765) -> None:
        self.host = host
        self.port = port
        self._server = StageSyncServer(host=host, port=port)
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._thread: Optional[threading.Thread] = None
        self._ready = threading.Event()
        self._start_error: Optional[Exception] = None

    @property
    def is_running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    @property
    def bound_port(self) -> int:
        return self._server.bound_port

    def start(self, timeout: float = 5.0) -> None:
        if self.is_running:
            return
        self._ready.clear()
        self._start_error = None

        def _runner() -> None:
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
            self._loop = loop
            try:
                loop.run_until_complete(self._server.start())
                self._ready.set()
                loop.run_forever()
            except Exception as exc:
                self._start_error = exc
                self._ready.set()
            finally:
                try:
                    loop.run_until_complete(self._server.stop())
                except Exception:
                    pass
                loop.close()

        self._thread = threading.Thread(target=_runner, name="StageSyncServer", daemon=True)
        self._thread.start()
        if not self._ready.wait(timeout=timeout):
            raise TimeoutError("StageSync server timed out while starting")
        if self._start_error is not None:
            raise self._start_error

    def stop(self) -> None:
        loop = self._loop
        if loop is not None and loop.is_running():
            loop.call_soon_threadsafe(loop.stop)
        if self._thread is not None:
            self._thread.join(timeout=3.0)
        self._thread = None
        self._loop = None
