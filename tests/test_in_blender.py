"""
Real Headless Blender 5.3 Integration Test for StageSync.

Run inside Blender 5.3 CI:
  blender --background --factory-startup --python tests/test_in_blender.py

Verifies:
  1. Clean extension registration & unregistration on Blender 5.3
  2. Real end-to-end sync across a live StageSyncServer (Serialize -> Network -> Empty Scene -> Apply)
     covering Collections, Packed Image Textures, Materials/Shader Nodes, Meshes + UVs,
     Cameras, Lights, Armatures + Pose Bones, Slotted Actions (ChannelBags), Modifiers,
     and Grease Pencil v3!
"""

from __future__ import annotations

import os
import sys
import time
import traceback

import bpy
from mathutils import Vector

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EXT_PARENT = os.path.join(ROOT, "extension")
if EXT_PARENT not in sys.path:
    sys.path.insert(0, EXT_PARENT)

import stagesync  # noqa: E402
from stagesync.core.client import StageSyncClient  # noqa: E402
from stagesync.core.registry import SyncRegistry, ensure_uid  # noqa: E402
from stagesync.core.server import ThreadedStageSyncServer  # noqa: E402
from stagesync.handlers import create_default_handlers, handlers_by_type  # noqa: E402
from stagesync.handlers.base import SyncContext  # noqa: E402


def _assert(cond: bool, msg: str) -> None:
    if not cond:
        raise AssertionError(msg)


def _build_rich_test_scene() -> dict:
    """Create a Blender 5.3 scene exercising every StageSync handler."""
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene

    # 1. Nested collections
    col_props = bpy.data.collections.new("Props")
    col_hero = bpy.data.collections.new("Hero")
    scene.collection.children.link(col_props)
    col_props.children.link(col_hero)

    # 2. Packed image texture (4x4 green/gold pattern)
    img = bpy.data.images.new("HeroAlbedo", width=4, height=4, alpha=True)
    img.pixels = [0.95, 0.72, 0.25, 1.0] * 16
    img.pack()

    # 3. Material with Principled BSDF wired to Image Texture
    mat = bpy.data.materials.new("HeroGoldMat")
    if hasattr(mat, "use_nodes"):
        mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()
    out_n = nt.nodes.new("ShaderNodeOutputMaterial")
    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
    tex_n = nt.nodes.new("ShaderNodeTexImage")
    tex_n.image = img
    bsdf.inputs["Roughness"].default_value = 0.22
    nt.links.new(tex_n.outputs["Color"], bsdf.inputs["Base Color"])
    nt.links.new(bsdf.outputs["BSDF"], out_n.inputs["Surface"])

    # 4. Mesh with UV layer, smooth flag, material slot, and Subsurf modifier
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

    # 5. Camera & Light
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

    # 6. Blender 5.x Slotted Action on HeroCube
    cube_obj.keyframe_insert(data_path="location", frame=1)
    cube_obj.location = (5.0, 1.0, 2.0)
    cube_obj.keyframe_insert(data_path="location", frame=24)

    # 7. Armature with parent/child EditBones + posed PoseBone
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

    # 8. Grease Pencil v3 (if available in this Blender build)
    gp_col = getattr(bpy.data, "grease_pencils", None) or getattr(bpy.data, "grease_pencils_v3", None)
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
        "cube_uid": ensure_uid(cube_obj),
        "mesh_uid": ensure_uid(mesh),
        "mat_uid": ensure_uid(mat),
        "img_uid": ensure_uid(img),
        "cam_uid": ensure_uid(cam_data),
        "light_uid": ensure_uid(light_data),
        "arm_uid": ensure_uid(arm_data),
        "arm_obj_uid": ensure_uid(arm_obj),
        "col_hero_uid": ensure_uid(col_hero),
        "gp_created": gp_created,
    }


