"""
Sync handlers for Custom Fonts (`.ttf` / `.otf`) and 3D Text (`FONT`) Objects.

Cross-OS problem solved:
  When a Windows artist selects a Windows-only system font on a 3D Text object,
  teammates on macOS or Linux would fall back to Blender's default Bfont.
  `FontHandler` automatically reads the font file bytes, streams them once via
  StageSync's SHA-256 blob store, and packs them into every teammate's scene.
"""

from __future__ import annotations

import os
from typing import Any, Dict, Iterable, List, Optional, Tuple

import bpy

from ..core.registry import ensure_uid, set_uid
from .base import BaseSyncHandler, SyncContext, find_datablock_by_uid


BUILTIN_FONT_MARKERS = ("<builtin>", "Bfont", "Bfont Regular")


def _is_builtin_font(font: Any) -> bool:
    fp = getattr(font, "filepath", "") or ""
    return fp == "<builtin>" or font.name in BUILTIN_FONT_MARKERS


def _extract_font_bytes(font: Any) -> Optional[Tuple[bytes, str]]:
    if font.packed_file is not None and font.packed_file.data:
        raw = bytes(font.packed_file.data)
        ext = os.path.splitext(font.filepath or font.name)[1].lower() or ".ttf"
        return raw, ext
    if font.filepath and font.filepath != "<builtin>":
        abs_path = bpy.path.abspath(font.filepath)
        if os.path.isfile(abs_path):
            with open(abs_path, "rb") as f:
                raw = f.read()
            ext = os.path.splitext(abs_path)[1].lower() or ".ttf"
            return raw, ext
    return None


class FontHandler(BaseSyncHandler):
    """Auto-syncs custom `.ttf`/`.otf` font files across Windows, macOS, and Linux."""

    entity_type = "font"
    pref_flag = "sync_fonts"

    def iter_local(self, ctx: SyncContext) -> Iterable[Any]:
        return [f for f in bpy.data.fonts if not _is_builtin_font(f)]

    def find_by_uid(self, uid: str) -> Optional[Any]:
        return find_datablock_by_uid(bpy.data.fonts, uid)

    def serialize(self, item: Any, ctx: SyncContext) -> Optional[Tuple[Dict[str, Any], bytes]]:
        extracted = _extract_font_bytes(item)
        if extracted is None:
            return None
        raw, ext = extracted
        blob_hash = ctx.publish_blob(raw, {"name": item.name, "ext": ext, "kind": "font"})
        return {"name": item.name, "blob_hash": blob_hash, "ext": ext}, b""

    def apply(self, uid: str, data: Dict[str, Any], binary: bytes, ctx: SyncContext) -> Optional[Any]:
        blob_hash = str(data.get("blob_hash", ""))
        ext = str(data.get("ext", ".ttf"))
        local_path = ctx.resolve_blob_path(blob_hash, ext)
        if not local_path:
            # Blob is still streaming or deferred; SyncManager will re-apply once downloaded.
            return None

        name = str(data.get("name", "SyncedFont"))
        font = self.find_by_uid(uid)
        if font is not None and getattr(font, "stagesync_blob_hash", "") == blob_hash:
            if font.name != name:
                font.name = name
            return font

        if font is None:
            font = bpy.data.fonts.load(local_path, check_existing=False)
            set_uid(font, uid)
        else:
            font.filepath = local_path
        font.name = name
        try:
            font.pack()
        except Exception:
            pass
        try:
            font.stagesync_blob_hash = blob_hash
        except Exception:
            pass
        return font

    def delete(self, uid: str, ctx: SyncContext) -> None:
        font = self.find_by_uid(uid)
        if font is not None and not _is_builtin_font(font):
            bpy.data.fonts.remove(font, do_unlink=True)


class TextCurveHandler(BaseSyncHandler):
    """Syncs 3D Text (`bpy.types.TextCurve`) data-blocks and their custom font references."""

    entity_type = "text_curve"
    pref_flag = "sync_fonts"

    def iter_local(self, ctx: SyncContext) -> Iterable[Any]:
        return [c for c in bpy.data.curves if isinstance(c, bpy.types.TextCurve)]

    def find_by_uid(self, uid: str) -> Optional[Any]:
        return find_datablock_by_uid(
            (c for c in bpy.data.curves if isinstance(c, bpy.types.TextCurve)), uid
        )

    def _font_uid(self, font: Any) -> Optional[str]:
        if font is None or _is_builtin_font(font):
            return None
        return ensure_uid(font)

    def serialize(self, item: Any, ctx: SyncContext) -> Optional[Tuple[Dict[str, Any], bytes]]:
        mat_uids: List[Optional[str]] = [
            ensure_uid(m) if m is not None else None for m in item.materials
        ]
        data = {
            "name": item.name,
            "body": str(item.body),
            "size": round(float(item.size), 5),
            "extrude": round(float(item.extrude), 5),
            "bevel_depth": round(float(item.bevel_depth), 5),
            "align_x": str(item.align_x),
            "align_y": str(item.align_y),
            "space_character": round(float(item.space_character), 4),
            "space_word": round(float(item.space_word), 4),
            "space_line": round(float(item.space_line), 4),
            "font_uid": self._font_uid(item.font),
            "font_bold_uid": self._font_uid(item.font_bold),
            "font_italic_uid": self._font_uid(item.font_italic),
            "materials": mat_uids,
        }
        return data, b""

    def apply(self, uid: str, data: Dict[str, Any], binary: bytes, ctx: SyncContext) -> Optional[Any]:
        tc = self.find_by_uid(uid)
        name = str(data.get("name", "Text"))
        if tc is None:
            tc = bpy.data.curves.new(name=name, type="FONT")
            set_uid(tc, uid)
        elif tc.name != name:
            tc.name = name

        tc.body = str(data.get("body", ""))
        tc.size = float(data.get("size", 1.0))
        tc.extrude = float(data.get("extrude", 0.0))
        tc.bevel_depth = float(data.get("bevel_depth", 0.0))
        tc.align_x = str(data.get("align_x", "LEFT"))
        tc.align_y = str(data.get("align_y", "TOP_BASELINE"))
        tc.space_character = float(data.get("space_character", 1.0))
        tc.space_word = float(data.get("space_word", 1.0))
        tc.space_line = float(data.get("space_line", 1.0))

        for field_name, attr_name in (
            ("font_uid", "font"),
            ("font_bold_uid", "font_bold"),
            ("font_italic_uid", "font_italic"),
        ):
            f_uid = data.get(field_name)
            if f_uid:
                font = find_datablock_by_uid(bpy.data.fonts, str(f_uid))
                if font is not None:
                    setattr(tc, attr_name, font)

        tc.materials.clear()
        for m_uid in data.get("materials", []):
            mat = find_datablock_by_uid(bpy.data.materials, str(m_uid)) if m_uid else None
            tc.materials.append(mat)
        return tc

    def delete(self, uid: str, ctx: SyncContext) -> None:
        tc = self.find_by_uid(uid)
        if tc is not None:
            bpy.data.curves.remove(tc, do_unlink=True)
