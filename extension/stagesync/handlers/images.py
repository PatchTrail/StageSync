"""
Sync handler for Image Textures (auto-sending image files with SHA-256 dedup).

Ensures all teammates see identical textures with zero pink missing-image materials.
"""

from __future__ import annotations

import os
import tempfile
from typing import Any, Dict, Iterable, Optional, Tuple

import bpy

from ..core.protocol import sha256_hex
from ..core.registry import set_uid
from .base import BaseSyncHandler, SyncContext, find_datablock_by_uid


def _extract_image_bytes(img: Any) -> Optional[Tuple[bytes, str]]:
    """Return (raw_file_bytes, file_extension) for packed, disk-backed, or generated images."""
    if img.packed_file is not None and img.packed_file.data:
        raw = bytes(img.packed_file.data)
        ext = os.path.splitext(img.filepath or img.name)[1].lower() or ".png"
        return raw, ext

    if img.source == "FILE" and img.filepath:
        abs_path = bpy.path.abspath(img.filepath)
        if os.path.isfile(abs_path):
            with open(abs_path, "rb") as f:
                raw = f.read()
            ext = os.path.splitext(abs_path)[1].lower() or ".png"
            return raw, ext

    # Generated or in-memory image with pixels: encode cleanly to PNG via temp file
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
    entity_type = "image"
    pref_flag = "sync_images"

    def iter_local(self, ctx: SyncContext) -> Iterable[Any]:
        # Skip internal Blender UI images (Render Result, Viewer Node)
        return [
            img for img in bpy.data.images
            if img.type not in ("RENDER_RESULT", "COMPOSITING") and img.source in ("FILE", "GENERATED")
        ]

    def find_by_uid(self, uid: str) -> Optional[Any]:
        return find_datablock_by_uid(bpy.data.images, uid)

    def serialize(self, item: Any, ctx: SyncContext) -> Optional[Tuple[Dict[str, Any], bytes]]:
        max_mb = float(getattr(ctx.settings, "max_image_mb", 25.0)) if ctx.settings else 25.0
        max_bytes = int(max(1.0, max_mb) * 1024 * 1024)

        extracted = _extract_image_bytes(item)
        if extracted is None:
            return None
        raw, ext = extracted
        if len(raw) == 0 or len(raw) > max_bytes:
            return None

        blob_hash = sha256_hex(raw)
        if blob_hash not in ctx.registry.uploaded_blobs:
            ctx.registry.store_blob(blob_hash, raw)
            ctx.send_blob(blob_hash, {"name": item.name, "ext": ext}, raw)

        colorspace = "sRGB"
        try:
            colorspace = str(item.colorspace_settings.name)
        except Exception:
            pass

        data = {
            "name": item.name,
            "blob_hash": blob_hash,
            "ext": ext,
            "colorspace": colorspace,
            "alpha_mode": str(getattr(item, "alpha_mode", "STRAIGHT")),
        }
        return data, b""

    def apply(self, uid: str, data: Dict[str, Any], binary: bytes, ctx: SyncContext) -> Optional[Any]:
        blob_hash = str(data.get("blob_hash", ""))
        raw = binary if binary else ctx.registry.get_blob(blob_hash)
        if not raw:
            return None

        name = str(data.get("name", "SyncedImage"))
        ext = str(data.get("ext", ".png")) or ".png"
        img = self.find_by_uid(uid)

        # Skip reloading pixel buffer if the exact same hash is already applied on this image
        if img is not None and getattr(img, "stagesync_blob_hash", "") == blob_hash:
            if img.name != name:
                img.name = name
            return img

        tmp_path = None
        try:
            fd, tmp_path = tempfile.mkstemp(suffix=ext, prefix="stagesync_rx_")
            os.close(fd)
            with open(tmp_path, "wb") as f:
                f.write(raw)

            if img is None:
                img = bpy.data.images.load(tmp_path, check_existing=False)
                set_uid(img, uid)
            else:
                img.filepath = tmp_path
                img.reload()

            img.name = name
            # Pack into the .blend in memory so temp file can be deleted cleanly
            try:
                img.pack()
            except Exception:
                pass

            colorspace = str(data.get("colorspace", "sRGB"))
            try:
                img.colorspace_settings.name = colorspace
            except Exception:
                pass
            alpha_mode = str(data.get("alpha_mode", "STRAIGHT"))
            try:
                img.alpha_mode = alpha_mode
            except Exception:
                pass
            try:
                img.stagesync_blob_hash = blob_hash
            except Exception:
                pass
            return img
        finally:
            if tmp_path and os.path.exists(tmp_path):
                try:
                    os.remove(tmp_path)
                except OSError:
                    pass

    def delete(self, uid: str, ctx: SyncContext) -> None:
        img = self.find_by_uid(uid)
        if img is not None:
            bpy.data.images.remove(img, do_unlink=True)
