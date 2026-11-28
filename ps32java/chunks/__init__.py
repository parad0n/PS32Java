from dataclasses import dataclass, field


class ChunkDecodeError(ValueError):
    pass


class UnsupportedChunkFormat(ChunkDecodeError):
    pass


HALF_HEIGHT = 128
BLOCKS_PER_HALF = HALF_HEIGHT * 16 * 16
CHUNK_BLOCKS = 256 * 16 * 16


@dataclass
class DecodedChunk:
    x: int
    z: int
    format: str
    version: int | None
    source_height: int
    last_update: int
    inhabited_time: int
    blocks: bytearray
    data: bytearray
    sky_light: bytearray
    block_light: bytearray
    height_map: bytes | None
    terrain_populated: int | None
    biomes: bytes | None
    entities: list = field(default_factory=list)
    tile_entities: list = field(default_factory=list)
    tile_ticks: list = field(default_factory=list)
    warnings: list = field(default_factory=list)
