import os
import random
import struct
import zlib

from ps32java.nbt import (ByteArray, Byte, Compound, Double, Int, List, Long,
                             Short, TAG_COMPOUND)
from ps32java.nbt.writer import write_nbt

SECT = 4096


def make_arrays(seed=1, with_upper=True):
    rnd = random.Random(seed)
    blocks, data = bytearray(65536), bytearray(65536)
    sky, light = bytearray(65536), bytearray(65536)
    for xz in range(256):
        h = 60 + rnd.randint(0, 6)
        for y in range(256):
            i = xz * 256 + y
            if y == 0:
                blocks[i] = 7
            elif y < h - 3:
                blocks[i] = 1
            elif y < h:
                blocks[i] = 3
            elif y == h:
                blocks[i] = 2
            elif with_upper and y in (200, 201) and xz % 9 == 0:
                blocks[i] = rnd.choice([20, 5, 17, 95])
            if blocks[i] in (5, 17, 95):
                data[i] = rnd.randint(0, 15)
            sky[i] = 15 if y > h else rnd.randint(0, 2)
            light[i] = rnd.randint(0, 15) if (xz + y) % 53 == 0 else 0
    return blocks, data, sky, light


def split(arr):
    lo, hi = bytearray(32768), bytearray(32768)
    for xz in range(256):
        lo[xz * 128:xz * 128 + 128] = arr[xz * 256:xz * 256 + 128]
        hi[xz * 128:xz * 128 + 128] = arr[xz * 256 + 128:xz * 256 + 256]
    return lo, hi


def _idx(block, tile):
    return (((block & 0x180) << 6) | ((block & 0x060) << 4) | ((block & 0x01F) << 2)
            | ((tile & 0x30) << 7) | ((tile & 0x0C) << 5) | (tile & 0x03))


