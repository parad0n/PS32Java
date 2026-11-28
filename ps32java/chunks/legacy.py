from . import (ChunkDecodeError, DecodedChunk, HALF_HEIGHT, BLOCKS_PER_HALF,
               CHUNK_BLOCKS)
from .tile_storage import join_halves, _LOW, _HIGH
from ..nbt.reader import NbtError, read_nbt

_NIBBLES_HALF = BLOCKS_PER_HALF // 2


def _expand(packed):
    out = bytearray(len(packed) * 2)
    out[0::2] = packed.translate(_LOW)
    out[1::2] = packed.translate(_HIGH)
    return out


def decode_legacy_nbt_chunk(payload):
    try:
        _n, root, _e = read_nbt(payload, 0)
    except NbtError as exc:
        raise ChunkDecodeError(f"legacy NBT chunk unreadable: {exc}") from exc
    level = root.get("Level", root)
    if "Blocks" not in level:
        raise ChunkDecodeError("legacy NBT chunk has no Blocks array")
    blocks = bytes(level["Blocks"])
    if len(blocks) == CHUNK_BLOCKS:
        tall = True
    elif len(blocks) == BLOCKS_PER_HALF:
        tall = False
    else:
        raise ChunkDecodeError(
            f"Blocks array is {len(blocks)} bytes; expected {BLOCKS_PER_HALF} "
            f"(128 tall) or {CHUNK_BLOCKS} (256 tall)")
    warnings = []
    want = _NIBBLES_HALF * (2 if tall else 1)

    def nibbles(key, upper_fill=0):
        lower = bytearray(BLOCKS_PER_HALF)
        upper = bytearray(BLOCKS_PER_HALF)
        raw = bytes(level[key]) if key in level else b""
        if raw and len(raw) != want:
            raise ChunkDecodeError(f"{key} is {len(raw)} bytes, expected {want}")
        if raw:
            vals = _expand(raw)
            lower[:] = vals[:BLOCKS_PER_HALF]
            if tall:
                upper[:] = vals[BLOCKS_PER_HALF:]
        elif key in ("Data", "SkyLight", "BlockLight"):
            warnings.append(f"{key} missing; filled with default")
        if not tall and upper_fill:
            upper[:] = bytes([upper_fill]) * BLOCKS_PER_HALF
        return join_halves(lower, upper)

    if tall:
        full = join_halves(bytearray(blocks[:BLOCKS_PER_HALF]),
                           bytearray(blocks[BLOCKS_PER_HALF:]))
    else:
        full = join_halves(bytearray(blocks), bytearray(BLOCKS_PER_HALF))
        warnings.append("128-tall chunk promoted to 256 (empty upper half added)")

    def scalar(key, default=0):
        return int(level[key]) if key in level else default

    biomes = bytes(level["Biomes"]) if "Biomes" in level else None
    if biomes is not None and len(biomes) != 256:
        warnings.append(f"Biomes array has {len(biomes)} bytes (expected 256); dropped")
        biomes = None
    hm = bytes(level["HeightMap"]) if "HeightMap" in level else None
    if hm is not None and len(hm) != 256:
        hm = None

    chunk = DecodedChunk(
        x=scalar("xPos"), z=scalar("zPos"),
        format=f"legacy-nbt-{256 if tall else 128}", version=None,
        source_height=256 if tall else 128,
        last_update=scalar("LastUpdate"), inhabited_time=0,
        blocks=full, data=nibbles("Data"),
        sky_light=nibbles("SkyLight", upper_fill=15),
        block_light=nibbles("BlockLight"),
        height_map=hm, terrain_populated=scalar("TerrainPopulated", 1),
        biomes=biomes,
        entities=list(level.get("Entities", [])),
        tile_entities=list(level.get("TileEntities", [])),
        tile_ticks=list(level.get("TileTicks", [])),
        warnings=warnings)
    return chunk
