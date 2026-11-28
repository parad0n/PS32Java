import struct

from . import (ChunkDecodeError, DecodedChunk, HALF_HEIGHT, BLOCKS_PER_HALF,
               CHUNK_BLOCKS)
from ..nbt.reader import NbtError, read_nbt

SUPPORTED_VERSIONS = (8, 9, 10, 11)

_LOW = bytes(b & 0x0F for b in range(256))
_HIGH = bytes(b >> 4 for b in range(256))


def _tile_index(block, tile):
    i = ((block & 0x180) << 6) | ((block & 0x060) << 4) | ((block & 0x01F) << 2)
    i |= ((tile & 0x30) << 7) | ((tile & 0x0C) << 5) | (tile & 0x03)
    return i


_TILE_INDEX = [[_tile_index(b, t) for t in range(64)] for b in range(512)]


def _need(buf, off, n, what):
    if n < 0 or off + n > len(buf):
        raise ChunkDecodeError(
            f"truncated {what}: need {n} byte(s) at offset {off}, "
            f"chunk has {len(buf)}")


def read_block_storage(buf, off):
    _need(buf, off, 4, "block storage header")
    allocated = struct.unpack_from(">i", buf, off)[0]
    off += 4
    if allocated < 1024:
        raise ChunkDecodeError(f"block storage size {allocated} < 1024 (descriptor table)")
    _need(buf, off, allocated, "block storage")
    blob = buf[off:off + allocated]
    off += allocated
    data = blob[1024:]
    out = bytearray(BLOCKS_PER_HALF)
    for block in range(512):
        desc = blob[block * 2] | (blob[block * 2 + 1] << 8)
        kind = desc & 3
        where = _TILE_INDEX[block]
        if kind == 3:
            if desc & 4:
                v = (desc >> 8) & 0xFF
                for t in range(64):
                    out[where[t]] = v
            else:
                at = (desc >> 1) & 0x7FFE
                lit = data[at:at + 64]
                if len(lit) < 64:
                    raise ChunkDecodeError(
                        f"block {block}: literal tiles at {at} run past storage end")
                for t in range(64):
                    out[where[t]] = lit[t]
            continue
        bits = (1, 2, 4)[kind]
        psize = 1 << bits
        shift = 3 - kind
        bit_mask = 7 >> kind
        byte_mask = 62 >> shift
        at = (desc >> 1) & 0x7FFE
        palette = data[at:at + psize]
        packed = data[at + psize:at + psize + (8 << kind)]
        if len(palette) < psize or len(packed) < (8 << kind):
            raise ChunkDecodeError(
                f"block {block}: palette/indices at {at} run past storage end")
        mask = psize - 1
        for t in range(64):
            out[where[t]] = palette[(packed[(t >> shift) & byte_mask]
                                     >> ((t & bit_mask) * bits)) & mask]
    return out, off


def read_nibble_storage(buf, off, allow_all_fifteen):
    _need(buf, off, 4, "nibble storage header")
    count = struct.unpack_from(">i", buf, off)[0]
    off += 4
    if count < 0 or count > 128:
        raise ChunkDecodeError(f"nibble storage plane count {count} out of range 0..128")
    size = 128 + count * 128
    _need(buf, off, size, "nibble storage")
    ids = buf[off:off + 128]
    pool = buf[off + 128:off + size]
    off += size
    flat = bytearray(BLOCKS_PER_HALF)
    for y in range(HALF_HEIGHT):
        pid = ids[y]
        if pid == 128:
            continue
        if pid == 129 and allow_all_fifteen:
            flat[y::HALF_HEIGHT] = b"\x0f" * 256
            continue
        if pid >= count:
            raise ChunkDecodeError(
                f"nibble layer y={y}: plane id {pid} but only {count} plane(s) stored")
        plane = pool[pid * 128:pid * 128 + 128]
        layer = bytearray(256)
        layer[0::2] = plane.translate(_LOW)
        layer[1::2] = plane.translate(_HIGH)
        flat[y::HALF_HEIGHT] = layer
    return flat, off


def join_halves(lower, upper):
    out = bytearray(CHUNK_BLOCKS)
    for xz in range(256):
        lo = xz * HALF_HEIGHT
        out[xz * 256:xz * 256 + 128] = lower[lo:lo + 128]
        out[xz * 256 + 128:xz * 256 + 256] = upper[lo:lo + 128]
    return out


def parse_tail(tail, chunk):
    if not tail:
        return
    try:
        _name, root, _end = read_nbt(tail, 0)
    except NbtError as exc:
        chunk.warnings.append(
            f"DATA LOSS: entity/tile-entity NBT unreadable ({exc}); "
            "entities, tile entities and tile ticks of this chunk were dropped")
        return
    chunk.entities = list(root.get("Entities", []))
    chunk.tile_entities = list(root.get("TileEntities", []))
    chunk.tile_ticks = list(root.get("TileTicks", []))


def decode_tile_storage_chunk(payload):
    _need(payload, 0, 2 + 4 + 4 + 8, "chunk header")
    version = struct.unpack_from(">h", payload, 0)[0]
    if version not in SUPPORTED_VERSIONS:
        raise ChunkDecodeError(f"not a tile-storage chunk (version word {version})")
    off = 2
    cx, cz = struct.unpack_from(">ii", payload, off)
    off += 8
    last_update = struct.unpack_from(">q", payload, off)[0]
    off += 8
    inhabited = 0
    if version >= 9:
        _need(payload, off, 8, "inhabitedTime")
        inhabited = struct.unpack_from(">q", payload, off)[0]
        off += 8

    lower_b, off = read_block_storage(payload, off)
    upper_b, off = read_block_storage(payload, off)
    lower_d, off = read_nibble_storage(payload, off, False)
    upper_d, off = read_nibble_storage(payload, off, False)
    lower_s, off = read_nibble_storage(payload, off, True)
    upper_s, off = read_nibble_storage(payload, off, True)
    lower_l, off = read_nibble_storage(payload, off, True)
    upper_l, off = read_nibble_storage(payload, off, True)

    _need(payload, off, 256 + 2 + 256, "height map / flags / biomes")
    height_map = bytes(payload[off:off + 256])
    off += 256
    flags = struct.unpack_from(">H", payload, off)[0]
    off += 2
    biomes = bytes(payload[off:off + 256])
    off += 256

    chunk = DecodedChunk(
        x=cx, z=cz, format=f"tile-storage v{version}", version=version,
        source_height=256, last_update=last_update, inhabited_time=inhabited,
        blocks=join_halves(lower_b, upper_b), data=join_halves(lower_d, upper_d),
        sky_light=join_halves(lower_s, upper_s),
        block_light=join_halves(lower_l, upper_l),
        height_map=height_map, terrain_populated=flags, biomes=biomes)
    parse_tail(bytes(payload[off:]), chunk)
    return chunk
