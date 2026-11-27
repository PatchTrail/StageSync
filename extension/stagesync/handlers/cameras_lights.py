"""Sync handlers for Blender Cameras and Lights (Blender 5.3 compatible)."""

from __future__ import annotations

from typing import Any, Dict, Iterable, Optional, Tuple

import bpy

from ..core.registry import set_uid
from .base import BaseSyncHandler, SyncContext, find_datablock_by_uid


class CameraHandler(BaseSyncHandler):
    entity_type = "camera"
    pref_flag = "sync_cameras_lights"

    def iter_local(self, ctx: SyncContext) -> Iterable[Any]:
        return list(bpy.data.cameras)

    def find_by_uid(self, uid: str) -> Optional[Any]:
        return find_datablock_by_uid(bpy.data.cameras, uid)

    def serialize(self, item: Any, ctx: SyncContext) -> Optional[Tuple[Dict[str, Any], bytes]]:
        dof = getattr(item, "dof", None)
        data = {
            "name": item.name,
            "type": str(item.type),
            "lens": round(float(item.lens), 4),
            "ortho_scale": round(float(item.ortho_scale), 4),
            "sensor_width": round(float(item.sensor_width), 4),
            "sensor_fit": str(item.sensor_fit),
            "clip_start": float(item.clip_start),
            "clip_end": float(item.clip_end),
            "shift_x": round(float(item.shift_x), 5),
            "shift_y": round(float(item.shift_y), 5),
            "use_dof": bool(dof.use_dof) if dof else False,
            "focus_distance": round(float(dof.focus_distance), 4) if dof else 10.0,
            "aperture_fstop": round(float(dof.aperture_fstop), 3) if dof else 2.8,
        }
        return data, b""

    def apply(self, uid: str, data: Dict[str, Any], binary: bytes, ctx: SyncContext) -> Optional[Any]:
        cam = self.find_by_uid(uid)
        name = str(data.get("name", "Camera"))
        if cam is None:
            cam = bpy.data.cameras.new(name)
            set_uid(cam, uid)
        elif cam.name != name:
            cam.name = name

        cam.type = str(data.get("type", "PERSP"))
        cam.lens = float(data.get("lens", 50.0))
        cam.ortho_scale = float(data.get("ortho_scale", 6.0))
        cam.sensor_width = float(data.get("sensor_width", 36.0))
        cam.sensor_fit = str(data.get("sensor_fit", "AUTO"))
        cam.clip_start = float(data.get("clip_start", 0.1))
        cam.clip_end = float(data.get("clip_end", 1000.0))
        cam.shift_x = float(data.get("shift_x", 0.0))
        cam.shift_y = float(data.get("shift_y", 0.0))
        dof = getattr(cam, "dof", None)
        if dof is not None:
            dof.use_dof = bool(data.get("use_dof", False))
            dof.focus_distance = float(data.get("focus_distance", 10.0))
            dof.aperture_fstop = float(data.get("aperture_fstop", 2.8))
        return cam

    def delete(self, uid: str, ctx: SyncContext) -> None:
        cam = self.find_by_uid(uid)
        if cam is not None:
            bpy.data.cameras.remove(cam, do_unlink=True)


class LightHandler(BaseSyncHandler):
    entity_type = "light"
    pref_flag = "sync_cameras_lights"

    def iter_local(self, ctx: SyncContext) -> Iterable[Any]:
        return list(bpy.data.lights)

    def find_by_uid(self, uid: str) -> Optional[Any]:
        return find_datablock_by_uid(bpy.data.lights, uid)

    def serialize(self, item: Any, ctx: SyncContext) -> Optional[Tuple[Dict[str, Any], bytes]]:
        ltype = str(item.type)
        data: Dict[str, Any] = {
            "name": item.name,
            "type": ltype,
            "color": [round(float(c), 5) for c in item.color],
            "energy": round(float(item.energy), 4),
            "use_shadow": bool(getattr(item, "use_shadow", True)),
        }
        if ltype in ("POINT", "SPOT"):
            data["shadow_soft_size"] = round(float(getattr(item, "shadow_soft_size", 0.1)), 4)
        if ltype == "SPOT":
            data["spot_size"] = round(float(getattr(item, "spot_size", 0.7854)), 5)
            data["spot_blend"] = round(float(getattr(item, "spot_blend", 0.15)), 5)
        elif ltype == "SUN":
            data["angle"] = round(float(getattr(item, "angle", 0.00918)), 6)
        elif ltype == "AREA":
            data["shape"] = str(getattr(item, "shape", "SQUARE"))
            data["size"] = round(float(getattr(item, "size", 1.0)), 4)
            data["size_y"] = round(float(getattr(item, "size_y", 1.0)), 4)
        return data, b""

    def apply(self, uid: str, data: Dict[str, Any], binary: bytes, ctx: SyncContext) -> Optional[Any]:
        ltype = str(data.get("type", "POINT"))
        name = str(data.get("name", "Light"))
        light = self.find_by_uid(uid)
        if light is None:
            light = bpy.data.lights.new(name=name, type=ltype)
            set_uid(light, uid)
        else:
            if light.name != name:
                light.name = name
            if light.type != ltype:
                light.type = ltype

        col = data.get("color")
        if isinstance(col, list) and len(col) >= 3:
            light.color = (float(col[0]), float(col[1]), float(col[2]))
        light.energy = float(data.get("energy", 10.0))
        if hasattr(light, "use_shadow"):
            light.use_shadow = bool(data.get("use_shadow", True))

        if ltype in ("POINT", "SPOT") and "shadow_soft_size" in data:
            light.shadow_soft_size = float(data["shadow_soft_size"])
        if ltype == "SPOT":
            if "spot_size" in data:
                light.spot_size = float(data["spot_size"])
            if "spot_blend" in data:
                light.spot_blend = float(data["spot_blend"])
        elif ltype == "SUN" and "angle" in data:
            light.angle = float(data["angle"])
        elif ltype == "AREA":
            if "shape" in data:
                light.shape = str(data["shape"])
            if "size" in data:
                light.size = float(data["size"])
            if "size_y" in data and getattr(light, "shape", "SQUARE") in ("RECTANGLE", "ELLIPSE"):
                light.size_y = float(data["size_y"])
        return light

    def delete(self, uid: str, ctx: SyncContext) -> None:
        light = self.find_by_uid(uid)
        if light is not None:
            bpy.data.lights.remove(light, do_unlink=True)
