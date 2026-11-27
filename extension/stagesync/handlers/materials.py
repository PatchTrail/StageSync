"""Sync handler for Materials & Shader Node Trees (Blender 5.3 compatible)."""

from __future__ import annotations

from typing import Any, Dict, Iterable, List, Optional, Tuple

import bpy

from ..core.registry import ensure_uid, set_uid
from .base import BaseSyncHandler, SyncContext, find_datablock_by_uid


def _serialize_socket_default(sock: Any) -> Any:
    if not hasattr(sock, "default_value"):
        return None
    val = sock.default_value
    if isinstance(val, (bool, int, float, str)):
        return val
    try:
        return [float(x) for x in val]
    except Exception:
        return None


def _apply_socket_default(sock: Any, value: Any) -> None:
    if value is None or not hasattr(sock, "default_value"):
        return
    try:
        cur = sock.default_value
        if isinstance(cur, (bool, int, float, str)):
            sock.default_value = type(cur)(value)
        elif isinstance(value, list):
            for idx in range(min(len(cur), len(value))):
                cur[idx] = float(value[idx])
    except Exception:
        pass


class MaterialHandler(BaseSyncHandler):
    entity_type = "material"
    pref_flag = "sync_materials"

    def iter_local(self, ctx: SyncContext) -> Iterable[Any]:
        return [m for m in bpy.data.materials if not m.is_grease_pencil]

    def find_by_uid(self, uid: str) -> Optional[Any]:
        return find_datablock_by_uid(bpy.data.materials, uid)

    def serialize(self, item: Any, ctx: SyncContext) -> Optional[Tuple[Dict[str, Any], bytes]]:
        nodes_data: List[Dict[str, Any]] = []
        links_data: List[Dict[str, Any]] = []

        use_nodes = bool(getattr(item, "use_nodes", True))
        nt = getattr(item, "node_tree", None)
        if use_nodes and nt is not None:
            for node in nt.nodes:
                inputs = []
                for idx, sock in enumerate(node.inputs):
                    if not sock.is_linked:
                        dv = _serialize_socket_default(sock)
                        if dv is not None:
                            inputs.append({"idx": idx, "name": sock.name, "value": dv})

                extra: Dict[str, Any] = {}
                if node.bl_idname == "ShaderNodeTexImage" and getattr(node, "image", None) is not None:
                    extra["image_uid"] = ensure_uid(node.image)
                    extra["interpolation"] = str(getattr(node, "interpolation", "Linear"))
                    extra["extension"] = str(getattr(node, "extension", "REPEAT"))
                for prop_name in ("operation", "blend_type", "distribution", "subsurface_method", "data_type"):
                    if hasattr(node, prop_name):
                        try:
                            val = getattr(node, prop_name)
                            if isinstance(val, (str, int, float, bool)):
                                extra[prop_name] = val
                        except Exception:
                            pass

                nodes_data.append(
                    {
                        "name": node.name,
                        "type": node.bl_idname,
                        "label": node.label,
                        "location": [round(float(node.location.x), 2), round(float(node.location.y), 2)],
                        "inputs": inputs,
                        "extra": extra,
                    }
                )

            for link in nt.links:
                if not link.is_valid:
                    continue
                from_idx = list(link.from_node.outputs).index(link.from_socket)
                to_idx = list(link.to_node.inputs).index(link.to_socket)
                links_data.append(
                    {
                        "from_node": link.from_node.name,
                        "from_idx": from_idx,
                        "to_node": link.to_node.name,
                        "to_idx": to_idx,
                    }
                )

        data = {
            "name": item.name,
            "use_nodes": use_nodes,
            "diffuse_color": [round(float(c), 5) for c in item.diffuse_color],
            "metallic": round(float(item.metallic), 5),
            "roughness": round(float(item.roughness), 5),
            "nodes": nodes_data,
            "links": links_data,
        }
        return data, b""

    def apply(self, uid: str, data: Dict[str, Any], binary: bytes, ctx: SyncContext) -> Optional[Any]:
        mat = self.find_by_uid(uid)
        name = str(data.get("name", "Material"))
        if mat is None:
            mat = bpy.data.materials.new(name=name)
            set_uid(mat, uid)
        elif mat.name != name:
            mat.name = name

        diff = data.get("diffuse_color")
        if isinstance(diff, list) and len(diff) >= 3:
            for i in range(min(len(mat.diffuse_color), len(diff))):
                mat.diffuse_color[i] = float(diff[i])
        mat.metallic = float(data.get("metallic", mat.metallic))
        mat.roughness = float(data.get("roughness", mat.roughness))

        use_nodes = bool(data.get("use_nodes", True))
        if hasattr(mat, "use_nodes"):
            try:
                mat.use_nodes = use_nodes
            except Exception:
                pass

        nt = getattr(mat, "node_tree", None)
        if use_nodes and nt is not None:
            nt.nodes.clear()
            created: Dict[str, Any] = {}
            for nd in data.get("nodes", []):
                try:
                    node = nt.nodes.new(type=str(nd["type"]))
                except Exception:
                    continue
                node.name = str(nd["name"])
                node.label = str(nd.get("label", ""))
                loc = nd.get("location", [0.0, 0.0])
                node.location = (float(loc[0]), float(loc[1]))

                extra = nd.get("extra", {})
                for k, v in extra.items():
                    if k == "image_uid":
                        img = find_datablock_by_uid(bpy.data.images, str(v))
                        if img is not None:
                            node.image = img
                    elif hasattr(node, k):
                        try:
                            setattr(node, k, v)
                        except Exception:
                            pass

                for inp in nd.get("inputs", []):
                    idx = int(inp.get("idx", -1))
                    if 0 <= idx < len(node.inputs):
                        _apply_socket_default(node.inputs[idx], inp.get("value"))
                created[node.name] = node

            for lk in data.get("links", []):
                fn = created.get(str(lk["from_node"]))
                tn = created.get(str(lk["to_node"]))
                fi = int(lk["from_idx"])
                ti = int(lk["to_idx"])
                if fn is not None and tn is not None and fi < len(fn.outputs) and ti < len(tn.inputs):
                    try:
                        nt.links.new(fn.outputs[fi], tn.inputs[ti])
                    except Exception:
                        pass

        return mat

    def delete(self, uid: str, ctx: SyncContext) -> None:
        mat = self.find_by_uid(uid)
        if mat is not None:
            bpy.data.materials.remove(mat, do_unlink=True)
