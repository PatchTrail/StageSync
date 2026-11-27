"""
Sync handler for Blender 5.x Grease Pencil v3 (`bpy.data.grease_pencils`).

Syncs Grease Pencil v3 layers, frames, and stroke point geometry cleanly using
Blender 5.x's Drawing/Curves API with defensive compatibility checks.
"""

from __future__ import annotations

from typing import Any, Dict, Iterable, List, Optional, Tuple

import bpy

from ..core.registry import set_uid
from .base import BaseSyncHandler, SyncContext, find_datablock_by_uid


def _gp_collection() -> Any:
    col = getattr(bpy.data, "grease_pencils", None)
    return col if col is not None else getattr(bpy.data, "grease_pencils_v3", None)


def _serialize_drawing(drawing: Any) -> Dict[str, Any]:
    strokes_out: List[Dict[str, Any]] = []
    strokes = getattr(drawing, "strokes", None)
    if strokes is None:
        return {"strokes": strokes_out}

    for st in strokes:
        pts = []
        for p in st.points:
            pos = p.position
            pts.append(
                {
                    "p": [round(float(pos[0]), 5), round(float(pos[1]), 5), round(float(pos[2]), 5)],
                    "r": round(float(getattr(p, "radius", 0.01)), 5),
                    "o": round(float(getattr(p, "opacity", 1.0)), 4),
                }
            )
        strokes_out.append(
            {
                "mat_idx": int(getattr(st, "material_index", 0)),
                "cyclic": bool(getattr(st, "cyclic", False)),
                "points": pts,
            }
        )
    return {"strokes": strokes_out}


def _apply_drawing(drawing: Any, d_data: Dict[str, Any]) -> None:
    strokes_spec = d_data.get("strokes", [])
    if hasattr(drawing, "remove_strokes"):
        try:
            drawing.remove_strokes()
        except Exception:
            pass
    if not strokes_spec or not hasattr(drawing, "add_strokes"):
        return

    sizes = [len(s.get("points", [])) for s in strokes_spec if len(s.get("points", [])) > 0]
    if not sizes:
        return
    drawing.add_strokes(sizes)
    strokes = getattr(drawing, "strokes", None)
    if strokes is None:
        return

    valid_specs = [s for s in strokes_spec if len(s.get("points", [])) > 0]
    for st, spec in zip(strokes, valid_specs):
        if hasattr(st, "material_index"):
            try:
                st.material_index = int(spec.get("mat_idx", 0))
            except Exception:
                pass
        if hasattr(st, "cyclic"):
            try:
                st.cyclic = bool(spec.get("cyclic", False))
            except Exception:
                pass
        for p, pspec in zip(st.points, spec["points"]):
            pos = pspec["p"]
            p.position = (float(pos[0]), float(pos[1]), float(pos[2]))
            if hasattr(p, "radius"):
                p.radius = float(pspec.get("r", 0.01))
            if hasattr(p, "opacity"):
                p.opacity = float(pspec.get("o", 1.0))


class GreasePencilHandler(BaseSyncHandler):
    entity_type = "grease_pencil"
    pref_flag = "sync_grease_pencil"

    def iter_local(self, ctx: SyncContext) -> Iterable[Any]:
        col = _gp_collection()
        return list(col) if col is not None else []

    def find_by_uid(self, uid: str) -> Optional[Any]:
        col = _gp_collection()
        return find_datablock_by_uid(col, uid) if col is not None else None

    def serialize(self, item: Any, ctx: SyncContext) -> Optional[Tuple[Dict[str, Any], bytes]]:
        layers_out: List[Dict[str, Any]] = []
        for layer in getattr(item, "layers", []):
            frames_out: List[Dict[str, Any]] = []
            for frame in getattr(layer, "frames", []):
                drawing = getattr(frame, "drawing", None)
                frames_out.append(
                    {
                        "frame_number": int(frame.frame_number),
                        "drawing": _serialize_drawing(drawing) if drawing is not None else {"strokes": []},
                    }
                )
            layers_out.append(
                {
                    "name": str(layer.name),
                    "hide": bool(getattr(layer, "hide", False)),
                    "opacity": round(float(getattr(layer, "opacity", 1.0)), 4),
                    "frames": frames_out,
                }
            )
        data = {
            "name": item.name,
            "layers": layers_out,
        }
        return data, b""

    def apply(self, uid: str, data: Dict[str, Any], binary: bytes, ctx: SyncContext) -> Optional[Any]:
        col = _gp_collection()
        if col is None:
            return None
        gp = self.find_by_uid(uid)
        name = str(data.get("name", "GreasePencil"))
        if gp is None:
            gp = col.new(name)
            set_uid(gp, uid)
        elif gp.name != name:
            gp.name = name

        # Rebuild layers & frames cleanly
        while len(gp.layers) > 0:
            gp.layers.remove(gp.layers[0])

        for ld in data.get("layers", []):
            layer = gp.layers.new(str(ld.get("name", "Layer")))
            if hasattr(layer, "hide"):
                layer.hide = bool(ld.get("hide", False))
            if hasattr(layer, "opacity"):
                layer.opacity = float(ld.get("opacity", 1.0))

            for fd in ld.get("frames", []):
                fnum = int(fd.get("frame_number", 1))
                frame = layer.frames.new(fnum)
                drawing = getattr(frame, "drawing", None)
                if drawing is not None:
                    _apply_drawing(drawing, fd.get("drawing", {}))
        return gp

    def delete(self, uid: str, ctx: SyncContext) -> None:
        col = _gp_collection()
        gp = self.find_by_uid(uid)
        if col is not None and gp is not None:
            col.remove(gp, do_unlink=True)
