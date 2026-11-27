"""
Sync handler for Blender 5.x Slotted Actions (Layers -> Strips -> ChannelBags -> F-Curves).
"""

from __future__ import annotations

from typing import Any, Dict, Iterable, List, Optional, Tuple

import bpy

from ..core.registry import set_uid
from .base import BaseSyncHandler, SyncContext, find_datablock_by_uid


def _serialize_fcurves(fcurves: Iterable[Any]) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for fc in fcurves:
        pts = []
        for kp in fc.keyframe_points:
            pts.append(
                {
                    "co": [round(float(kp.co.x), 5), round(float(kp.co.y), 5)],
                    "interp": str(kp.interpolation),
                    "hl": [round(float(kp.handle_left.x), 5), round(float(kp.handle_left.y), 5)],
                    "hr": [round(float(kp.handle_right.x), 5), round(float(kp.handle_right.y), 5)],
                    "hlt": str(kp.handle_left_type),
                    "hrt": str(kp.handle_right_type),
                }
            )
        out.append(
            {
                "data_path": str(fc.data_path),
                "array_index": int(fc.array_index),
                "points": pts,
            }
        )
    return out


def _apply_fcurves(fcurves_collection: Any, serialized: List[Dict[str, Any]]) -> None:
    for fc_data in serialized:
        fc = fcurves_collection.new(
            data_path=str(fc_data["data_path"]),
            index=int(fc_data.get("array_index", 0)),
        )
        pts = fc_data.get("points", [])
        if pts:
            fc.keyframe_points.add(len(pts))
            for kp, pd in zip(fc.keyframe_points, pts):
                co = pd["co"]
                kp.co = (float(co[0]), float(co[1]))
                try:
                    kp.interpolation = str(pd.get("interp", "BEZIER"))
                except Exception:
                    pass
                hl = pd.get("hl")
                hr = pd.get("hr")
                if hl:
                    kp.handle_left = (float(hl[0]), float(hl[1]))
                if hr:
                    kp.handle_right = (float(hr[0]), float(hr[1]))
                try:
                    kp.handle_left_type = str(pd.get("hlt", "AUTO_CLAMPED"))
                    kp.handle_right_type = str(pd.get("hrt", "AUTO_CLAMPED"))
                except Exception:
                    pass
        fc.update()


class ActionHandler(BaseSyncHandler):
    entity_type = "action"
    pref_flag = "sync_actions"

    def iter_local(self, ctx: SyncContext) -> Iterable[Any]:
        return list(bpy.data.actions)

    def find_by_uid(self, uid: str) -> Optional[Any]:
        return find_datablock_by_uid(bpy.data.actions, uid)

    def serialize(self, item: Any, ctx: SyncContext) -> Optional[Tuple[Dict[str, Any], bytes]]:
        slots_data: List[Dict[str, Any]] = []
        bags_data: List[Dict[str, Any]] = []

        if hasattr(item, "slots") and hasattr(item, "layers"):
            for slot in item.slots:
                slots_data.append(
                    {
                        "identifier": str(slot.identifier),
                        "name_display": str(getattr(slot, "name_display", slot.identifier)),
                        "target_id_type": str(getattr(slot, "target_id_type", "OBJECT")),
                    }
                )
            for layer in item.layers:
                for strip in layer.strips:
                    channelbags = getattr(strip, "channelbags", None)
                    if channelbags is None:
                        continue
                    for bag in channelbags:
                        slot_ident = str(bag.slot.identifier) if getattr(bag, "slot", None) else ""
                        bags_data.append(
                            {
                                "layer": str(layer.name),
                                "slot_identifier": slot_ident,
                                "fcurves": _serialize_fcurves(bag.fcurves),
                            }
                        )
        elif hasattr(item, "fcurves"):
            bags_data.append(
                {
                    "layer": "Layer",
                    "slot_identifier": "",
                    "fcurves": _serialize_fcurves(item.fcurves),
                }
            )

        data = {
            "name": item.name,
            "slots": slots_data,
            "channelbags": bags_data,
        }
        return data, b""

    def apply(self, uid: str, data: Dict[str, Any], binary: bytes, ctx: SyncContext) -> Optional[Any]:
        action = self.find_by_uid(uid)
        name = str(data.get("name", "Action"))
        if action is None:
            action = bpy.data.actions.new(name=name)
            set_uid(action, uid)
        elif action.name != name:
            action.name = name

        # Blender 5.x Slotted Actions / ChannelBags path
        if hasattr(action, "slots") and hasattr(action, "layers"):
            # Clear existing layers & slots cleanly before rebuilding
            while len(action.layers) > 0:
                action.layers.remove(action.layers[0])
            while len(action.slots) > 0:
                action.slots.remove(action.slots[0])

            slot_map: Dict[str, Any] = {}
            for sd in data.get("slots", []):
                id_type = str(sd.get("target_id_type", "OBJECT"))
                if id_type == "UNSPECIFIED":
                    id_type = "OBJECT"
                disp = str(sd.get("name_display", "Slot"))
                try:
                    slot = action.slots.new(id_type=id_type, name=disp)
                except TypeError:
                    slot = action.slots.new(id_type, disp)
                slot_map[str(sd.get("identifier", slot.identifier))] = slot

            layer_cache: Dict[str, Tuple[Any, Any]] = {}
            for bd in data.get("channelbags", []):
                lname = str(bd.get("layer", "Layer"))
                if lname not in layer_cache:
                    layer = action.layers.new(name=lname)
                    strip = layer.strips.new(type="KEYFRAME")
                    layer_cache[lname] = (layer, strip)
                else:
                    layer, strip = layer_cache[lname]

                slot_ident = str(bd.get("slot_identifier", ""))
                slot = slot_map.get(slot_ident)
                if slot is None:
                    slot = action.slots.new(id_type="OBJECT", name="Slot")
                    slot_map[slot_ident] = slot

                if hasattr(strip, "channelbag"):
                    bag = strip.channelbag(slot, ensure=True)
                else:
                    bag = strip.channelbags.new(slot)
                _apply_fcurves(bag.fcurves, bd.get("fcurves", []))

        elif hasattr(action, "fcurves"):
            while len(action.fcurves) > 0:
                action.fcurves.remove(action.fcurves[0])
            for bd in data.get("channelbags", []):
                _apply_fcurves(action.fcurves, bd.get("fcurves", []))

        return action

    def delete(self, uid: str, ctx: SyncContext) -> None:
        action = self.find_by_uid(uid)
        if action is not None:
            bpy.data.actions.remove(action, do_unlink=True)
