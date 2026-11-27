"""
Fast NumPy bulk-transfer sync handler for Blender 5.3 Meshes.

Uses `foreach_get` / `foreach_set` with raw binary frames (zero base64 bloat)
to sync vertices, edges, polygons, smooth flags, UV layers, and material slots.
"""

from __future__ import annotations

from typing import Any, Dict, Iterable, List, Optional, Tuple

import bpy
import numpy as np

from ..core.registry import ensure_uid, set_uid
from .base import BaseSyncHandler, SyncContext, find_datablock_by_uid


class MeshHandler(BaseSyncHandler):
    entity_type = "mesh"
    pref_flag = "sync_meshes"

    def iter_local(self, ctx: SyncContext) -> Iterable[Any]:
        return list(bpy.data.meshes)

    def find_by_uid(self, uid: str) -> Optional[Any]:
        return find_datablock_by_uid(bpy.data.meshes, uid)

    def serialize(self, item: Any, ctx: SyncContext) -> Optional[Tuple[Dict[str, Any], bytes]]:
        # Skip mesh actively in Edit Mode until user exits (edit-mode bmesh isn't flushed to Mesh yet)
        if getattr(item, "is_editmode", False):
            return None

        n_verts = len(item.vertices)
        n_edges = len(item.edges)
        n_loops = len(item.loops)
        n_polys = len(item.polygons)

        chunks: List[bytes] = []
        layout: List[Dict[str, Any]] = []

        def _pack(key: str, arr: np.ndarray) -> None:
            raw = np.ascontiguousarray(arr).tobytes()
            layout.append({"key": key, "dtype": str(arr.dtype), "size": len(raw)})
            chunks.append(raw)

        if n_verts > 0:
            v_co = np.empty(n_verts * 3, dtype=np.float32)
            item.vertices.foreach_get("co", v_co)
            _pack("verts", v_co)

        if n_edges > 0:
            e_verts = np.empty(n_edges * 2, dtype=np.int32)
            item.edges.foreach_get("vertices", e_verts)
            _pack("edges", e_verts)

        if n_loops > 0:
            l_verts = np.empty(n_loops, dtype=np.int32)
            item.loops.foreach_get("vertex_index", l_verts)
            _pack("loop_verts", l_verts)

        if n_polys > 0:
            p_starts = np.empty(n_polys, dtype=np.int32)
            p_totals = np.empty(n_polys, dtype=np.int32)
            p_smooth = np.empty(n_polys, dtype=np.bool_)
            p_mat = np.empty(n_polys, dtype=np.int32)
            item.polygons.foreach_get("loop_start", p_starts)
            item.polygons.foreach_get("loop_total", p_totals)
            item.polygons.foreach_get("use_smooth", p_smooth)
            item.polygons.foreach_get("material_index", p_mat)
            _pack("poly_starts", p_starts)
            _pack("poly_totals", p_totals)
            _pack("poly_smooth", p_smooth)
            _pack("poly_mat", p_mat)

        uv_names: List[str] = []
        active_uv = item.uv_layers.active.name if item.uv_layers.active else ""
        if n_loops > 0:
            for uv_layer in item.uv_layers:
                uv_names.append(uv_layer.name)
                uv_buf = np.empty(n_loops * 2, dtype=np.float32)
                uv_layer.uv.foreach_get("vector", uv_buf)
                _pack(f"uv:{uv_layer.name}", uv_buf)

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

        if getattr(mesh, "is_editmode", False):
            return mesh

        # Unpack binary buffers according to layout descriptor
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
