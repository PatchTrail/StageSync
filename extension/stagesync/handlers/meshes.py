"""
Fast NumPy bulk-transfer sync handler for Blender 5.3 Meshes (v0.3.0).

Supports two clean workflows controlled by `settings.stream_mesh_edits`:
  1. Stream Mesh Edits Live (ON by default):
       While an artist is inside Edit Mode (`Tab`), StageSync reads a safe,
       read-only snapshot from Blender's live `BMesh` (`bmesh.from_edit_mesh`)
       and streams vertex/edge/face/UV changes in real time. Teammates stay in
       Object Mode (or Viewer-Only mode) and watch the mesh deform live!
       Meshes exceeding `stream_mesh_max_verts` (default 50,000) automatically
       fall back to syncing when exiting Edit Mode so heavy sculpts never lag.
  2. Sync on Edit-Mode Exit (OFF):
       Skips mid-Edit-Mode updates and pushes the finished mesh cleanly when the
       artist exits Edit Mode back to Object Mode.
"""

from __future__ import annotations

from typing import Any, Dict, Iterable, List, Optional, Tuple

import bmesh
import bpy
import numpy as np

from ..core.registry import ensure_uid, set_uid
from .base import BaseSyncHandler, SyncContext, find_datablock_by_uid


def _pack_chunk(
    chunks: List[bytes],
    layout: List[Dict[str, Any]],
    key: str,
    arr: np.ndarray,
) -> None:
    """Append a contiguous NumPy buffer to the binary payload and record its layout metadata."""
    raw = np.ascontiguousarray(arr).tobytes()
    layout.append({"key": key, "dtype": str(arr.dtype), "size": len(raw)})
    chunks.append(raw)


def _serialize_edit_bmesh(item: Any, max_verts: int) -> Optional[Tuple[Dict[str, Any], bytes]]:
    """
    Read a read-only geometry snapshot from a Mesh currently open in Edit Mode.
    Produces the exact same binary layout as Object-Mode `foreach_get`, so
    teammates in Object Mode (or Viewer-Only mode) apply it directly in real time.

    Note: We never call `bm.free()` on `bmesh.from_edit_mesh(item)` because Blender
    owns that live Edit Mode BMesh!
    """
    try:
        bm = bmesh.from_edit_mesh(item)
    except Exception:
        return None

    n_verts = len(bm.verts)
    if max_verts > 0 and n_verts > max_verts:
        # Giant mesh/sculpt: skip mid-edit streaming; it will still sync on Edit Mode exit.
        return None

    bm.verts.ensure_lookup_table()
    bm.edges.ensure_lookup_table()
    bm.faces.ensure_lookup_table()
    bm.verts.index_update()

    n_edges = len(bm.edges)
    n_polys = len(bm.faces)
    n_loops = sum(len(f.loops) for f in bm.faces)

    chunks: List[bytes] = []
    layout: List[Dict[str, Any]] = []

    if n_verts > 0:
        v_co = np.empty(n_verts * 3, dtype=np.float32)
        for i, v in enumerate(bm.verts):
            co = v.co
            base = i * 3
            v_co[base] = co.x
            v_co[base + 1] = co.y
            v_co[base + 2] = co.z
        _pack_chunk(chunks, layout, "verts", v_co)

    if n_edges > 0:
        e_verts = np.empty(n_edges * 2, dtype=np.int32)
        for i, e in enumerate(bm.edges):
            base = i * 2
            e_verts[base] = e.verts[0].index
            e_verts[base + 1] = e.verts[1].index
        _pack_chunk(chunks, layout, "edges", e_verts)

    if n_loops > 0:
        l_verts = np.empty(n_loops, dtype=np.int32)
        p_starts = np.empty(n_polys, dtype=np.int32)
        p_totals = np.empty(n_polys, dtype=np.int32)
        p_smooth = np.empty(n_polys, dtype=np.bool_)
        p_mat = np.empty(n_polys, dtype=np.int32)

        cursor = 0
        for p_idx, face in enumerate(bm.faces):
            f_len = len(face.loops)
            p_starts[p_idx] = cursor
            p_totals[p_idx] = f_len
            p_smooth[p_idx] = bool(face.smooth)
            p_mat[p_idx] = int(face.material_index)
            for lp in face.loops:
                l_verts[cursor] = lp.vert.index
                cursor += 1

        _pack_chunk(chunks, layout, "loop_verts", l_verts)
        _pack_chunk(chunks, layout, "poly_starts", p_starts)
        _pack_chunk(chunks, layout, "poly_totals", p_totals)
        _pack_chunk(chunks, layout, "poly_smooth", p_smooth)
        _pack_chunk(chunks, layout, "poly_mat", p_mat)

    uv_names: List[str] = []
    active_uv_layer = bm.loops.layers.uv.active
    active_uv = active_uv_layer.name if active_uv_layer is not None else ""
    if n_loops > 0:
        for uv_layer in bm.loops.layers.uv.values():
            uv_names.append(uv_layer.name)
            uv_buf = np.empty(n_loops * 2, dtype=np.float32)
            cursor = 0
            for face in bm.faces:
                for lp in face.loops:
                    uv = lp[uv_layer].uv
                    uv_buf[cursor] = uv.x
                    uv_buf[cursor + 1] = uv.y
                    cursor += 2
            _pack_chunk(chunks, layout, f"uv:{uv_layer.name}", uv_buf)

    mat_uids: List[Optional[str]] = [
        ensure_uid(m) if m is not None else None for m in item.materials
    ]

    data = {
        "name": item.name,
        "n_verts": n_verts,
        "n_edges": n_edges,
        "n_loops": n_loops,
        "n_polys": n_polys,
        "uv_names": uv_names,
        "active_uv": active_uv,
        "materials": mat_uids,
        "layout": layout,
    }
    return data, b"".join(chunks)


