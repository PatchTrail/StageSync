"""
Sync handler for Image Textures, Large HDRIs (`.exr`/`.hdr`), and Movie Textures.

Uses StageSync's 1 MB chunked blob streaming + local per-room disk cache:
  - Small textures (<= 10 MB) are packed directly into Blender so saved files stay portable.
  - Large HDRIs and video textures stay disk-backed in the per-room cache so Blender RAM
    stays snappy and never hits pack limits.
  - Files exceeding `auto_download_mb` (default 25 MB) appear in the N-panel as 1-click
    downloads instead of flooding teammates on slower connections.
"""

from __future__ import annotations

import os
import tempfile
from typing import Any, Dict, Iterable, Optional, Tuple

import bpy

from ..core.registry import set_uid
from .base import BaseSyncHandler, SyncContext, find_datablock_by_uid


PACK_INLINE_MAX_BYTES = 10 * 1024 * 1024  # Pack textures <= 10 MB; keep huge HDRIs/movies cached on disk


def _extract_image_bytes(img: Any) -> Optional[Tuple[bytes, str]]:
    """Return `(raw_file_bytes, extension)` for packed, disk-backed, movie, or generated images."""
    if img.packed_file is not None and img.packed_file.data:
        raw = bytes(img.packed_file.data)
        ext = os.path.splitext(img.filepath or img.name)[1].lower() or ".png"
        return raw, ext

    if img.source in ("FILE", "MOVIE") and img.filepath:
        abs_path = bpy.path.abspath(img.filepath)
        if os.path.isfile(abs_path):
            with open(abs_path, "rb") as f:
                raw = f.read()
            ext = os.path.splitext(abs_path)[1].lower() or (".mp4" if img.source == "MOVIE" else ".png")
            return raw, ext

    # Generated/in-memory image (e.g. painted texture): encode cleanly as PNG via temp file
    if img.has_data and img.size[0] > 0 and img.size[1] > 0:
        tmp_path = None
        try:
            fd, tmp_path = tempfile.mkstemp(suffix=".png", prefix="stagesync_img_")
            os.close(fd)
            old_fp = img.filepath_raw
            old_fmt = img.file_format
            try:
                img.filepath_raw = tmp_path
                img.file_format = "PNG"
                img.save()
            finally:
                img.filepath_raw = old_fp
                img.file_format = old_fmt
            with open(tmp_path, "rb") as f:
                return f.read(), ".png"
        except Exception:
            return None
        finally:
            if tmp_path and os.path.exists(tmp_path):
                try:
                    os.remove(tmp_path)
                except OSError:
                    pass
    return None


class ImageHandler(BaseSyncHandler):
    """Syncs textures, HDRIs, and movie textures across Windows, macOS, and Linux."""

    entity_type = "image"
    pref_flag = "sync_images"

    def iter_local(self, ctx: SyncContext) -> Iterable[Any]:
        return [
            img
            for img in bpy.data.images
            if img.type not in ("RENDER_RESULT", "COMPOSITING")
            and img.source in ("FILE", "GENERATED", "MOVIE")
        ]

    def find_by_uid(self, uid: str) -> Optional[Any]:
        return find_datablock_by_uid(bpy.data.images, uid)

    def serialize(self, item: Any, ctx: SyncContext) -> Optional[Tuple[Dict[str, Any], bytes]]:
        extracted = _extract_image_bytes(item)
        if extracted is None:
            return None
        raw, ext = extracted
        if len(raw) == 0:
            return None

        kind = "movie" if item.source == "MOVIE" else "image"
        blob_hash = ctx.publish_blob(raw, {"name": item.name, "ext": ext, "kind": kind})

        colorspace = "sRGB"
        try:
            colorspace = str(item.colorspace_settings.name)
        except Exception:
            pass

        data = {
            "name": item.name,
            "source": str(item.source),
            "blob_hash": blob_hash,
            "ext": ext,
            "colorspace": colorspace,
            "alpha_mode": str(getattr(item, "alpha_mode", "STRAIGHT")),
        }
        return data, b""

    def apply(self, uid: str, data: Dict[str, Any], binary: bytes, ctx: SyncContext) -> Optional[Any]:
        blob_hash = str(data.get("blob_hash", ""))
        ext = str(data.get("ext", ".png")) or ".png"
        local_path = ctx.resolve_blob_path(blob_hash, ext)
        if not local_path:
            # Blob is either streaming in chunks or deferred (> auto_download_mb).
            # Returning None lets SyncManager queue this entity and auto-apply when ready!
            return None

        name = str(data.get("name", "SyncedImage"))
        source = str(data.get("source", "FILE"))
        img = self.find_by_uid(uid)

        # Avoid redundant disk reloads when the exact same SHA-256 hash is already loaded
        if img is not None and getattr(img, "stagesync_blob_hash", "") == blob_hash:
            if img.name != name:
                img.name = name
            return img

        if img is None:
            img = bpy.data.images.load(local_path, check_existing=False)
            set_uid(img, uid)
        else:
            img.filepath = local_path
            img.reload()

        img.name = name
        # Pack small static textures; leave movies & huge HDRIs cleanly backed by local room cache
        if source != "MOVIE":
            try:
                if os.path.getsize(local_path) <= PACK_INLINE_MAX_BYTES:
                    img.pack()
            except Exception:
                pass

        try:
            img.colorspace_settings.name = str(data.get("colorspace", "sRGB"))
        except Exception:
            pass
        try:
            img.alpha_mode = str(data.get("alpha_mode", "STRAIGHT"))
        except Exception:
            pass
        try:
            img.stagesync_blob_hash = blob_hash
        except Exception:
            pass
        return img

    def delete(self, uid: str, ctx: SyncContext) -> None:
        img = self.find_by_uid(uid)
        if img is not None:
            bpy.data.images.remove(img, do_unlink=True)
