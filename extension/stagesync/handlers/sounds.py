"""
Sync handler for Audio / Sound Clips (`bpy.data.sounds`).

Streams packed or disk-backed `.wav`/`.mp3`/`.ogg`/`.flac` clips via StageSync's
1 MB chunked blob cache so audio stays synchronized across Windows, macOS, and Linux
without freezing live edits or bloating `.blend` memory.
"""

from __future__ import annotations

import os
from typing import Any, Dict, Iterable, Optional, Tuple

import bpy

from ..core.registry import set_uid
from .base import BaseSyncHandler, SyncContext, find_datablock_by_uid


def _extract_sound_bytes(snd: Any) -> Optional[Tuple[bytes, str]]:
    if snd.packed_file is not None and snd.packed_file.data:
        raw = bytes(snd.packed_file.data)
        ext = os.path.splitext(snd.filepath or snd.name)[1].lower() or ".wav"
        return raw, ext
    if snd.filepath:
        abs_path = bpy.path.abspath(snd.filepath)
        if os.path.isfile(abs_path):
            with open(abs_path, "rb") as f:
                raw = f.read()
            ext = os.path.splitext(abs_path)[1].lower() or ".wav"
            return raw, ext
    return None


class SoundHandler(BaseSyncHandler):
    """Syncs audio data-blocks via StageSync's chunked per-room disk cache."""

    entity_type = "sound"
    pref_flag = "sync_sounds"

    def iter_local(self, ctx: SyncContext) -> Iterable[Any]:
        return list(bpy.data.sounds)

    def find_by_uid(self, uid: str) -> Optional[Any]:
        return find_datablock_by_uid(bpy.data.sounds, uid)

    def serialize(self, item: Any, ctx: SyncContext) -> Optional[Tuple[Dict[str, Any], bytes]]:
        extracted = _extract_sound_bytes(item)
        if extracted is None:
            return None
        raw, ext = extracted
        blob_hash = ctx.publish_blob(raw, {"name": item.name, "ext": ext, "kind": "sound"})
        return {
            "name": item.name,
            "blob_hash": blob_hash,
            "ext": ext,
            "use_memory_cache": bool(getattr(item, "use_memory_cache", False)),
        }, b""

    def apply(self, uid: str, data: Dict[str, Any], binary: bytes, ctx: SyncContext) -> Optional[Any]:
        blob_hash = str(data.get("blob_hash", ""))
        ext = str(data.get("ext", ".wav"))
        local_path = ctx.resolve_blob_path(blob_hash, ext)
        if not local_path:
            # Asset is still streaming or deferred (> auto_download_mb).
            return None

        name = str(data.get("name", "SyncedSound"))
        snd = self.find_by_uid(uid)
        if snd is not None and getattr(snd, "stagesync_blob_hash", "") == blob_hash:
            if snd.name != name:
                snd.name = name
            return snd

        if snd is None:
            snd = bpy.data.sounds.load(local_path, check_existing=False)
            set_uid(snd, uid)
        else:
            snd.filepath = local_path

        snd.name = name
        if hasattr(snd, "use_memory_cache"):
            snd.use_memory_cache = bool(data.get("use_memory_cache", False))
        # Pack small clips (<= 10 MB) so saved .blend files stay self-contained;
        # keep huge audio files cleanly disk-backed in the per-room cache.
        try:
            if os.path.getsize(local_path) <= 10 * 1024 * 1024:
                snd.pack()
        except Exception:
            pass
        try:
            snd.stagesync_blob_hash = blob_hash
        except Exception:
            pass
        return snd

    def delete(self, uid: str, ctx: SyncContext) -> None:
        snd = self.find_by_uid(uid)
        if snd is not None:
            bpy.data.sounds.remove(snd, do_unlink=True)
