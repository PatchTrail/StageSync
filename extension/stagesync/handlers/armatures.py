"""Sync handler for Blender Armatures (rest-pose bone hierarchy)."""

from __future__ import annotations

from typing import Any, Dict, Iterable, List, Optional, Tuple

import bpy

from ..core.registry import set_uid
from .base import BaseSyncHandler, SyncContext, find_datablock_by_uid


def _bone_list_from_armature(arm: Any) -> List[Dict[str, Any]]:
    bones = []
    for b in arm.bones:
        bones.append(
            {
                "name": b.name,
                "parent": b.parent.name if b.parent else None,
                "head": [round(float(v), 5) for v in b.head_local],
                "tail": [round(float(v), 5) for v in b.tail_local],
                "use_connect": bool(b.use_connect),
                "use_deform": bool(b.use_deform),
            }
        )
    return bones


class ArmatureHandler(BaseSyncHandler):
    entity_type = "armature"
    pref_flag = "sync_armatures"

    def iter_local(self, ctx: SyncContext) -> Iterable[Any]:
        return list(bpy.data.armatures)

    def find_by_uid(self, uid: str) -> Optional[Any]:
        return find_datablock_by_uid(bpy.data.armatures, uid)

    def serialize(self, item: Any, ctx: SyncContext) -> Optional[Tuple[Dict[str, Any], bytes]]:
        if getattr(item, "is_editmode", False):
            return None
        data = {
            "name": item.name,
            "display_type": str(getattr(item, "display_type", "OCTAHEDRAL")),
            "bones": _bone_list_from_armature(item),
        }
        return data, b""

    def apply(self, uid: str, data: Dict[str, Any], binary: bytes, ctx: SyncContext) -> Optional[Any]:
        arm = self.find_by_uid(uid)
        name = str(data.get("name", "Armature"))
        if arm is None:
            arm = bpy.data.armatures.new(name)
            set_uid(arm, uid)
        elif arm.name != name:
            arm.name = name

        if getattr(arm, "is_editmode", False):
            return arm

        disp = str(data.get("display_type", "OCTAHEDRAL"))
        try:
            arm.display_type = disp
        except Exception:
            pass

        target_bones = data.get("bones", [])
        if _bone_list_from_armature(arm) == target_bones:
            return arm

        # Temporarily bind a helper object to edit EditBones safely
        view_layer = bpy.context.view_layer
        prev_active = view_layer.objects.active
        prev_mode = prev_active.mode if prev_active else "OBJECT"
        if prev_active and prev_mode != "OBJECT":
            try:
                bpy.ops.object.mode_set(mode="OBJECT")
            except Exception:
                return arm

        temp_obj = bpy.data.objects.new("_stagesync_arm_tmp", arm)
        ctx.scene.collection.objects.link(temp_obj)
        try:
            view_layer.objects.active = temp_obj
            bpy.ops.object.mode_set(mode="EDIT")
            ebones = arm.edit_bones
            for b in list(ebones):
                ebones.remove(b)

            created: Dict[str, Any] = {}
            for bd in target_bones:
                eb = ebones.new(str(bd["name"]))
                head = bd["head"]
                tail = bd["tail"]
                eb.head = (float(head[0]), float(head[1]), float(head[2]))
                eb.tail = (float(tail[0]), float(tail[1]), float(tail[2]))
                eb.use_deform = bool(bd.get("use_deform", True))
                created[eb.name] = eb

            for bd in target_bones:
                pname = bd.get("parent")
                if pname and pname in created and bd["name"] in created:
                    eb = created[bd["name"]]
                    eb.parent = created[pname]
                    eb.use_connect = bool(bd.get("use_connect", False))

            bpy.ops.object.mode_set(mode="OBJECT")
        finally:
            try:
                ctx.scene.collection.objects.unlink(temp_obj)
                bpy.data.objects.remove(temp_obj, do_unlink=True)
            except Exception:
                pass
            if prev_active and prev_active.name in bpy.data.objects:
                view_layer.objects.active = prev_active
                if prev_mode != "OBJECT":
                    try:
                        bpy.ops.object.mode_set(mode=prev_mode)
                    except Exception:
                        pass
        return arm

    def delete(self, uid: str, ctx: SyncContext) -> None:
        arm = self.find_by_uid(uid)
        if arm is not None:
            bpy.data.armatures.remove(arm, do_unlink=True)