def _drain_until(client: StageSyncClient, stop_type: str, timeout: float = 10.0):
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
    print(f"Running StageSync Blender integration test on Blender {bpy.app.version_string}...")
    stagesync.register()
    _assert(hasattr(bpy.types.WindowManager, "stagesync"), "WindowManager.stagesync missing after register()")
    _assert(hasattr(bpy.types.ID, "stagesync_uid"), "ID.stagesync_uid missing after register()")

    uids = _build_rich_test_scene()
    handlers = create_default_handlers()
    hmap = handlers_by_type(handlers)
    settings = bpy.context.window_manager.stagesync

    # Spin up live StageSync server and push entire scene from Client A
    srv = ThreadedStageSyncServer(host="127.0.0.1", port=0)
    srv.start()
    client_a = StageSyncClient()
    client_b = StageSyncClient()

    try:
        client_a.connect("127.0.0.1", srv.bound_port, "ci_room", "HostArtist", (0.2, 0.8, 1.0))
        _drain_until(client_a, "snapshot_end")

        reg_a = SyncRegistry()
        ctx_a = SyncContext(
            scene=bpy.context.scene,
            registry=reg_a,
            settings=settings,
            send_blob=lambda h, m, b: client_a.send({"type": "blob_put", "blob_hash": h, "meta": m}, b),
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
        print(f"HostArtist pushed {sent_count} entities + {len(reg_a.blobs)} binary texture blob(s)")
        _assert(sent_count >= 10, f"Expected >= 10 synced entities, got {sent_count}")
        _assert(len(reg_a.blobs) >= 1, "Expected at least 1 packed texture blob uploaded")

        # Give server a moment to commit all outbound frames from Client A
        time.sleep(0.4)

        # Wipe Blender completely to simulate a brand-new late-joining teammate!
        bpy.ops.wm.read_factory_settings(use_empty=True)
        _assert(len(bpy.data.objects) == 0, "Factory empty scene should have 0 objects")

        # Client B joins the room and receives the compacted room snapshot
        client_b.connect("127.0.0.1", srv.bound_port, "ci_room", "JoinArtist", (1.0, 0.5, 0.2))
        snap_frames = _drain_until(client_b, "snapshot_end")

        reg_b = SyncRegistry()
        ctx_b = SyncContext(
            scene=bpy.context.scene,
            registry=reg_b,
            settings=bpy.context.window_manager.stagesync,
            send_blob=lambda h, m, b: None,
        )

        applied_types = []
        for frame in snap_frames:
            if frame.msg_type == "blob_data":
                reg_b.store_blob(str(frame.header["blob_hash"]), frame.binary)
            elif frame.msg_type == "upsert":
                etype = str(frame.header["entity_type"])
                eid = str(frame.header["entity_id"])
                handler = hmap[etype]
                handler.apply(eid, frame.header["data"], frame.binary, ctx_b)
                applied_types.append(etype)

        print(f"JoinArtist applied {len(applied_types)} snapshot entities: {sorted(set(applied_types))}")

        # --- Assertions verifying round-trip fidelity in real Blender 5.3! ---
        # 1. Nested collections
        col_hero = bpy.data.collections.get("Hero")
        col_props = bpy.data.collections.get("Props")
        _assert(col_props is not None and col_hero is not None, "Nested collections missing")
        _assert("Hero" in col_props.children, "Hero collection not nested under Props")

        # 2. Packed Image Texture
        img_rx = bpy.data.images.get("HeroAlbedo")
        _assert(img_rx is not None, "Synced image texture missing")
        _assert(tuple(img_rx.size) == (4, 4), f"Unexpected texture size {tuple(img_rx.size)}")

        # 3. Material & Shader Node Links
        mat_rx = bpy.data.materials.get("HeroGoldMat")
        _assert(mat_rx is not None and mat_rx.node_tree is not None, "Synced material missing")
        tex_nodes = [n for n in mat_rx.node_tree.nodes if n.bl_idname == "ShaderNodeTexImage"]
        _assert(len(tex_nodes) == 1 and tex_nodes[0].image == img_rx, "Image Texture node not linked to synced image")
        _assert(len(mat_rx.node_tree.links) >= 2, "Material shader links missing")

        # 4. Mesh geometry, UVs, material slot, and Modifier
        cube_rx = bpy.data.objects.get("HeroCube")
        _assert(cube_rx is not None and cube_rx.type == "MESH", "HeroCube object missing")
        _assert(len(cube_rx.data.vertices) == 8, f"Expected 8 verts, got {len(cube_rx.data.vertices)}")
        _assert(len(cube_rx.data.polygons) == 6, f"Expected 6 faces, got {len(cube_rx.data.polygons)}")
        _assert("UVMap" in cube_rx.data.uv_layers, "UVMap layer missing")
        _assert(len(cube_rx.data.materials) == 1 and cube_rx.data.materials[0] == mat_rx, "Mesh material slot mismatch")
        _assert((cube_rx.location - Vector((5.0, 1.0, 2.0))).length < 1e-3, f"Unexpected cube location {cube_rx.location}")
        _assert("Subdiv" in cube_rx.modifiers and cube_rx.modifiers["Subdiv"].levels == 2, "Subsurf modifier missing")

        # 5. Camera & Light
        cam_rx = bpy.data.cameras.get("MainCam")
        _assert(cam_rx is not None and abs(cam_rx.lens - 35.0) < 1e-3, "Camera lens mismatch")
        _assert(bpy.context.scene.camera is not None and bpy.context.scene.camera.data == cam_rx, "Active camera mismatch")
        light_rx = bpy.data.lights.get("KeyLight")
        _assert(light_rx is not None and light_rx.type == "AREA" and abs(light_rx.energy - 250.0) < 1e-2, "Light mismatch")

        # 6. Blender 5.x Slotted Action & Keyframes
        _assert(cube_rx.animation_data is not None and cube_rx.animation_data.action is not None, "Action missing on HeroCube")
        act_rx = cube_rx.animation_data.action
        fcurve_count = 0
        if hasattr(act_rx, "layers"):
            for lyr in act_rx.layers:
                for st in lyr.strips:
                    for bag in getattr(st, "channelbags", []):
                        fcurve_count += len(bag.fcurves)
        elif hasattr(act_rx, "fcurves"):
            fcurve_count = len(act_rx.fcurves)
        _assert(fcurve_count >= 3, f"Expected >= 3 location F-Curves in synced Action, got {fcurve_count}")

        # 7. Armature EditBones & PoseBone
        arm_rx = bpy.data.objects.get("HeroRigObj")
        _assert(arm_rx is not None and arm_rx.type == "ARMATURE", "Armature object missing")
        _assert("Root" in arm_rx.data.bones and "Spine" in arm_rx.data.bones, "Armature bones missing")
        _assert(arm_rx.data.bones["Spine"].parent.name == "Root", "Armature bone parent link missing")
        spine_loc = arm_rx.pose.bones["Spine"].location
        _assert((spine_loc - Vector((0.1, 0.2, 0.3))).length < 1e-3, f"PoseBone location mismatch: {spine_loc}")

        # 8. Grease Pencil v3
        if uids["gp_created"]:
            gp_rx_obj = bpy.data.objects.get("SketchGPObj")
            _assert(gp_rx_obj is not None and len(gp_rx_obj.data.layers) == 1, "Grease Pencil v3 layer missing")
            frames = gp_rx_obj.data.layers[0].frames
            _assert(len(frames) >= 1, "Grease Pencil v3 frame missing")
            drawing = getattr(frames[0], "drawing", None)
            _assert(drawing is not None and len(drawing.strokes) == 1, "Grease Pencil v3 stroke missing")
            _assert(len(drawing.strokes[0].points) == 3, "Grease Pencil v3 stroke points mismatch")

        print("ALL BLENDER 5.3 ROUND-TRIP INTEGRATION ASSERTIONS PASSED!")
    finally:
        client_a.disconnect()
        client_b.disconnect()
        srv.stop()
        stagesync.unregister()


if __name__ == "__main__":
    try:
        run_tests()
    except Exception:
        traceback.print_exc()
        sys.exit(1)