class MeshHandler(BaseSyncHandler):
    """Syncs Blender Meshes (both Object Mode via fast NumPy and live Edit Mode via BMesh)."""

    entity_type = "mesh"
    pref_flag = "sync_meshes"

    def iter_local(self, ctx: SyncContext) -> Iterable[Any]:
        return list(bpy.data.meshes)

    def find_by_uid(self, uid: str) -> Optional[Any]:
        return find_datablock_by_uid(bpy.data.meshes, uid)

    def serialize(self, item: Any, ctx: SyncContext) -> Optional[Tuple[Dict[str, Any], bytes]]:
        # Handle Meshes currently open in Edit Mode (`Tab`)
        if getattr(item, "is_editmode", False):
            stream_live = bool(getattr(ctx.settings, "stream_mesh_edits", True)) if ctx.settings else True
            if not stream_live:
                return None
            max_verts = int(getattr(ctx.settings, "stream_mesh_max_verts", 50000)) if ctx.settings else 50000
            return _serialize_edit_bmesh(item, max_verts=max_verts)

        # Standard Object-Mode fast NumPy bulk path
        n_verts = len(item.vertices)
        n_edges = len(item.edges)
        n_loops = len(item.loops)
        n_polys = len(item.polygons)

        chunks: List[bytes] = []
        layout: List[Dict[str, Any]] = []

        if n_verts > 0:
            v_co = np.empty(n_verts * 3, dtype=np.float32)
            item.vertices.foreach_get("co", v_co)
            _pack_chunk(chunks, layout, "verts", v_co)

        if n_edges > 0:
            e_verts = np.empty(n_edges * 2, dtype=np.int32)
            item.edges.foreach_get("vertices", e_verts)
            _pack_chunk(chunks, layout, "edges", e_verts)

        if n_loops > 0:
            l_verts = np.empty(n_loops, dtype=np.int32)
            item.loops.foreach_get("vertex_index", l_verts)
            _pack_chunk(chunks, layout, "loop_verts", l_verts)

        if n_polys > 0:
            p_starts = np.empty(n_polys, dtype=np.int32)
            p_totals = np.empty(n_polys, dtype=np.int32)
            p_smooth = np.empty(n_polys, dtype=np.bool_)
            p_mat = np.empty(n_polys, dtype=np.int32)
            item.polygons.foreach_get("loop_start", p_starts)
            item.polygons.foreach_get("loop_total", p_totals)
            item.polygons.foreach_get("use_smooth", p_smooth)
            item.polygons.foreach_get("material_index", p_mat)
            _pack_chunk(chunks, layout, "poly_starts", p_starts)
            _pack_chunk(chunks, layout, "poly_totals", p_totals)
            _pack_chunk(chunks, layout, "poly_smooth", p_smooth)
            _pack_chunk(chunks, layout, "poly_mat", p_mat)

        uv_names: List[str] = []
        active_uv = item.uv_layers.active.name if item.uv_layers.active else ""
        if n_loops > 0:
            for uv_layer in item.uv_layers:
                uv_names.append(uv_layer.name)
                uv_buf = np.empty(n_loops * 2, dtype=np.float32)
                uv_layer.uv.foreach_get("vector", uv_buf)
                _pack_chunk(chunks, layout, f"uv:{uv_layer.name}", uv_buf)

        mat_uids: List[Optional[str]] = [
            ensure_uid(m) if m is not None else None for m in item.materials
        ]

        data = {
            "name": item.name,
            "n_verts": n_verts,
            "n_edges": n_edges,
            "n_loops": n_loops,
            "n_polys": n_polys,
            "uv_names": uv_names,
            "active_uv": active_uv,
            "materials": mat_uids,
            "layout": layout,
        }
        return data, b"".join(chunks)

    def apply(self, uid: str, data: Dict[str, Any], binary: bytes, ctx: SyncContext) -> Optional[Any]:
        mesh = self.find_by_uid(uid)
        name = str(data.get("name", "Mesh"))
        if mesh is None:
            mesh = bpy.data.meshes.new(name)
            set_uid(mesh, uid)
        elif mesh.name != name:
            mesh.name = name

        # Never clobber a mesh the local user currently has open in Edit Mode
        if getattr(mesh, "is_editmode", False):
            return mesh

        # Unpack binary NumPy buffers according to the layout descriptor
        arrays: Dict[str, np.ndarray] = {}
        offset = 0
        for part in data.get("layout", []):
            sz = int(part["size"])
            dt = np.dtype(str(part["dtype"]))
            arrays[str(part["key"])] = np.frombuffer(binary, dtype=dt, count=sz // dt.itemsize, offset=offset)
            offset += sz

        n_verts = int(data.get("n_verts", 0))
        n_edges = int(data.get("n_edges", 0))
        n_loops = int(data.get("n_loops", 0))
        n_polys = int(data.get("n_polys", 0))

        mesh.clear_geometry()

        if n_verts > 0:
            mesh.vertices.add(n_verts)
            mesh.vertices.foreach_set("co", arrays["verts"])
        if n_edges > 0:
            mesh.edges.add(n_edges)
            mesh.edges.foreach_set("vertices", arrays["edges"])
        if n_loops > 0:
            mesh.loops.add(n_loops)
            mesh.loops.foreach_set("vertex_index", arrays["loop_verts"])
        if n_polys > 0:
            mesh.polygons.add(n_polys)
            mesh.polygons.foreach_set("loop_start", arrays["poly_starts"])
            mesh.polygons.foreach_set("loop_total", arrays["poly_totals"])
            mesh.polygons.foreach_set("use_smooth", arrays["poly_smooth"])
            mesh.polygons.foreach_set("material_index", arrays["poly_mat"])

        # Rebuild UV layers cleanly
        while len(mesh.uv_layers) > 0:
            mesh.uv_layers.remove(mesh.uv_layers[0])
        if n_loops > 0:
            for uv_name in data.get("uv_names", []):
                key = f"uv:{uv_name}"
                if key in arrays:
                    uv_layer = mesh.uv_layers.new(name=str(uv_name))
                    uv_layer.uv.foreach_set("vector", arrays[key])
            active_uv = str(data.get("active_uv", ""))
            if active_uv and active_uv in mesh.uv_layers:
                mesh.uv_layers.active = mesh.uv_layers[active_uv]

        # Re-link material slots
        mesh.materials.clear()
        for m_uid in data.get("materials", []):
            if m_uid:
                mat = find_datablock_by_uid(bpy.data.materials, str(m_uid))
                mesh.materials.append(mat)
            else:
                mesh.materials.append(None)

        mesh.update(calc_edges=(n_edges == 0 and n_polys > 0))
        mesh.validate(verbose=False)
        return mesh

    def delete(self, uid: str, ctx: SyncContext) -> None:
        mesh = self.find_by_uid(uid)
        if mesh is not None:
            bpy.data.meshes.remove(mesh, do_unlink=True)
