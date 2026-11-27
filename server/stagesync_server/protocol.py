"""
StageSync Binary + JSON Wire Protocol (MIT License).

Frame layout (big-endian):
  [4 bytes: header_len][4 bytes: binary_len][header_len UTF-8 JSON][binary_len raw bytes]

Zero external dependencies — pure Python standard library.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
import hashlib
import json
import struct
from typing import Any, Dict, Tuple


PROTOCOL_VERSION = 1
HEADER_STRUCT = struct.Struct(">II")
MAX_HEADER_BYTES = 4 * 1024 * 1024        # 4 MB JSON metadata cap
MAX_FRAME_BYTES = 64 * 1024 * 1024        # 64 MB binary payload cap

# Ordered dependency sequence when replaying a room snapshot to late joiners
SYNC_ORDER: Tuple[str, ...] = (
    "collection",
    "image",
    "material",
    "mesh",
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
    header: Dict[str, Any]
    binary: bytes = b""

    @property
    def msg_type(self) -> str:
        return str(self.header.get("type", ""))


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def encode_frame(header: Dict[str, Any], binary: bytes = b"") -> bytes:
    header_bytes = json.dumps(header, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    if len(header_bytes) > MAX_HEADER_BYTES:
        raise ValueError(f"Header exceeds max size ({len(header_bytes)} > {MAX_HEADER_BYTES})")
    if len(binary) > MAX_FRAME_BYTES:
        raise ValueError(f"Binary payload exceeds max size ({len(binary)} > {MAX_FRAME_BYTES})")
    return HEADER_STRUCT.pack(len(header_bytes), len(binary)) + header_bytes + binary


def decode_frame(raw: bytes) -> Tuple[Frame, bytes]:
    """Decode one frame from a raw byte buffer; returns (Frame, remaining_bytes)."""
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
    """Read a single length-prefixed frame from an asyncio StreamReader. Returns None on EOF."""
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
    writer.write(encode_frame(header, binary))
    await writer.drain()
