import struct
import zlib
from dataclasses import dataclass

from . import ChunkDecodeError, UnsupportedChunkFormat, DecodedChunk
from .aquatic import decode_aquatic_chunk
from .legacy import decode_legacy_nbt_chunk
from .tile_storage import SUPPORTED_VERSIONS, decode_tile_storage_chunk

SECTOR = 4096
REGION_SLOTS = 1024
FLAG_RLE = 0x80000000
FLAG_V11 = 0x40000000
LEN_MASK = 0x3FFFFFFF
MAX_CHUNK_BYTES = 64 * 1024 * 1024


@dataclass
class RegionChunk:
    slot: int
    local_x: int
    local_z: int
    length: int
    flags: int
    decomp_len: int
    payload: bytes
    warnings: list


def rle_decode(src):
    out = bytearray()
    i, n = 0, len(src)
    while i < n:
        b = src[i]
        i += 1
        if b != 255:
            out.append(b)
            continue
        if i >= n:
            raise ChunkDecodeError("RLE stream ends after escape byte")
        count = src[i]
        i += 1
        if count < 3:
            out.extend(b"\xff" * (count + 1))
        else:
            if i >= n:
                raise ChunkDecodeError("RLE stream ends inside a run")
            out.extend(bytes([src[i]]) * (count + 1))
            i += 1
        if len(out) > MAX_CHUNK_BYTES:
            raise ChunkDecodeError("RLE output exceeds sane chunk size")
    return bytes(out)


def iter_region_chunks(region):
    if len(region) < 2 * SECTOR:
        raise ChunkDecodeError(
            f"region file is {len(region)} bytes; header needs {2 * SECTOR}")
    for slot in range(REGION_SLOTS):
        loc = struct.unpack_from(">I", region, slot * 4)[0]
        if loc == 0:
            continue
        sector, count = loc >> 8, loc & 0xFF
        if sector < 2:
            yield slot, None, f"slot {slot}: sector {sector} points into the header"
            continue
        fo = sector * SECTOR
        if fo + 8 > len(region):
            yield slot, None, f"slot {slot}: chunk offset {fo} is beyond end of region"
            continue
        raw_len, decomp_len = struct.unpack_from(">II", region, fo)
        length = raw_len & LEN_MASK
        if length == 0:
            yield slot, None, f"slot {slot}: zero-length chunk"
            continue
        if fo + 8 + length > len(region):
            yield slot, None, (f"slot {slot}: chunk length {length} runs past "
                               "end of region file")
            continue
        warns = []
        if count and 8 + length > count * SECTOR:
            warns.append(f"chunk is larger than its {count} allocated sector(s)")
        yield slot, RegionChunk(slot, slot % 32, slot // 32, length,
                                raw_len & ~LEN_MASK, decomp_len,
                                bytes(region[fo + 8:fo + 8 + length]), warns), None


def inflate_ps3_payload(rc):
    p = rc.payload
    if len(p) < 5:
        raise ChunkDecodeError("compressed chunk payload is too short")
    rle_size = struct.unpack_from(">I", p, 0)[0]
    try:
        d = zlib.decompressobj(-15)
        data = d.decompress(p[4:], MAX_CHUNK_BYTES)
        if not d.eof:
            raise ChunkDecodeError("deflate stream incomplete or too large")
    except zlib.error as exc:
        raise ChunkDecodeError(f"deflate error: {exc}") from exc
    if len(data) != rle_size:
        rc.warnings.append(
            f"inflated size {len(data)} != stored rleSize {rle_size}")
    if rc.flags & FLAG_RLE:
        data = rle_decode(data)
    return data


def identify_payload(payload):
    if len(payload) < 2:
        raise ChunkDecodeError("chunk is empty")
    if payload[0] == 0x0A:
        return "legacy-nbt", None
    v = struct.unpack_from(">h", payload, 0)[0]
    if v in SUPPORTED_VERSIONS:
        return f"tile-storage v{v}", v
    if v == 12:
        return "sectioned tile storage v12", 12
    return f"unknown (version word {v})", v


def decode_chunk(payload):
    name, version = identify_payload(payload)
    if version == 12:
        return decode_aquatic_chunk(payload)
    if name == "legacy-nbt":
        return decode_legacy_nbt_chunk(payload)
    if version in SUPPORTED_VERSIONS:
        return decode_tile_storage_chunk(payload)
    raise UnsupportedChunkFormat(f"unrecognised chunk format: {name}")
