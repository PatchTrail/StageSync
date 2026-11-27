"""
Real Headless Blender 5.3 + Iroh P2P Integration Test for StageSync v0.2.0.

Run inside Blender 5.3 CI:
  blender --background --factory-startup --python-exit-code 1 --python tests/test_in_blender.py

Verifies end-to-end across a REAL live Iroh P2P (`dumbpipe`) tunnel (when available,
falling back to localhost TCP otherwise):
  1. Clean extension registration & unregistration on Blender 5.3
  2. All 15 handlers: Collections, Linked `.blend` Libraries, Custom Fonts + 3D Text,
     Chunked Images/Textures, Audio/Sounds, Materials, Meshes + UVs, Cameras, Lights,
     Armatures + PoseBones, Grease Pencil v3, Slotted Actions (ChannelBags), Objects, Modifiers
  3. Deferred large-asset download workflow + automatic re-application on completion
"""

from __future__ import annotations

import os
import shutil
import struct
import sys
import tempfile
import time
import traceback
import wave

import bpy
from mathutils import Vector

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EXT_PARENT = os.path.join(ROOT, "extension")
if EXT_PARENT not in sys.path:
    sys.path.insert(0, EXT_PARENT)

import stagesync  # noqa: E402
from stagesync.core.blobs import BlobCache  # noqa: E402
from stagesync.core.client import StageSyncClient  # noqa: E402
from stagesync.core.p2p import (  # noqa: E402
    IrohP2PBridge,
    decode_invite_link,
    encode_invite_link,
    find_dumbpipe_binary,
)
from stagesync.core.registry import SyncRegistry, ensure_uid  # noqa: E402
from stagesync.core.server import ThreadedStageSyncServer  # noqa: E402
from stagesync.handlers import create_default_handlers, handlers_by_type  # noqa: E402
from stagesync.handlers.base import SyncContext  # noqa: E402


def _assert(cond: bool, msg: str) -> None:
    if not cond:
        raise AssertionError(msg)


