"""
Blender 5.3 3D Viewport Presence & Soft-Lock Overlay using the modern `gpu` module.

Zero legacy `bgl` calls — draws colored teammate camera frustums, floating name
tags, and soft-locked object bounding boxes.
"""

from __future__ import annotations

from typing import Any, List, Optional, Tuple

import blf
import bpy
from bpy_extras import view3d_utils
import gpu
from gpu_extras.batch import batch_for_shader
from mathutils import Matrix, Vector

from ..core.sync_manager import get_manager
from ..handlers.base import find_datablock_by_uid


_HANDLE_3D: Optional[Any] = None
_HANDLE_2D: Optional[Any] = None


def _frustum_segments(inv_mat: Matrix, scale: float = 0.65) -> List[Tuple[float, float, float]]:
    """Build 8 line segments forming a wireframe camera pyramid in world space."""
    origin = inv_mat @ Vector((0.0, 0.0, 0.0))
    c1 = inv_mat @ Vector((-0.45 * scale, -0.3 * scale, -1.0 * scale))
    c2 = inv_mat @ Vector((0.45 * scale, -0.3 * scale, -1.0 * scale))
    c3 = inv_mat @ Vector((0.45 * scale, 0.3 * scale, -1.0 * scale))
    c4 = inv_mat @ Vector((-0.45 * scale, 0.3 * scale, -1.0 * scale))
    pts = [
        origin, c1, origin, c2, origin, c3, origin, c4,
        c1, c2, c2, c3, c3, c4, c4, c1,
    ]
    return [(p.x, p.y, p.z) for p in pts]


def _bbox_segments(obj: Any) -> List[Tuple[float, float, float]]:
    corners = [obj.matrix_world @ Vector(b) for b in obj.bound_box]
    edges = (
        (0, 1), (1, 2), (2, 3), (3, 0),
        (4, 5), (5, 6), (6, 7), (7, 4),
        (0, 4), (1, 5), (2, 6), (3, 7),
    )
    pts: List[Tuple[float, float, float]] = []
    for a, b in edges:
        pa, pb = corners[a], corners[b]
        pts.append((pa.x, pa.y, pa.z))
        pts.append((pb.x, pb.y, pb.z))
    return pts


def _draw_3d() -> None:
    mgr = get_manager()
    if not mgr.is_connected:
        return
    wm = getattr(bpy.context, "window_manager", None)
    settings = getattr(wm, "stagesync", None) if wm else None
    if settings and not getattr(settings, "show_presence", True):
        return

    shader = gpu.shader.from_builtin("UNIFORM_COLOR")
    gpu.state.blend_set("ALPHA")
    gpu.state.line_width_set(2.0)

    try:
        # 1. Draw teammate camera frustums
        for cid, pres in list(mgr.peer_presence.items()):
            raw_mat = pres.get("view_matrix")
            if not raw_mat or len(raw_mat) != 4:
                continue
            peer = mgr.peers.get(cid, {})
            col = peer.get("color", [0.25, 0.72, 1.0])
            mat = Matrix(raw_mat)
            coords = _frustum_segments(mat)
            batch = batch_for_shader(shader, "LINES", {"pos": coords})
            shader.bind()
            shader.uniform_float("color", (float(col[0]), float(col[1]), float(col[2]), 0.85))
            batch.draw(shader)

        # 2. Draw bounding box highlights around objects soft-locked by teammates
        for entity_id, holder_id in list(mgr.locks.items()):
            if holder_id == mgr.client_id:
                continue
            obj = find_datablock_by_uid(bpy.data.objects, entity_id)
            if obj is None or obj.hide_viewport:
                continue
            peer = mgr.peers.get(holder_id, {})
            col = peer.get("color", [1.0, 0.55, 0.15])
            coords = _bbox_segments(obj)
            batch = batch_for_shader(shader, "LINES", {"pos": coords})
            shader.bind()
            shader.uniform_float("color", (float(col[0]), float(col[1]), float(col[2]), 0.75))
            batch.draw(shader)
    finally:
        gpu.state.line_width_set(1.0)
        gpu.state.blend_set("NONE")


def _draw_2d() -> None:
    mgr = get_manager()
    if not mgr.is_connected:
        return
    wm = getattr(bpy.context, "window_manager", None)
    settings = getattr(wm, "stagesync", None) if wm else None
    if settings and not getattr(settings, "show_presence", True):
        return

    region = bpy.context.region
    rv3d = bpy.context.region_data
    if region is None or rv3d is None:
        return

    font_id = 0
    blf.size(font_id, 13)
    for cid, pres in list(mgr.peer_presence.items()):
        vpos = pres.get("view_pos")
        if not vpos or len(vpos) != 3:
            continue
        peer = mgr.peers.get(cid, {})
        name = str(peer.get("name", cid[:6]))
        if peer.get("viewer_only"):
            name = f"{name} (Viewer)"
        col = peer.get("color", [0.25, 0.72, 1.0])
        pt_2d = view3d_utils.location_3d_to_region_2d(region, rv3d, Vector(vpos))
        if pt_2d is None:
            continue
        blf.position(font_id, pt_2d.x + 8.0, pt_2d.y + 8.0, 0.0)
        blf.color(font_id, float(col[0]), float(col[1]), float(col[2]), 1.0)
        blf.draw(font_id, name)


def register_overlay() -> None:
    global _HANDLE_3D, _HANDLE_2D
    if _HANDLE_3D is None:
        _HANDLE_3D = bpy.types.SpaceView3D.draw_handler_add(_draw_3d, (), "WINDOW", "POST_VIEW")
    if _HANDLE_2D is None:
        _HANDLE_2D = bpy.types.SpaceView3D.draw_handler_add(_draw_2d, (), "WINDOW", "POST_PIXEL")


def unregister_overlay() -> None:
    global _HANDLE_3D, _HANDLE_2D
    if _HANDLE_3D is not None:
        bpy.types.SpaceView3D.draw_handler_remove(_HANDLE_3D, "WINDOW")
        _HANDLE_3D = None
    if _HANDLE_2D is not None:
        bpy.types.SpaceView3D.draw_handler_remove(_HANDLE_2D, "WINDOW")
        _HANDLE_2D = None
