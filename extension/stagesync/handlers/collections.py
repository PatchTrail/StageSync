"""Sync handler for Blender Collections and nested collection hierarchy."""

from __future__ import annotations

from typing import Any, Dict, Iterable, List, Optional, Tuple

import bpy

from ..core.registry import ensure_uid, set_uid
from .base import BaseSyncHandler, SyncContext, find_datablock_by_uid


def _walk_collections(root_col: Any) -> List[Any]:
    out: List[Any] = []
    seen: set[int] = set()

    def _visit(col: Any) -> None:
        for child in col.children:
            ptr = child.as_pointer()
            if ptr not in seen:
                seen.add(ptr)
                out.append(child)
                _visit(child)

    _visit(root_col)
    return out


class CollectionHandler(BaseSyncHandler):
    entity_type = "collection"
    pref_flag = "sync_collections"

    def iter_local(self, ctx: SyncContext) -> Iterable[Any]:
        return _walk_collections(ctx.scene.collection)

    def find_by_uid(self, uid: str) -> Optional[Any]:
        return find_datablock_by_uid(bpy.data.collections, uid)

    def _find_parent_uid(self, col: Any, root_col: Any) -> Optional[str]:
        if col.name in root_col.children:
            return None  # Direct child of scene master collection
        for candidate in bpy.data.collections:
            if col.name in candidate.children:
                return ensure_uid(candidate)
        return None

    def serialize(self, item: Any, ctx: SyncContext) -> Optional[Tuple[Dict[str, Any], bytes]]:
        data = {
            "name": item.name,
            "parent_uid": self._find_parent_uid(item, ctx.scene.collection),
            "hide_viewport": bool(item.hide_viewport),
            "hide_render": bool(item.hide_render),
            "hide_select": bool(item.hide_select),
            "color_tag": str(getattr(item, "color_tag", "NONE")),
        }
        return data, b""

    def apply(self, uid: str, data: Dict[str, Any], binary: bytes, ctx: SyncContext) -> Optional[Any]:
        col = self.find_by_uid(uid)
        name = str(data.get("name", "Collection"))
        if col is None:
            col = bpy.data.collections.new(name)
            set_uid(col, uid)
        elif col.name != name:
            col.name = name

        col.hide_viewport = bool(data.get("hide_viewport", False))
        col.hide_render = bool(data.get("hide_render", False))
        col.hide_select = bool(data.get("hide_select", False))
        color_tag = str(data.get("color_tag", "NONE"))
        if hasattr(col, "color_tag"):
            try:
                col.color_tag = color_tag
            except Exception:
                pass

        # Ensure linked under the requested parent (or scene master collection)
        parent_uid = data.get("parent_uid")
        target_parent = self.find_by_uid(parent_uid) if parent_uid else ctx.scene.collection
        if target_parent is None:
            target_parent = ctx.scene.collection

        if col.name not in target_parent.children:
            # Unlink from any previous parent first
            if col.name in ctx.scene.collection.children:
                ctx.scene.collection.children.unlink(col)
            for other in bpy.data.collections:
                if other != target_parent and col.name in other.children:
                    other.children.unlink(col)
            try:
                target_parent.children.link(col)
            except RuntimeError:
                pass
        return col

    def delete(self, uid: str, ctx: SyncContext) -> None:
        col = self.find_by_uid(uid)
        if col is not None:
            bpy.data.collections.remove(col, do_unlink=True)