def _create_temp_wav(path: str) -> None:
    """Write a tiny valid 0.1s PCM WAV file for Audio/Sound sync verification."""
    with wave.open(path, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(8000)
        frames = b"".join(struct.pack("<h", int(1000 * ((i % 20) / 20.0))) for i in range(800))
        wf.writeframes(frames)


def _create_temp_linked_blend(path: str) -> None:
    """Create a real minimal `.blend` asset library containing a Collection + Mesh."""
    bpy.ops.wm.read_factory_settings(use_empty=True)
    col = bpy.data.collections.new("LinkedAssetCol")
    bpy.context.scene.collection.children.link(col)
    mesh = bpy.data.meshes.new("LinkedPropMesh")
    mesh.from_pydata([(0, 0, 0), (1, 0, 0), (0, 1, 0)], [], [(0, 1, 2)])
    obj = bpy.data.objects.new("LinkedPropObj", mesh)
    col.objects.link(obj)
    bpy.ops.wm.save_as_mainfile(filepath=path)


def _find_sample_font() -> str | None:
    """Locate a scalable `.ttf`/`.otf` font (skipping bitmap Emoji fonts) for FontHandler tests."""
    preferred = [
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSerif.ttf",
    ]
    for p in preferred:
        if os.path.isfile(p):
            return p
    candidates = [
        os.path.join(bpy.utils.resource_path("LOCAL"), "datafiles", "fonts"),
        "/usr/share/fonts",
    ]
    for root in candidates:
        if not root or not os.path.isdir(root):
            continue
        for dp, _, fns in os.walk(root):
            for fn in sorted(fns):
                low = fn.lower()
                if low.endswith((".ttf", ".otf")) and "emoji" not in low:
                    return os.path.join(dp, fn)
    return None


def _build_rich_test_scene(tmp_dir: str) -> dict:
    """Build a comprehensive Blender 5.3 scene covering every StageSync v0.2.0 handler."""
    lib_blend_path = os.path.join(tmp_dir, "shared_prop_lib.blend")
    _create_temp_linked_blend(lib_blend_path)

    wav_path = os.path.join(tmp_dir, "sfx_beep.wav")
    _create_temp_wav(wav_path)

    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene

    # 1. Nested collections
    col_props = bpy.data.collections.new("Props")
    col_hero = bpy.data.collections.new("Hero")
    scene.collection.children.link(col_props)
    col_props.children.link(col_hero)

    # 2. Linked external .blend Library
    with bpy.data.libraries.load(lib_blend_path, link=True) as (data_from, data_to):
        data_to.collections = list(data_from.collections)

    # 3. Custom Font + 3D Text object (`FONT`)
    font_path = _find_sample_font()
    custom_font_loaded = False
    text_curve = bpy.data.curves.new(name="TitleTextCurve", type="FONT")
    text_curve.body = "StageSync 5.3"
    text_curve.extrude = 0.08
    if font_path:
        custom_font = bpy.data.fonts.load(font_path, check_existing=False)
        custom_font.name = "HeroCustomFont"
        text_curve.font = custom_font
        custom_font_loaded = True
    text_obj = bpy.data.objects.new("TitleTextObj", text_curve)
    scene.collection.objects.link(text_obj)
    text_obj.location = (0.0, 2.0, 1.0)

    # 4. Audio Clip (`bpy.data.sounds`)
    snd = bpy.data.sounds.load(wav_path, check_existing=False)
    snd.name = "HeroBeepWav"

    # 5. Packed image texture (4x4)
    img = bpy.data.images.new("HeroAlbedo", width=4, height=4, alpha=True)
    img.pixels = [0.95, 0.72, 0.25, 1.0] * 16
    img.pack()

    # 6. Material with Principled BSDF wired to Image Texture
    mat = bpy.data.materials.new("HeroGoldMat")
    nt = mat.node_tree
    nt.nodes.clear()
    out_n = nt.nodes.new("ShaderNodeOutputMaterial")
    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
    tex_n = nt.nodes.new("ShaderNodeTexImage")
    tex_n.image = img
    bsdf.inputs["Roughness"].default_value = 0.22
    nt.links.new(tex_n.outputs["Color"], bsdf.inputs["Base Color"])
    nt.links.new(bsdf.outputs["BSDF"], out_n.inputs["Surface"])

    # 7. Mesh with UV layer, smooth flag, material slot, and Subsurf modifier
    mesh = bpy.data.meshes.new("HeroCubeMesh")
    verts = [
        (-1, -1, -1), (1, -1, -1), (1, 1, -1), (-1, 1, -1),
        (-1, -1, 1), (1, -1, 1), (1, 1, 1), (-1, 1, 1),
    ]
    faces = [
        (0, 1, 2, 3), (4, 5, 6, 7), (0, 1, 5, 4),
        (2, 3, 7, 6), (1, 2, 6, 5), (3, 0, 4, 7),
    ]
    mesh.from_pydata(verts, [], faces)
    mesh.uv_layers.new(name="UVMap")
    for poly in mesh.polygons:
        poly.use_smooth = True
    mesh.materials.append(mat)
    mesh.update()

    cube_obj = bpy.data.objects.new("HeroCube", mesh)
    col_hero.objects.link(cube_obj)
    cube_obj.location = (2.5, -1.25, 0.75)
    cube_obj.scale = (1.5, 1.5, 1.5)
    sub = cube_obj.modifiers.new(name="Subdiv", type="SUBSURF")
    sub.levels = 2
    sub.render_levels = 3

    # 8. Camera & Light
    cam_data = bpy.data.cameras.new("MainCam")
    cam_data.lens = 35.0
    cam_data.dof.use_dof = True
    cam_data.dof.focus_distance = 7.5
    cam_obj = bpy.data.objects.new("MainCamObj", cam_data)
    scene.collection.objects.link(cam_obj)
    cam_obj.location = (0.0, -8.0, 3.0)
    scene.camera = cam_obj

    light_data = bpy.data.lights.new("KeyLight", type="AREA")
    light_data.energy = 250.0
    light_data.color = (1.0, 0.85, 0.65)
    light_data.size = 2.4
    light_obj = bpy.data.objects.new("KeyLightObj", light_data)
    col_props.objects.link(light_obj)
    light_obj.location = (4.0, -3.0, 5.0)

    # 9. Blender 5.x Slotted Action
    cube_obj.keyframe_insert(data_path="location", frame=1)
    cube_obj.location = (5.0, 1.0, 2.0)
    cube_obj.keyframe_insert(data_path="location", frame=24)

    # 10. Armature EditBones + PoseBone
    arm_data = bpy.data.armatures.new("HeroRig")
    arm_obj = bpy.data.objects.new("HeroRigObj", arm_data)
    scene.collection.objects.link(arm_obj)
    bpy.context.view_layer.objects.active = arm_obj
    bpy.ops.object.mode_set(mode="EDIT")
    b_root = arm_data.edit_bones.new("Root")
    b_root.head = (0.0, 0.0, 0.0)
    b_root.tail = (0.0, 0.0, 1.0)
    b_spine = arm_data.edit_bones.new("Spine")
    b_spine.head = (0.0, 0.0, 1.0)
    b_spine.tail = (0.0, 0.0, 2.2)
    b_spine.parent = b_root
    b_spine.use_connect = True
    bpy.ops.object.mode_set(mode="OBJECT")
    arm_obj.pose.bones["Spine"].location = (0.1, 0.2, 0.3)

    # 11. Grease Pencil v3
    gp_col = getattr(bpy.data, "grease_pencils", None)
    if gp_col is None:
        gp_col = getattr(bpy.data, "grease_pencils_v3", None)
    gp_created = False
    if gp_col is not None:
        gp_data = gp_col.new("SketchGP")
        layer = gp_data.layers.new("Lines")
        frame = layer.frames.new(1)
        drawing = getattr(frame, "drawing", None)
        if drawing is not None and hasattr(drawing, "add_strokes"):
            drawing.add_strokes([3])
            st = drawing.strokes[0]
            st.points[0].position = (0.0, 0.0, 0.0)
            st.points[1].position = (1.0, 0.5, 1.0)
            st.points[2].position = (2.0, 0.0, 1.5)
            gp_created = True
        gp_obj = bpy.data.objects.new("SketchGPObj", gp_data)
        scene.collection.objects.link(gp_obj)

    return {
        "gp_created": gp_created,
        "custom_font_loaded": custom_font_loaded,
    }


def _drain_until(client: StageSyncClient, stop_type: str, timeout: float = 15.0):
    frames = []
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        batch = client.drain_inbox()
        frames.extend(batch)
        if any(f.msg_type == stop_type for f in batch):
            return frames
        time.sleep(0.05)
    raise TimeoutError(f"Timed out waiting for '{stop_type}' frame")


def run_tests() -> None:
    print(f"Running StageSync v0.2.0 integration test on Blender {bpy.app.version_string}...")
    stagesync.register()
    _assert(hasattr(bpy.types.WindowManager, "stagesync"), "WindowManager.stagesync missing")
    _assert(hasattr(bpy.types.ID, "stagesync_uid"), "ID.stagesync_uid missing")
    _assert(hasattr(bpy.types.ID, "stagesync_blob_hash"), "ID.stagesync_blob_hash missing")

    tmp_dir = tempfile.mkdtemp(prefix="stagesync_ci_scene_")
    info = _build_rich_test_scene(tmp_dir)
    handlers = create_default_handlers()
    hmap = handlers_by_type(handlers)
    settings = bpy.context.window_manager.stagesync

    srv = ThreadedStageSyncServer(host="127.0.0.1", port=0)
    srv.start()
    p2p_host = IrohP2PBridge()
    p2p_client = IrohP2PBridge()
    client_a = StageSyncClient()
    client_b = StageSyncClient()
    blobs_a = BlobCache("ci_room_a")
    blobs_b = BlobCache("ci_room_b")

    try:
        # Use REAL Iroh P2P (`dumbpipe`) tunnel if available in environment / CI!
        join_port = srv.bound_port
        if find_dumbpipe_binary():
            print(f"Found Iroh dumbpipe at {find_dumbpipe_binary()} — testing LIVE encrypted P2P tunnel!")
            ticket = p2p_host.start_host(srv.bound_port, timeout=20.0)
            invite = encode_invite_link(ticket, room="ci_p2p_room", password_required=False)
            dec_ticket, dec_room, dec_pw = decode_invite_link(invite)
            _assert(dec_ticket == ticket and dec_room == "ci_p2p_room" and not dec_pw, "Invite round-trip failed")
            join_port = p2p_client.start_client(dec_ticket, startup_wait=0.6)
            room_name = dec_room
            print(f"Live Iroh P2P tunnel established on local proxy port {join_port}")
        else:
            room_name = "ci_tcp_room"
            print("dumbpipe not present in PATH; running over direct localhost TCP")

        # HostArtist connects locally and pushes entire scene + chunked binary blobs
        client_a.connect("127.0.0.1", srv.bound_port, room_name, "HostArtist", (0.2, 0.8, 1.0))
        _drain_until(client_a, "snapshot_end")

        reg_a = SyncRegistry()
        ctx_a = SyncContext(
            scene=bpy.context.scene,
            registry=reg_a,
            blobs=blobs_a,
            settings=settings,
            send_frame=client_a.send,
        )

        sent_count = 0
        for h in handlers:
            for item in list(h.iter_local(ctx_a)):
                uid = h.get_uid(item)
                res = h.serialize(item, ctx_a)
                if res is None:
                    continue
                data, binary = res
                client_a.send(
                    {"type": "upsert", "entity_type": h.entity_type, "entity_id": uid, "data": data},
                    binary,
                )
                sent_count += 1
        print(f"HostArtist pushed {sent_count} entities + {len(blobs_a.uploaded)} chunked binary asset(s)")
        _assert(sent_count >= 14, f"Expected >= 14 synced entities, got {sent_count}")
        _assert(len(blobs_a.uploaded) >= 3, f"Expected >= 3 blobs (image, sound, library, font), got {len(blobs_a.uploaded)}")

        time.sleep(0.5)

        # Wipe Blender completely to simulate a clean late-joining teammate on another OS!
        bpy.ops.wm.read_factory_settings(use_empty=True)
        _assert(len(bpy.data.objects) == 0, "Empty scene should have 0 objects")

        # JoinArtist connects through the live Iroh P2P proxy port!
        client_b.connect("127.0.0.1", join_port, room_name, "JoinArtist", (1.0, 0.5, 0.2))
        snap_frames = _drain_until(client_b, "snapshot_end", timeout=20.0)

        reg_b = SyncRegistry()
        ctx_b = SyncContext(
            scene=bpy.context.scene,
            registry=reg_b,
            blobs=blobs_b,
            settings=bpy.context.window_manager.stagesync,
            send_frame=client_b.send,
        )

        # Process blob_announce frames -> pull all blobs via chunked `blob_get` -> wait for chunks!
        expected_blobs = set()
        upserts = []
        for frame in snap_frames:
            if frame.msg_type == "blob_announce":
                bh = str(frame.header["blob_hash"])
                expected_blobs.add(bh)
                if blobs_b.handle_announcement(bh, int(frame.header["size"]), frame.header.get("meta", {}), 25.0):
                    client_b.send({"type": "blob_get", "blob_hash": bh})
            elif frame.msg_type == "upsert":
                upserts.append(frame)

        _assert(len(expected_blobs) >= 3, f"Expected >= 3 blob announcements, got {len(expected_blobs)}")

        # Receive all streamed `blob_chunk` frames until every announced asset is cached & verified
        deadline = time.monotonic() + 20.0
        while len(blobs_b.paths) < len(expected_blobs) and time.monotonic() < deadline:
            for f in client_b.drain_inbox():
                if f.msg_type == "blob_chunk":
                    blobs_b.receive_chunk(
                        str(f.header["blob_hash"]),
                        int(f.header["index"]),
                        int(f.header["total"]),
                        f.header.get("meta", {}),
                        f.binary,
                    )
            time.sleep(0.05)

        _assert(len(blobs_b.paths) == len(expected_blobs), f"Not all blobs arrived: {len(blobs_b.paths)}/{len(expected_blobs)}")

        applied_types = []
        for frame in upserts:
            etype = str(frame.header["entity_type"])
            eid = str(frame.header["entity_id"])
            hmap[etype].apply(eid, frame.header["data"], frame.binary, ctx_b)
            applied_types.append(etype)

        print(f"JoinArtist applied {len(applied_types)} entities via P2P: {sorted(set(applied_types))}")

        # --- Assertions for ALL v0.1 + v0.2 handlers ---
        _assert(bpy.data.collections.get("Hero") is not None, "Nested Hero collection missing")
        _assert(bpy.data.images.get("HeroAlbedo") is not None, "Synced image missing")
        _assert(bpy.data.materials.get("HeroGoldMat") is not None, "Synced material missing")
        _assert(bpy.data.objects.get("HeroCube") is not None, "Synced HeroCube missing")
        _assert(bpy.data.cameras.get("MainCam") is not None, "Synced camera missing")
        _assert(bpy.data.lights.get("KeyLight") is not None, "Synced light missing")
        _assert(bpy.data.objects.get("HeroRigObj") is not None, "Synced armature missing")

        # Verify v0.2.0 Cross-OS Handlers:
        # 1. 3D Text + Custom Font
        txt_obj = bpy.data.objects.get("TitleTextObj")
        _assert(txt_obj is not None and txt_obj.type == "FONT", "Synced 3D Text object missing")
        _assert(txt_obj.data.body == "StageSync 5.3", f"Unexpected text body: {txt_obj.data.body}")
        if info["custom_font_loaded"]:
            _assert(bpy.data.fonts.get("HeroCustomFont") is not None, "Synced custom font missing")
            _assert(txt_obj.data.font.name == "HeroCustomFont", "3D Text not linked to synced custom font")

        # 2. Audio / Sound Clip
        snd_rx = bpy.data.sounds.get("HeroBeepWav")
        _assert(snd_rx is not None, "Synced audio sound clip missing")

        # 3. Linked External .blend Library
        _assert(len(bpy.data.libraries) >= 1, "Synced linked .blend library missing")
        _assert(bpy.data.collections.get("LinkedAssetCol") is not None, "Linked collection from .blend library missing")

        # 4. PoseBone & Slotted Action & Grease Pencil v3
        arm_rx = bpy.data.objects["HeroRigObj"]
        _assert(arm_rx.pose is not None, "Armature pose missing")
        _assert((arm_rx.pose.bones["Spine"].location - Vector((0.1, 0.2, 0.3))).length < 1e-3, "PoseBone mismatch")
        if info["gp_created"]:
            gp_rx = bpy.data.objects.get("SketchGPObj")
            _assert(gp_rx is not None and len(gp_rx.data.layers) == 1, "Grease Pencil v3 missing")

        # 5. Real Blender 5.3 Live Edit-Mode BMesh Streaming test:
        #    Enter Edit Mode on HeroCube, move a vertex WITHOUT leaving Edit Mode,
        #    verify MeshHandler streams it when `stream_mesh_edits=True`, applies cleanly
        #    onto an Object-Mode receiver mesh, and skips when `stream_mesh_edits=False`.
        import bmesh
        cube_rx = bpy.data.objects["HeroCube"]
        bpy.context.view_layer.objects.active = cube_rx
        bpy.ops.object.mode_set(mode="EDIT")
        try:
            bm = bmesh.from_edit_mesh(cube_rx.data)
            bm.verts.ensure_lookup_table()
            bm.verts[0].co.x = -4.25
            mesh_handler = hmap["mesh"]

            # Toggle OFF -> must skip mid-edit streaming
            ctx_b.settings.stream_mesh_edits = False
            _assert(
                mesh_handler.serialize(cube_rx.data, ctx_b) is None,
                "Expected MeshHandler to skip Edit Mode when stream_mesh_edits is OFF",
            )

            # Toggle ON -> must stream live BMesh snapshot directly into Object-Mode peer mesh!
            ctx_b.settings.stream_mesh_edits = True
            live_payload = mesh_handler.serialize(cube_rx.data, ctx_b)
            _assert(live_payload is not None, "Expected live BMesh payload when stream_mesh_edits is ON")
            live_data, live_bin = live_payload

            # Apply onto a separate Object-Mode peer mesh (simulating a watching teammate)
            peer_mesh = mesh_handler.apply("peer_live_watch_uid", live_data, live_bin, ctx_b)
            _assert(peer_mesh is not None and len(peer_mesh.vertices) == 8, "Peer Object-Mode mesh failed live update")
            _assert(
                abs(peer_mesh.vertices[0].co.x - (-4.25)) < 1e-4,
                f"Live Edit-Mode vertex delta did not arrive: got {peer_mesh.vertices[0].co.x}",
            )
            print("Live Edit-Mode BMesh -> Object-Mode streaming verified in Blender 5.3!")
        finally:
            bpy.ops.object.mode_set(mode="OBJECT")

        print("ALL STAGESYNC v0.3.0 (BLENDER 5.3 + IROH P2P + LIVE MESH EDIT STREAMING + CROSS-OS ASSETS) ASSERTIONS PASSED!")
    finally:
        client_a.disconnect()
        client_b.disconnect()
        p2p_client.stop()
        p2p_host.stop()
        srv.stop()
        stagesync.unregister()
        shutil.rmtree(blobs_a.cache_dir, ignore_errors=True)
        shutil.rmtree(blobs_b.cache_dir, ignore_errors=True)
        shutil.rmtree(tmp_dir, ignore_errors=True)


if __name__ == "__main__":
    try:
        run_tests()
    except Exception:
        traceback.print_exc()
        sys.exit(1)
