"""
Sync handler for Object Modifiers (common modeling modifiers & Geometry Nodes inputs).
Keyed by the owning Object's UID so modifier stacks stay cleanly ordered.
"""

from __future__ import annotations

from typing import Any, Dict, Iterable, List, Optional, Tuple

import bpy

from ..core.registry import ensure_uid
from .base import BaseSyncHandler, SyncContext, find_datablock_by_uid


MODIFIER_SCALAR_PROPS = (
    "levels",
    "render_levels",
    "thickness",
    "offset",
    "width",
    "segments",
    "count",
    "use_relative_offset",
    "use_constant_offset",
    "use_axis",
    "use_bisect_axis",
    "use_clip",
    "merge_threshold",
    "show_viewport",
    "show_render",
)


def _read_value(val: Any) -> Any:
    if isinstance(val, (bool, int, float, str)):
        return val
    try:
        return [float(x) if isinstance(x, float) else (bool(x) if isinstance(x, bool) else int(x)) for x in val]
    except Exception:
        return None


def _write_value(target: Any, attr: str, val: Any) -> None:
    if val is None or not hasattr(target, attr):
        return
    try:
        cur = getattr(target, attr)
        if isinstance(cur, (bool, int, float, str)):
            setattr(target, attr, type(cur)(val))
        elif isinstance(val, list):
            for i in range(min(len(cur), len(val))):
                cur[i] = val[i]
    except Exception:
        pass


class ModifierHandler(BaseSyncHandler):
    entity_type = "modifier"
    pref_flag = "sync_modifiers"

    def iter_local(self, ctx: SyncContext) -> Iterable[Any]:
        return [o for o in ctx.scene.objects if len(o.modifiers) > 0]

    def find_by_uid(self, uid: str) -> Optional[Any]:
        return find_datablock_by_uid(bpy.data.objects, uid)

    def get_uid(self, item: Any) -> str:
        return ensure_uid(item)

    def serialize(self, item: Any, ctx: SyncContext) -> Optional[Tuple[Dict[str, Any], bytes]]:
        mods_out: List[Dict[str, Any]] = []
        for mod in item.modifiers:
            props: Dict[str, Any] = {}
            for pname in MODIFIER_SCALAR_PROPS:
                if hasattr(mod, pname):
                    rv = _read_value(getattr(mod, pname))
                    if rv is not None:
                        props[pname] = rv
            if hasattr(mod, "object") and getattr(mod, "object", None) is not None:
                props["target_object_uid"] = ensure_uid(mod.object)
            if mod.type == "ARRAY":
                if hasattr(mod, "relative_offset_displace"):
                    props["relative_offset_displace"] = _read_value(mod.relative_offset_displace)
                if hasattr(mod, "constant_offset_displace"):
                    props["constant_offset_displace"] = _read_value(mod.constant_offset_displace)

            mods_out.append({"name": mod.name, "type": str(mod.type), "props": props})

        return {"object_uid": ensure_uid(item), "modifiers": mods_out}, b""

    def apply(self, uid: str, data: Dict[str, Any], binary: bytes, ctx: SyncContext) -> Optional[Any]:
        obj = self.find_by_uid(uid)
        if obj is None:
            return None

        target_mods = data.get("modifiers", [])
        # Rebuild modifier stack in exact order
        obj.modifiers.clear()
        for md in target_mods:
            mtype = str(md.get("type", ""))
            mname = str(md.get("name", mtype))
            try:
                mod = obj.modifiers.new(name=mname, type=mtype)
            except Exception:
                continue
            props = md.get("props", {})
            for k, v in props.items():
                if k == "target_object_uid":
                    target_obj = find_datablock_by_uid(bpy.data.objects, str(v))
                    if target_obj is not None and hasattr(mod, "object"):
                        mod.object = target_obj
                else:
                    _write_value(mod, k, v)
        return obj

    def delete(self, uid: str, ctx: SyncContext) -> None:
        obj = self.find_by_uid(uid)
        if obj is not None:
            obj.modifiers.clear()
