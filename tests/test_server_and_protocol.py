"""
Pure-Python unit & multi-client integration tests for StageSync v0.2.0.

Covers:
  - Binary + JSON framing & size limits
  - Parity between standalone `server/` and extension-bundled `core/` MIT modules
  - Multi-client rooms, passwords, soft locks, viewer-only mode, late-joiner compaction
  - 1 MB chunked blob streaming (`blob_put_chunk` -> `blob_announce` -> `blob_get` -> `blob_chunk`)
  - Local per-room disk cache & auto-download vs. deferred large-asset threshold (`BlobCache`)
  - Iroh P2P invite link encoding/decoding & `dumbpipe` stderr ticket extraction
"""

from __future__ import annotations

import asyncio
import os
import shutil
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "server"))
sys.path.insert(0, os.path.join(ROOT, "extension", "stagesync"))

from core.blobs import BlobCache  # noqa: E402
from core.p2p import (  # noqa: E402
    _extract_ticket_from_line,
    decode_invite_link,
    encode_invite_link,
)
from stagesync_server.protocol import (  # noqa: E402
    BLOB_CHUNK_SIZE,
    MAX_FRAME_BYTES,
    SYNC_ORDER,
    decode_frame,
    encode_frame,
    read_frame,
    sha256_hex,
    write_frame,
)
from stagesync_server.server import StageSyncServer, ThreadedStageSyncServer  # noqa: E402


class TestProtocolAndP2PCodec(unittest.TestCase):
    def test_encode_decode_json_and_binary(self) -> None:
        raw_bin = b"\x00\x01\x02\xffStageSyncBinaryMesh"
        encoded = encode_frame({"type": "upsert", "entity_type": "mesh", "entity_id": "m1"}, raw_bin)
        frame, rest = decode_frame(encoded + b"TRAIL")
        self.assertEqual(frame.msg_type, "upsert")
        self.assertEqual(frame.header["entity_id"], "m1")
        self.assertEqual(frame.binary, raw_bin)
        self.assertEqual(rest, b"TRAIL")

    def test_rejects_oversized_binary(self) -> None:
        with self.assertRaises(ValueError):
            encode_frame({"type": "blob_put"}, b"x" * (MAX_FRAME_BYTES + 1))

    def test_server_and_extension_mit_modules_match_exactly(self) -> None:
        for fname in ("protocol.py", "room.py", "server.py"):
            srv_path = os.path.join(ROOT, "server", "stagesync_server", fname)
            ext_path = os.path.join(ROOT, "extension", "stagesync", "core", fname)
            with open(srv_path, "rb") as f1, open(ext_path, "rb") as f2:
                self.assertEqual(f1.read(), f2.read(), f"{fname} drifted between server/ and extension/")

    def test_p2p_invite_link_roundtrip_and_ticket_extraction(self) -> None:
        fake_ticket = "endpoint" + ("a2b3c4d5" * 8)
        link = encode_invite_link(fake_ticket, room="hero_scene", password_required=True)
        self.assertTrue(link.startswith("stagesync://p2p/"))
        ticket, room, pw_req = decode_invite_link(link)
        self.assertEqual(ticket, fake_ticket)
        self.assertEqual(room, "hero_scene")
        self.assertTrue(pw_req)

        # Verify stderr line parser matches `dumbpipe listen-tcp` output variations
        line1 = f"dumbpipe connect-tcp --addr 127.0.0.1:8765 {fake_ticket}"
        line2 = f"To connect, run: dumbpipe connect-tcp {fake_ticket}"
        self.assertEqual(_extract_ticket_from_line(line1), fake_ticket)
        self.assertEqual(_extract_ticket_from_line(line2), fake_ticket)

    def test_blob_cache_auto_vs_deferred_threshold(self) -> None:
        cache = BlobCache("unit_test_room_threshold")
        try:
            small_hash = sha256_hex(b"small_tex")
            big_hash = sha256_hex(b"huge_hdri")

            # 2 MB asset under 25 MB limit -> auto-downloads immediately
            self.assertTrue(
                cache.handle_announcement(small_hash, 2 * 1024 * 1024, {"name": "a.png", "ext": ".png"}, 25.0)
            )
            self.assertTrue(cache.deferred[small_hash].downloading)

            # 120 MB asset above 25 MB limit -> deferred for 1-click user download
            self.assertFalse(
                cache.handle_announcement(big_hash, 120 * 1024 * 1024, {"name": "sky.exr", "ext": ".exr"}, 25.0)
            )
            self.assertIn(big_hash, cache.deferred)
            self.assertFalse(cache.deferred[big_hash].downloading)

            # Once stored locally, subsequent announcements skip re-downloading!
            path = cache.store_bytes(small_hash, b"small_tex", {"name": "a.png", "ext": ".png"})
            self.assertTrue(os.path.isfile(path))
            self.assertFalse(
                cache.handle_announcement(small_hash, 9, {"name": "a.png", "ext": ".png"}, 25.0)
            )
            self.assertNotIn(small_hash, cache.deferred)
        finally:
            shutil.rmtree(cache.cache_dir, ignore_errors=True)


