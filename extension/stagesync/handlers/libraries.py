r"""
Sync handler for Linked External `.blend` Asset Libraries (`bpy.data.libraries`).

Supports two cross-OS modes configurable in the StageSync panel:
  1. `AUTO_SYNC` (Default):
       Streams linked `.blend` library files via StageSync's 1 MB chunked blob
       store into each teammate's local per-room cache (respecting the
       `auto_download_mb` threshold), remaps `lib.filepath` cleanly for Windows,
       macOS, or Linux, and calls `lib.reload()` so linked assets resolve automatically.
  2. `SHARED_FOLDER`:
       For multi-GB studio asset packs already synced via Google Drive, Dropbox,
       or Syncthing. Normalizes `\` -> `/` relative paths (`//assets/prop.blend`)
       without uploading large library files over the room connection.
"""

from __future__ import annotations

import os
from typing import Any, Dict, Iterable, Optional, Tuple

import bpy

from ..core.registry import set_uid
from .base import BaseSyncHandler, SyncContext, find_datablock_by_uid


def _normalize_blend_relpath(raw_path: str) -> str:
    """Convert Windows backslashes to forward slashes so relative `//...` paths work on all OSes."""
    return raw_path.replace("\\", "/")


class LibraryHandler(BaseSyncHandler):
    """Syncs external linked `.blend` libraries across Windows, macOS, and Linux."""

    entity_type = "library"
    pref_flag = "sync_libraries"

    def iter_local(self, ctx: SyncContext) -> Iterable[Any]:
        return list(bpy.data.libraries)

    def find_by_uid(self, uid: str) -> Optional[Any]:
        return find_datablock_by_uid(bpy.data.libraries, uid)

    def serialize(self, item: Any, ctx: SyncContext) -> Optional[Tuple[Dict[str, Any], bytes]]:
        mode = str(getattr(ctx.settings, "library_sync_mode", "AUTO_SYNC")) if ctx.settings else "AUTO_SYNC"
        norm_rel = _normalize_blend_relpath(str(item.filepath or ""))
        blob_hash = ""

        if mode == "AUTO_SYNC":
            abs_path = bpy.path.abspath(item.filepath)
            if os.path.isfile(abs_path):
                with open(abs_path, "rb") as f:
                    raw = f.read()
                blob_hash = ctx.publish_blob(
                    raw,
                    {
                        "name": os.path.basename(abs_path) or item.name,
                        "ext": ".blend",
                        "kind": "library",
                    },
                )

        data = {
            "name": item.name,
            "mode": mode,
            "rel_path": norm_rel,
            "blob_hash": blob_hash,
        }
        return data, b""

    def apply(self, uid: str, data: Dict[str, Any], binary: bytes, ctx: SyncContext) -> Optional[Any]:
        mode = str(data.get("mode", "AUTO_SYNC"))
        rel_path = _normalize_blend_relpath(str(data.get("rel_path", "")))
        blob_hash = str(data.get("blob_hash", ""))
        name = str(data.get("name", "Library.blend"))

        target_path: Optional[str] = None
        if mode == "AUTO_SYNC" and blob_hash:
            target_path = ctx.resolve_blob_path(blob_hash, ".blend")
            if not target_path:
                # Deferred or still downloading; will re-apply automatically once chunks complete.
                return None
        elif rel_path:
            # Shared-folder mode: resolve OS-normalized relative path if present locally
            candidate = bpy.path.abspath(rel_path)
            if os.path.isfile(candidate):
                target_path = rel_path

        if not target_path:
            return None

        lib = self.find_by_uid(uid)
        if lib is None:
            # Match by basename if the teammate already opened the same starting `.blend`
            base = os.path.basename(rel_path or name)
            for existing in bpy.data.libraries:
                if os.path.basename(existing.filepath.replace("\\", "/")) == base or existing.name == name:
                    lib = existing
                    set_uid(lib, uid)
                    break

        if lib is not None:
            if lib.filepath != target_path:
                lib.filepath = target_path
                try:
                    lib.reload()
                except Exception:
                    pass
            return lib

        # Late joiner starting from an empty scene: link objects/collections from the cached library
        abs_target = bpy.path.abspath(target_path)
        if not os.path.isfile(abs_target):
            return None

        before_ptrs = {existing.as_pointer() for existing in bpy.data.libraries}
        try:
            with bpy.data.libraries.load(abs_target, link=True) as (data_from, data_to):
                if data_from.collections:
                    data_to.collections = list(data_from.collections)
                elif data_from.objects:
                    data_to.objects = list(data_from.objects)
        except Exception:
            return None

        for created in bpy.data.libraries:
            if created.as_pointer() not in before_ptrs:
                set_uid(created, uid)
                return created
        return None

    def delete(self, uid: str, ctx: SyncContext) -> None:
        lib = self.find_by_uid(uid)
        if lib is not None:
            try:
                bpy.data.libraries.remove(lib, do_unlink=True)
            except Exception:
                pass
