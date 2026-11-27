"""
Sync handler for Blender Objects (transforms, parenting, collections, pose bones, action slots).
"""

from __future__ import annotations

from typing import Any, Dict, Iterable, List, Optional, Tuple

import bpy

from ..core.registry import ensure_uid, set_uid
from .base import BaseSyncHandler, SyncContext, find_datablock_by_uid


def _gp_data_collection() -> Any:
    col = getattr(bpy.data, "grease_pencils", None)
    return col if col is not None else getattr(bpy.data, "grease_pencils_v3", None)


DATA_COLLECTIONS = {
    "MESH": lambda: bpy.data.meshes,
    "FONT": lambda: bpy.data.curves,
    "CAMERA": lambda: bpy.data.cameras,
    "LIGHT": lambda: bpy.data.lights,
    "ARMATURE": lambda: bpy.data.armatures,
    "GREASEPENCIL": _gp_data_collection,
}

SUPPORTED_OBJECT_TYPES = {"MESH", "FONT", "EMPTY", "CAMERA", "LIGHT", "ARMATURE", "GREASEPENCIL"}


class ObjectHandler(BaseSyncHandler):
    entity_type = "object"
    pref_flag = "sync_objects"

    def iter_local(self, ctx: SyncContext) -> Iterable[Any]:
        return [o for o in ctx.scene.objects if o.type in SUPPORTED_OBJECT_TYPES]

    def find_by_uid(self, uid: str) -> Optional[Any]:
        return find_datablock_by_uid(bpy.data.objects, uid)

    def _object_collections(self, obj: Any, scene: Any) -> Tuple[bool, List[str]]:
        in_master = obj.name in scene.collection.objects
        col_uids: List[str] = []
        for col in obj.users_collection:
            if col != scene.collection:
                col_uids.append(ensure_uid(col))
        return in_master, col_uids

    def serialize(self, item: Any, ctx: SyncContext) -> Optional[Tuple[Dict[str, Any], bytes]]:
        in_master, col_uids = self._object_collections(item, ctx.scene)
        data_uid = ensure_uid(item.data) if item.data is not None else None
        parent_uid = ensure_uid(item.parent) if item.parent is not None else None

        # Action & Blender 5.x Action Slot assignment
        action_uid: Optional[str] = None
        action_slot_ident: Optional[str] = None
        anim = getattr(item, "animation_data", None)
        if anim is not None and anim.action is not None:
            action_uid = ensure_uid(anim.action)
            slot = getattr(anim, "action_slot", None)
            if slot is not None:
                action_slot_ident = str(slot.identifier)

        # Pose bone transforms (when object is an Armature)
        pose_bones: List[Dict[str, Any]] = []
        if item.type == "ARMATURE" and item.pose is not None and getattr(ctx.settings, "sync_armatures", True):
            for pb in item.pose.bones:
                pose_bones.append(
                    {
                        "name": pb.name,
                        "rot_mode": str(pb.rotation_mode),
                        "loc": [round(float(v), 5) for v in pb.location],
                        "rot_euler": [round(float(v), 5) for v in pb.rotation_euler],
                        "rot_quat": [round(float(v), 5) for v in pb.rotation_quaternion],
                        "scale": [round(float(v), 5) for v in pb.scale],
                    }
                )

        data = {
            "name": item.name,
            "obj_type": str(item.type),
            "data_uid": data_uid,
            "parent_uid": parent_uid,
            "parent_type": str(item.parent_type),
            "parent_bone": str(item.parent_bone or ""),
            "in_master": in_master,
            "collections": col_uids,
            "location": [round(float(v), 5) for v in item.location],
            "rotation_mode": str(item.rotation_mode),
            "rotation_euler": [round(float(v), 5) for v in item.rotation_euler],
            "rotation_quaternion": [round(float(v), 5) for v in item.rotation_quaternion],
            "rotation_axis_angle": [round(float(v), 5) for v in item.rotation_axis_angle],
            "scale": [round(float(v), 5) for v in item.scale],
            "hide_viewport": bool(item.hide_viewport),
            "hide_render": bool(item.hide_render),
            "is_active_camera": bool(ctx.scene.camera == item),
            "action_uid": action_uid,
            "action_slot_ident": action_slot_ident,
            "pose_bones": pose_bones,
        }
        return data, b""

    def apply(self, uid: str, data: Dict[str, Any], binary: bytes, ctx: SyncContext) -> Optional[Any]:
        obj_type = str(data.get("obj_type", "EMPTY"))
        name = str(data.get("name", "Object"))
        data_uid = data.get("data_uid")

        datablock = None
        if data_uid and obj_type in DATA_COLLECTIONS:
            col_getter = DATA_COLLECTIONS[obj_type]
            col = col_getter()
            if col is not None:
                datablock = find_datablock_by_uid(col, str(data_uid))

        obj = self.find_by_uid(uid)
        if obj is None:
            if obj_type != "EMPTY" and datablock is None:
                # Data-block hasn't arrived yet; skip until its upsert arrives
                return None
            obj = bpy.data.objects.new(name=name, object_data=datablock)
            set_uid(obj, uid)
        else:
            if obj.name != name:
                obj.name = name
            if datablock is not None and obj.data != datablock and obj.type == obj_type:
                try:
                    obj.data = datablock
                except Exception:
                    pass

        # Link to requested collections
        target_cols = []
        if bool(data.get("in_master", False)):
            target_cols.append(ctx.scene.collection)
        for cuid in data.get("collections", []):
            c = find_datablock_by_uid(bpy.data.collections, str(cuid))
            if c is not None:
                target_cols.append(c)
        if not target_cols:
            target_cols.append(ctx.scene.collection)

        for col in target_cols:
            if obj.name not in col.objects:
                try:
                    col.objects.link(obj)
                except RuntimeError:
                    pass
        for col in list(obj.users_collection):
            if col not in target_cols:
                try:
                    col.objects.unlink(obj)
                except RuntimeError:
                    pass

        # Transforms
        obj.rotation_mode = str(data.get("rotation_mode", "XYZ"))
        loc = data.get("location")
        if loc:
            obj.location = (float(loc[0]), float(loc[1]), float(loc[2]))
        re = data.get("rotation_euler")
        if re:
            obj.rotation_euler = (float(re[0]), float(re[1]), float(re[2]))
        rq = data.get("rotation_quaternion")
        if rq:
            obj.rotation_quaternion = (float(rq[0]), float(rq[1]), float(rq[2]), float(rq[3]))
        ra = data.get("rotation_axis_angle")
        if ra:
            obj.rotation_axis_angle = (float(ra[0]), float(ra[1]), float(ra[2]), float(ra[3]))
        sc = data.get("scale")
        if sc:
            obj.scale = (float(sc[0]), float(sc[1]), float(sc[2]))

        obj.hide_viewport = bool(data.get("hide_viewport", False))
        obj.hide_render = bool(data.get("hide_render", False))

        # Parenting
        puid = data.get("parent_uid")
        if puid:
            parent_obj = self.find_by_uid(str(puid))
            if parent_obj is not None and parent_obj != obj:
                obj.parent = parent_obj
                obj.parent_type = str(data.get("parent_type", "OBJECT"))
                pbone = str(data.get("parent_bone", ""))
                if pbone:
                    obj.parent_bone = pbone
        else:
            obj.parent = None

        if bool(data.get("is_active_camera", False)) and obj.type == "CAMERA":
            ctx.scene.camera = obj

        # Slotted Action assignment
        action_uid = data.get("action_uid")
        if action_uid and getattr(ctx.settings, "sync_actions", True):
            act = find_datablock_by_uid(bpy.data.actions, str(action_uid))
            if act is not None:
                if obj.animation_data is None:
                    obj.animation_data_create()
                obj.animation_data.action = act
                slot_ident = data.get("action_slot_ident")
                if hasattr(obj.animation_data, "action_slot") and hasattr(act, "slots"):
                    matched = next((s for s in act.slots if str(s.identifier) == str(slot_ident)), None)
                    if matched is not None:
                        obj.animation_data.action_slot = matched
                    elif len(act.slots) > 0:
                        obj.animation_data.action_slot = act.slots[0]
        elif action_uid is None and obj.animation_data is not None and getattr(ctx.settings, "sync_actions", True):
            obj.animation_data.action = None

        # Pose bones (for Armature objects)
        pose_spec = data.get("pose_bones", [])
        if obj.type == "ARMATURE" and pose_spec and getattr(ctx.settings, "sync_armatures", True):
            if obj.pose is None:
                bpy.context.view_layer.update()
            if obj.pose is not None:
                for pbd in pose_spec:
                    pb = obj.pose.bones.get(str(pbd["name"]))
                    if pb is None:
                        continue
                    pb.rotation_mode = str(pbd.get("rot_mode", "QUATERNION"))
                    pb.location = tuple(float(v) for v in pbd["loc"])
                    pb.rotation_euler = tuple(float(v) for v in pbd["rot_euler"])
                    pb.rotation_quaternion = tuple(float(v) for v in pbd["rot_quat"])
                    pb.scale = tuple(float(v) for v in pbd["scale"])

        return obj

    def delete(self, uid: str, ctx: SyncContext) -> None:
        obj = self.find_by_uid(uid)
        if obj is not None:
            bpy.data.objects.remove(obj, do_unlink=True)