class TestLiveMultiClientServer(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.server = StageSyncServer(host="127.0.0.1", port=0)
        await self.server.start()
        self.port = self.server.bound_port

    async def asyncTearDown(self) -> None:
        await self.server.stop()

    async def _connect_and_drain_snapshot(
        self,
        room: str,
        name: str,
        password: str = "",
        viewer_only: bool = False,
    ):
        reader, writer = await asyncio.open_connection("127.0.0.1", self.port)
        await write_frame(
            writer,
            {
                "type": "hello",
                "room": room,
                "name": name,
                "password": password,
                "color": [0.2, 0.8, 0.4],
                "viewer_only": viewer_only,
            },
        )
        welcome = await read_frame(reader)
        assert welcome is not None
        if welcome.msg_type == "error":
            writer.close()
            await writer.wait_closed()
            return None, None, welcome, []

        snap_frames = []
        while True:
            f = await read_frame(reader)
            assert f is not None
            snap_frames.append(f)
            if f.msg_type == "snapshot_end":
                break
        return reader, writer, welcome, snap_frames

    async def test_chunked_blob_streaming_locks_and_compaction(self) -> None:
        rA, wA, welA, snapA = await self._connect_and_drain_snapshot("hero_shot", "Alice", password="secret")
        self.assertEqual(welA.msg_type, "welcome")
        self.assertEqual(snapA[0].header["entity_count"], 0)

        # Wrong password rejected
        _, _, errFrame, _ = await self._connect_and_drain_snapshot("hero_shot", "Mallory", password="wrong")
        self.assertEqual(errFrame.msg_type, "error")
        self.assertEqual(errFrame.header.get("code"), "auth_failed")

        # Artist B joins
        rB, wB, welB, _ = await self._connect_and_drain_snapshot("hero_shot", "Bob", password="secret")
        self.assertEqual(welB.msg_type, "welcome")
        pA = await read_frame(rA)
        self.assertEqual(pA.msg_type, "peers")

        # Alice streams a 2.3 MB asset in 3 chunks (1 MB + 1 MB + 0.3 MB)
        big_payload = (b"HDRI_PIXEL_DATA_" * (150_000))  # ~2.4 MB
        big_hash = sha256_hex(big_payload)
        chunks = [
            big_payload[i : i + BLOB_CHUNK_SIZE]
            for i in range(0, len(big_payload), BLOB_CHUNK_SIZE)
        ]
        self.assertEqual(len(chunks), 3)
        for idx, ch in enumerate(chunks):
            await write_frame(
                wA,
                {
                    "type": "blob_put_chunk",
                    "blob_hash": big_hash,
                    "index": idx,
                    "total": len(chunks),
                    "size": len(big_payload),
                    "meta": {"name": "studio.exr", "ext": ".exr", "kind": "image"} if idx == 0 else {},
                },
                ch,
            )

        # Bob receives ONE lightweight `blob_announce` once all 3 chunks assemble & verify!
        ann = await read_frame(rB)
        self.assertEqual(ann.msg_type, "blob_announce")
        self.assertEqual(ann.header["blob_hash"], big_hash)
        self.assertEqual(ann.header["size"], len(big_payload))

        # Bob requests the blob -> receives 3 `blob_chunk` frames -> reassembles exact bytes!
        await write_frame(wB, {"type": "blob_get", "blob_hash": big_hash})
        rx_parts = []
        for expected_idx in range(3):
            cf = await read_frame(rB)
            self.assertEqual(cf.msg_type, "blob_chunk")
            self.assertEqual(cf.header["index"], expected_idx)
            self.assertEqual(cf.header["total"], 3)
            rx_parts.append(cf.binary)
        self.assertEqual(b"".join(rx_parts), big_payload)

        # Upsert entities + test soft locking + compacted late-joiner snapshot
        await write_frame(wA, {"type": "upsert", "entity_type": "object", "entity_id": "obj1", "data": {"x": 1}})
        await write_frame(wA, {"type": "upsert", "entity_type": "font", "entity_id": "f1", "data": {"name": "Custom"}})
        await write_frame(wA, {"type": "upsert", "entity_type": "object", "entity_id": "obj1", "data": {"x": 99}})
        for _ in range(3):
            self.assertEqual((await read_frame(rB)).msg_type, "upsert")

        await write_frame(wA, {"type": "lock_acquire", "entity_id": "obj1"})
        self.assertEqual((await read_frame(rA)).msg_type, "locks_state")
        self.assertEqual((await read_frame(rB)).msg_type, "locks_state")

        await write_frame(wB, {"type": "upsert", "entity_type": "object", "entity_id": "obj1", "data": {"x": 555}})
        self.assertEqual((await read_frame(rB)).msg_type, "lock_denied")

        # Late-joining Viewer C gets blob_announce + compacted entities in SYNC_ORDER (font before object)
        rC, wC, welC, snapC = await self._connect_and_drain_snapshot(
            "hero_shot", "Director", password="secret", viewer_only=True
        )
        self.assertEqual(welC.msg_type, "welcome")
        anns = [f for f in snapC if f.msg_type == "blob_announce"]
        upserts = [f for f in snapC if f.msg_type == "upsert"]
        self.assertEqual(len(anns), 1)
        self.assertEqual(len(upserts), 2)
        self.assertLess(
            SYNC_ORDER.index(upserts[0].header["entity_type"]),
            SYNC_ORDER.index(upserts[1].header["entity_type"]),
        )
        obj_snap = next(u for u in upserts if u.header["entity_id"] == "obj1")
        self.assertEqual(obj_snap.header["data"]["x"], 99)

        # Viewer C cannot mutate initially
        await write_frame(wC, {"type": "upsert", "entity_type": "object", "entity_id": "obj2", "data": {"x": 0}})
        self.assertEqual((await read_frame(rC)).msg_type, "lock_denied")

        # Viewer C toggles live to Can-Edit via `set_role` (without disconnecting!)
        await write_frame(wC, {"type": "set_role", "viewer_only": False})
        role_msg = await read_frame(rC)
        self.assertEqual(role_msg.msg_type, "peers")
        c_peer = next(p for p in role_msg.header["peers"] if p["client_id"] == welC.header["client_id"])
        self.assertFalse(c_peer["viewer_only"])

        # Now C can acquire a lock & mutate obj2 cleanly!
        await write_frame(wC, {"type": "lock_acquire", "entity_id": "obj2"})
        self.assertEqual((await read_frame(rC)).msg_type, "locks_state")
        await write_frame(wC, {"type": "upsert", "entity_type": "object", "entity_id": "obj2", "data": {"x": 42}})

        # Switching C back to Viewer-Only automatically releases C's lock on obj2
        await write_frame(wC, {"type": "set_role", "viewer_only": True})
        back_msg = await read_frame(rC)
        self.assertEqual(back_msg.msg_type, "peers")
        self.assertIn("obj2", back_msg.header.get("released_locks", []))

        # Disconnect releases Alice's lock cleanly
        wA.close()
        await wA.wait_closed()
        while True:
            msg = await read_frame(rB)
            if msg.msg_type == "peers" and msg.header.get("left_client_id") == welA.header["client_id"]:
                self.assertIn("obj1", msg.header.get("released_locks", []))
                break

        wB.close()
        wC.close()
        await wB.wait_closed()
        await wC.wait_closed()


class TestThreadedServerWrapper(unittest.TestCase):
    def test_start_and_stop_threaded(self) -> None:
        srv = ThreadedStageSyncServer(host="127.0.0.1", port=0)
        srv.start()
        try:
            self.assertTrue(srv.is_running)
            self.assertGreater(srv.bound_port, 0)
        finally:
            srv.stop()
        self.assertFalse(srv.is_running)


if __name__ == "__main__":
    unittest.main()
