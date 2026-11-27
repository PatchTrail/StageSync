"""
StageSync Binary + JSON Wire Protocol (MIT License, v0.2.0).

Every message sent over TCP (or tunneled through an Iroh P2P QUIC pipe) uses a
simple, language-agnostic length-prefixed frame format:

  +------------------+------------------+--------------------+------------------+
  | header_len (4 B) | binary_len (4 B) | UTF-8 JSON header  | raw binary bytes |
  +------------------+------------------+--------------------+------------------+
    unsigned >I        unsigned >I         metadata & type      mesh / file chunk

Why this layout?
  - Keeps binary payloads (NumPy vertex arrays, image/font/audio/blend chunks)
    raw without base64 bloat (+33% overhead).
  - Pure Python stdlib (`struct`, `json`, `hashlib`, `asyncio`) with zero C/pip
    dependencies, so any DCC or language can implement a compatible client.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
import hashlib
import json
import struct
from typing import Any, Dict, Tuple


PROTOCOL_VERSION = 2
HEADER_STRUCT = struct.Struct(">II")

# Safety ceilings to reject corrupted or malicious frames before allocating memory.
MAX_HEADER_BYTES = 4 * 1024 * 1024        # 4 MB JSON metadata cap
MAX_FRAME_BYTES = 64 * 1024 * 1024        # 64 MB single-frame binary cap

# Large assets (textures, HDRIs, audio, linked .blend libraries) are streamed in
# 1 MB chunks so live object transforms and presence frames stay responsive.
BLOB_CHUNK_SIZE = 1024 * 1024             # 1 MB per chunk

# Dependency-safe creation order when replaying a compacted room snapshot to a
# newly joined artist. For example, images/fonts/libraries arrive before materials
# and objects that reference them by UID.
SYNC_ORDER: Tuple[str, ...] = (
    "collection",
    "library",
    "font",
    "image",
    "sound",
    "material",
    "mesh",
    "text_curve",
    "camera",
    "light",
    "armature",
    "grease_pencil",
    "action",
    "object",
    "modifier",
)


@dataclass(frozen=True)
class Frame:
    """Single decoded StageSync protocol frame."""

    header: Dict[str, Any]
    binary: bytes = b""

    @property
    def msg_type(self) -> str:
        return str(self.header.get("type", ""))


def sha256_hex(data: bytes) -> str:
    """Compute lowercase SHA-256 hex digest used to deduplicate binary blobs."""
    return hashlib.sha256(data).hexdigest()


def encode_frame(header: Dict[str, Any], binary: bytes = b"") -> bytes:
    """Serialize a JSON header dict and optional raw binary payload into wire bytes."""
    header_bytes = json.dumps(header, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    if len(header_bytes) > MAX_HEADER_BYTES:
        raise ValueError(f"Header exceeds max size ({len(header_bytes)} > {MAX_HEADER_BYTES})")
    if len(binary) > MAX_FRAME_BYTES:
        raise ValueError(f"Binary payload exceeds max size ({len(binary)} > {MAX_FRAME_BYTES})")
    return HEADER_STRUCT.pack(len(header_bytes), len(binary)) + header_bytes + binary


def decode_frame(raw: bytes) -> Tuple[Frame, bytes]:
    """Decode one frame from a byte buffer; returns (Frame, remaining_trailing_bytes)."""
    if len(raw) < HEADER_STRUCT.size:
        raise ValueError("Incomplete frame prefix")
    h_len, b_len = HEADER_STRUCT.unpack_from(raw, 0)
    if h_len > MAX_HEADER_BYTES or b_len > MAX_FRAME_BYTES:
        raise ValueError(f"Frame exceeds allowed limits: header={h_len}, binary={b_len}")
    total = HEADER_STRUCT.size + h_len + b_len
    if len(raw) < total:
        raise ValueError("Incomplete frame body")
    h_start = HEADER_STRUCT.size
    h_end = h_start + h_len
    header = json.loads(raw[h_start:h_end].decode("utf-8"))
    binary = raw[h_end:total]
    return Frame(header=header, binary=binary), raw[total:]


async def read_frame(reader: asyncio.StreamReader) -> Frame | None:
    """Read one length-prefixed frame from an asyncio stream. Returns None on clean EOF."""
    try:
        prefix = await reader.readexactly(HEADER_STRUCT.size)
    except asyncio.IncompleteReadError as exc:
        if len(exc.partial) == 0:
            return None
        raise ConnectionError("Connection closed mid-frame header") from exc

    h_len, b_len = HEADER_STRUCT.unpack(prefix)
    if h_len > MAX_HEADER_BYTES or b_len > MAX_FRAME_BYTES:
        raise ValueError(f"Oversized frame rejected (header={h_len}, binary={b_len})")

    header_raw = await reader.readexactly(h_len)
    binary = await reader.readexactly(b_len) if b_len > 0 else b""
    header = json.loads(header_raw.decode("utf-8"))
    if not isinstance(header, dict):
        raise ValueError("Frame header must be a JSON object")
    return Frame(header=header, binary=binary)


async def write_frame(writer: asyncio.StreamWriter, header: Dict[str, Any], binary: bytes = b"") -> None:
    """Write and flush a single frame onto an asyncio stream."""
    writer.write(encode_frame(header, binary))
    await writer.drain()
