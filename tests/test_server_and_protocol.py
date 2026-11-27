"""
Pure-Python unit & multi-client integration tests for StageSync server & wire protocol.
Runs on standard Python 3.11-3.13 without requiring Blender installed.
"""

from __future__ import annotations

import asyncio
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "server"))

from stagesync_server.protocol import (  # noqa: E402
    MAX_FRAME_BYTES,
    SYNC_ORDER,
    decode_frame,
    encode_frame,
    read_frame,
    sha256_hex,
    write_frame,
)
from stagesync_server.server import StageSyncServer, ThreadedStageSyncServer  # noqa: E402


class TestProtocol(unittest.TestCase):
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

    def test_protocol_and_room_in_sync_with_extension_bundle(self) -> None:
        # Ensure MIT protocol & room modules match between standalone server and bundled extension
        for fname in ("protocol.py", "room.py"):
            srv_path = os.path.join(ROOT, "server", "stagesync_server", fname)
            ext_path = os.path.join(ROOT, "extension", "stagesync", "core", fname)
            with open(srv_path, "r", encoding="utf-8") as f1, open(ext_path, "r", encoding="utf-8") as f2:
                s1 = [ln for ln in f1.read().splitlines() if not ln.strip().startswith("#")]
                s2 = [ln for ln in f2.read().splitlines() if not ln.strip().startswith("#")]
                self.assertEqual(len(s1), len(s2), f"{fname} drifted between server/ and extension/")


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

    async def test_password_lock_compaction_blobs_and_viewer_mode(self) -> None:
        # 1. Artist A creates password-protected room
        rA, wA, welA, snapA = await self._connect_and_drain_snapshot("hero_shot", "Alice", password="secret")
        self.assertEqual(welA.msg_type, "welcome")
        self.assertEqual(snapA[0].header["entity_count"], 0)

        # 2. Wrong password rejected
        _, _, errFrame, _ = await self._connect_and_drain_snapshot("hero_shot", "Mallory", password="wrong")
        self.assertEqual(errFrame.msg_type, "error")
        self.assertEqual(errFrame.header.get("code"), "auth_failed")

        # 3. Artist B joins with right password
        rB, wB, welB, _ = await self._connect_and_drain_snapshot("hero_shot", "Bob", password="secret")
        self.assertEqual(welB.msg_type, "welcome")
        # Alice gets peers update
        pA = await read_frame(rA)
        self.assertEqual(pA.msg_type, "peers")
        self.assertEqual(len(pA.header["peers"]), 2)

        # 4. Alice uploads a binary texture blob (deduplicated) + upserts mesh & object multiple times
        tex_bytes = b"\x89PNG\r\n\x1a\nfake_texture_payload"
        tex_hash = sha256_hex(tex_bytes)
        await write_frame(wA, {"type": "blob_put", "blob_hash": tex_hash, "meta": {"name": "albedo.png"}}, tex_bytes)
        # Re-uploading identical hash must NOT broadcast a second time
        await write_frame(wA, {"type": "blob_put", "blob_hash": tex_hash, "meta": {"name": "albedo.png"}}, tex_bytes)

        rx_blob = await read_frame(rB)
        self.assertEqual(rx_blob.msg_type, "blob_data")
        self.assertEqual(rx_blob.binary, tex_bytes)

        await write_frame(wA, {"type": "upsert", "entity_type": "object", "entity_id": "obj1", "data": {"x": 1}})
        await write_frame(wA, {"type": "upsert", "entity_type": "mesh", "entity_id": "mesh1", "data": {"n": 8}}, b"VERTS")
        await write_frame(wA, {"type": "upsert", "entity_type": "object", "entity_id": "obj1", "data": {"x": 99}})

        for _ in range(3):
            f = await read_frame(rB)
            self.assertEqual(f.msg_type, "upsert")

        # 5. Soft lock: Alice locks obj1, Bob gets denied when trying to mutate obj1
        await write_frame(wA, {"type": "lock_acquire", "entity_id": "obj1"})
        lockA = await read_frame(rA)
        lockB = await read_frame(rB)
        self.assertEqual(lockA.msg_type, "locks_state")
        self.assertEqual(lockB.msg_type, "locks_state")

        await write_frame(wB, {"type": "upsert", "entity_type": "object", "entity_id": "obj1", "data": {"x": 555}})
        denied = await read_frame(rB)
        self.assertEqual(denied.msg_type, "lock_denied")

        # 6. Late-joining Viewer C receives compacted snapshot in exact SYNC_ORDER (mesh before object!)
        rC, wC, welC, snapC = await self._connect_and_drain_snapshot(
            "hero_shot", "Director", password="secret", viewer_only=True
        )
        self.assertEqual(welC.msg_type, "welcome")
        upserts = [f for f in snapC if f.msg_type == "upsert"]
        blobs = [f for f in snapC if f.msg_type == "blob_data"]
        self.assertEqual(len(blobs), 1)
        # obj1 was edited twice, compacted snapshot must contain ONLY 1 latest entry (x=99)
        self.assertEqual(len(upserts), 2)
        order_types = [u.header["entity_type"] for u in upserts]
        self.assertLess(SYNC_ORDER.index(order_types[0]), SYNC_ORDER.index(order_types[1]))
        obj_snap = next(u for u in upserts if u.header["entity_id"] == "obj1")
        self.assertEqual(obj_snap.header["data"]["x"], 99)

        # Viewer C cannot mutate room
        await write_frame(wC, {"type": "upsert", "entity_type": "object", "entity_id": "obj2", "data": {"x": 0}})
        v_denied = await read_frame(rC)
        self.assertEqual(v_denied.msg_type, "lock_denied")

        # 7. When Alice disconnects, her lock on obj1 auto-releases and Bob can edit obj1
        wA.close()
        await wA.wait_closed()
        # Drain peers updates on Bob (one for C join, one for A leave)
        while True:
            msg = await read_frame(rB)
            if msg.msg_type == "peers" and msg.header.get("left_client_id") == welA.header["client_id"]:
                self.assertIn("obj1", msg.header.get("released_locks", []))
                break

        await write_frame(wB, {"type": "upsert", "entity_type": "object", "entity_id": "obj1", "data": {"x": 777}})
        # Viewer C receives Bob's update
        while True:
            msg = await read_frame(rC)
            if msg.msg_type == "upsert":
                self.assertEqual(msg.header["data"]["x"], 777)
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