def encode_block_half(half, *, force_kind=None):
    descs, data = bytearray(1024), bytearray()
    for b in range(512):
        tiles = [half[_idx(b, t)] for t in range(64)]
        distinct = []
        for v in tiles:
            if v not in distinct:
                distinct.append(v)
        if len(distinct) == 1 and force_kind is None:
            struct.pack_into("<H", descs, b * 2, 3 | 4 | (distinct[0] << 8))
            continue
        n = len(distinct)
        if force_kind == "lit" or n > 16:
            kind = 3
            payload = bytes(tiles)
        else:
            kind = 0 if n <= 2 else (1 if n <= 4 else 2)
            if force_kind in (0, 1, 2):
                kind = max(kind, force_kind)
            bits = (1, 2, 4)[kind]
            psize = 1 << bits
            pal = bytearray(psize)
            pal[:n] = bytes(distinct)
            packed = bytearray(8 << kind)
            for t in range(64):
                bitpos = t * bits
                packed[bitpos // 8] |= distinct.index(tiles[t]) << (bitpos % 8)
            payload = bytes(pal) + bytes(packed)
        while len(data) % 2:
            data.append(0)
        at = len(data)
        data += payload
        struct.pack_into("<H", descs, b * 2, ((at << 1) & 0xFFFC) | kind)
    blob = bytes(descs) + bytes(data)
    return struct.pack(">i", len(blob)) + blob


def encode_nibble_half(half, all15):
    ids, pool = bytearray(128), bytearray()
    for y in range(128):
        layer = half[y::128]
        plane = bytes((layer[i] & 15) | ((layer[i + 1] & 15) << 4) for i in range(0, 256, 2))
        if not any(plane):
            ids[y] = 128
        elif all15 and plane == b"\xff" * 128:
            ids[y] = 129
        else:
            ids[y] = len(pool) // 128
            pool += plane
    return struct.pack(">i", len(pool) // 128) + bytes(ids) + bytes(pool)


def tail_nbt(entities=(), tiles=(), ticks=()):
    root = Compound(Entities=List(list(entities), elem_type=TAG_COMPOUND),
                    TileEntities=List(list(tiles), elem_type=TAG_COMPOUND))
    if ticks:
        root["TileTicks"] = List(list(ticks), elem_type=TAG_COMPOUND)
    return write_nbt(root, "")


def encode_tile_chunk(version, cx, cz, arrays, *, tail=b"", terrain=2, biome=1,
                      height=None, last_update=1000, inhabited=55, force_kind=None):
    blocks, data, sky, light = arrays
    out = bytearray(struct.pack(">hiiq", version, cx, cz, last_update))
    if version >= 9:
        out += struct.pack(">q", inhabited)
    for half in split(blocks):
        out += encode_block_half(half, force_kind=force_kind)
    for arr, a15 in ((data, False), (sky, True), (light, True)):
        for half in split(arr):
            out += encode_nibble_half(half, a15)
    out += bytes(height if height is not None else bytes(range(256)))
    out += struct.pack(">H", terrain)
    out += bytes([biome]) * 256
    out += tail
    return bytes(out)


def encode_legacy_chunk(cx, cz, arrays, tall=True, entities=(), tiles=()):
    blocks, data, sky, light = arrays

    def nib(a):
        return bytes((a[i] & 15) | ((a[i + 1] & 15) << 4) for i in range(0, len(a), 2))

    lo_b, hi_b = split(blocks)
    lo_d, hi_d = split(data)
    lo_s, hi_s = split(sky)
    lo_l, hi_l = split(light)
    if tall:
        B, D, S, L = bytes(lo_b + hi_b), nib(lo_d + hi_d), nib(lo_s + hi_s), nib(lo_l + hi_l)
    else:
        B, D, S, L = bytes(lo_b), nib(lo_d), nib(lo_s), nib(lo_l)
    level = Compound(xPos=Int(cx), zPos=Int(cz), LastUpdate=Long(9), Blocks=ByteArray(B),
                     Data=ByteArray(D), SkyLight=ByteArray(S), BlockLight=ByteArray(L),
                     HeightMap=ByteArray(bytes(256)), TerrainPopulated=Byte(1),
                     Entities=List(list(entities), elem_type=TAG_COMPOUND),
                     TileEntities=List(list(tiles), elem_type=TAG_COMPOUND))
    if tall:
        level["Biomes"] = ByteArray(bytes([4]) * 256)
    return write_nbt(Compound(Level=level), "")


def encode_v12_stub(cx, cz):
    return struct.pack(">hiiqq", 12, cx, cz, 0, 0) + bytes(200)


def rle_encode(src):
    out = bytearray()
    i, n = 0, len(src)
    while i < n:
        b = src[i]
        j = i
        while j < n and src[j] == b and j - i < 256:
            j += 1
        run = j - i
        if run >= 4:
            out += bytes([255, run - 1, b])
        elif b == 255:
            out += bytes([255, run - 1])
        else:
            out += bytes([b]) * run
        i = j
    return bytes(out)


def ps3_frame(raw, *, use_rle=True, flags_extra=0):
    body = rle_encode(raw) if use_rle else raw
    co = zlib.compressobj(6, zlib.DEFLATED, -15)
    payload = struct.pack(">I", len(body)) + co.compress(body) + co.flush()
    length = len(payload) | (0x80000000 if use_rle else 0) | flags_extra
    return struct.pack(">II", length, len(raw)) + payload


def build_region(frames):
    header, body, nxt = bytearray(SECT * 2), bytearray(), 2
    for slot, frame in sorted(frames.items()):
        pad = frame + b"\x00" * ((-len(frame)) % SECT)
        count = len(pad) // SECT
        struct.pack_into(">I", header, slot * 4, (nxt << 8) | count)
        body += pad
        nxt += count
    return bytes(header + body)


def build_gamedata(files, save_version=9, original=9):
    body, entries, cursor = bytearray(), [], 12
    for name, blob in files.items():
        entries.append((name, len(blob), cursor))
        body += blob
        cursor += len(blob)
    table = bytearray()
    for name, length, start in entries:
        table += name.encode("utf-16-be")[:128].ljust(128, b"\x00")
        table += struct.pack(">IIq", length, start, 0)
    return struct.pack(">IIhh", cursor, len(entries), original, save_version) + bytes(body) + bytes(table)


def make_level_dat(seed=12345, spawn=(8, 70, 8)):
    data = Compound(RandomSeed=Long(seed), SpawnX=Int(spawn[0]), SpawnY=Int(spawn[1]),
                    SpawnZ=Int(spawn[2]), LevelName="world", GameType=Int(0),
                    XZSize=Int(54), HellScale=Int(3), Time=Long(5000), DayTime=Long(5000))
    return write_nbt(Compound(Data=data), "")


def make_param_sfo(title):
    key = b"SUB_TITLE\x00"
    val = title.encode("utf-8") + b"\x00"
    key_tbl = 0x14 + 16
    data_tbl = key_tbl + len(key)
    head = b"\x00PSF" + struct.pack("<IIII", 0x101, key_tbl, data_tbl, 1)
    ent = struct.pack("<HHIII", 0, 0x0204, len(val), len(val), 0)
    return head + ent + key + val


def sample_entities(cx, cz):
    return [Compound(id="Pig", Pos=List([Double(cx * 16 + 3.5), Double(70.0), Double(cz * 16 + 4.5)],
                                        elem_type=6), Health=Short(10))]


def sample_tiles(cx, cz, block_y=64):
    return [Compound(id="Chest", x=Int(cx * 16 + 2), y=Int(block_y), z=Int(cz * 16 + 2),
                     Items=List([Compound(id=Short(4), Count=Byte(3), Damage=Short(0), Slot=Byte(0))],
                                elem_type=TAG_COMPOUND))]


def write_save_folder(path, files, title="My World"):
    os.makedirs(path, exist_ok=True)
    with open(os.path.join(path, "GAMEDATA"), "wb") as f:
        f.write(build_gamedata(files))
    with open(os.path.join(path, "PARAM.SFO"), "wb") as f:
        f.write(make_param_sfo(title))
    with open(os.path.join(path, "THUMB"), "wb") as f:
        f.write(b"\x89PNG\r\n\x1a\n")
    return path


def standard_world_files(chunk_version=10, n_overworld=4):
    ow = {}
    coords = [(0, 0), (1, 0), (0, 1), (1, 1), (2, 0), (2, 1)][:n_overworld]
    for i, (cx, cz) in enumerate(coords):
        raw = encode_tile_chunk(chunk_version, cx, cz, make_arrays(i + 1),
                                tail=tail_nbt(sample_entities(cx, cz), sample_tiles(cx, cz, 64)))
        ow[cx + cz * 32] = ps3_frame(raw)
    nether = {0: ps3_frame(encode_tile_chunk(chunk_version, 0, 0, make_arrays(50, False),
                                             tail=tail_nbt()))}
    end = {0: ps3_frame(encode_tile_chunk(chunk_version, 0, 0, make_arrays(60, False),
                                          tail=tail_nbt()))}
    return {
        "level.dat": make_level_dat(),
        "r.0.0.mcr": build_region(ow),
        "DIM-1r.0.0.mcr": build_region(nether),
        "DIM1/r.0.0.mcr": build_region(end),
        "players/abc.dat": b"\x00",
        "data/map_0.dat": b"\x00",
    }
