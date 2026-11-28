import re
import struct
import zlib
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from ..chunks import ChunkDecodeError
from ..conversion.blocks import TARGETS, convert_blocks
from ..conversion.dimensions import DIMENSIONS
from ..conversion.entities import _ids_for, find_uuid_problems
from ..nbt.reader import NbtError, load_nbt
from .analyzer import iter_source_chunks

SECTOR = 4096
_MCA = re.compile(r"^r\.(-?\d+)\.(-?\d+)\.mca$")
_LOW = bytes(b & 0x0F for b in range(256))
_HIGH = bytes(b >> 4 for b in range(256))


@dataclass
class VerifyReport:
    errors: list = field(default_factory=list)
    warnings: list = field(default_factory=list)
    stats: Counter = field(default_factory=Counter)
    compared_with_source: bool = False

    @property
    def ok(self):
        return not self.errors

    def err(self, msg):
        self.errors.append(msg)

    def lines(self):
        L = [f"Level.dat checked        : {'yes' if self.stats['level_dat'] else 'NO'}",
             f"Region files checked     : {self.stats['regions']}",
             f"Chunks checked           : {self.stats['chunks']}",
             f"Entity UUIDs checked     : {self.stats['entity_uuids_checked']} "
             f"(invalid: {self.stats['uuid_problems']})"]
        if self.compared_with_source:
            L.append(f"Chunks compared w/ source: {self.stats['compared']} "
                     f"(identical: {self.stats['identical']})")
            if self.stats["source_failed"]:
                L.append(f"Source chunks that could not be decoded (absent from "
                         f"output by design): {self.stats['source_failed']}")
        else:
            L.append("Source comparison        : not performed (no source selected)")
        for w in self.warnings[:20]:
            L.append("WARNING: " + w)
        if self.errors:
            L.append(f"RESULT: FAILED with {len(self.errors)} error(s)")
            for e in self.errors[:40]:
                L.append("  ERROR: " + e)
            if len(self.errors) > 40:
                L.append(f"  ... {len(self.errors) - 40} more (see the log)")
        else:
            L.append("RESULT: OK - no structural problems found"
                     + (" and output matches the source" if self.compared_with_source else ""))
        return L


def _unpack_nibbles(b):
    out = bytearray(len(b) * 2)
    out[0::2] = b.translate(_LOW)
    out[1::2] = b.translate(_HIGH)
    return out


def _java_to_console(sections):
    arrs = {k: bytearray(65536) for k in ("Blocks", "Data", "SkyLight", "BlockLight")}
    arrs["SkyLight"][:] = b"\x0f" * 65536
    for sec in sections:
        base = int(sec["Y"]) * 16
        for key, arr in arrs.items():
            raw = bytes(sec[key])
            vals = raw if key == "Blocks" else _unpack_nibbles(raw)
            for i in range(16):
                layer = vals[i * 256:(i + 1) * 256]
                out = bytearray(256)
                for z in range(16):
                    out[z::16] = layer[z * 16:(z + 1) * 16]
                arr[base + i::256] = out
    return arrs


def _check_chunk(nbt_bytes, rx, rz, slot, rep, where, profile):
    try:
        _n, root = load_nbt(nbt_bytes)
    except NbtError as exc:
        rep.err(f"{where}: chunk NBT unreadable: {exc}")
        return None
    level = root.get("Level")
    if not isinstance(level, dict):
        rep.err(f"{where}: no Level compound")
        return None
    ex, ez = rx * 32 + slot % 32, rz * 32 + slot // 32
    if (level.get("xPos"), level.get("zPos")) != (ex, ez):
        rep.err(f"{where}: xPos/zPos {level.get('xPos')},{level.get('zPos')} do not match slot ({ex},{ez})")
    hm = level.get("HeightMap")
    if not isinstance(hm, list) or len(hm) != 256 or not all(0 <= v <= 256 for v in hm):
        rep.err(f"{where}: HeightMap is not 256 ints in 0..256")
    bio = level.get("Biomes")
    if bio is None or len(bio) != 256:
        rep.err(f"{where}: Biomes is not 256 bytes")
    for k in ("Entities", "TileEntities"):
        if not isinstance(level.get(k), list):
            rep.err(f"{where}: {k} list missing")
    secs = level.get("Sections")
    if not isinstance(secs, list):
        rep.err(f"{where}: Sections list missing")
        return level
    seen = set()
    for s in secs:
        y = s.get("Y")
        if y is None or not 0 <= int(y) <= 15 or int(y) in seen:
            rep.err(f"{where}: bad or duplicate section Y={y}")
            continue
        seen.add(int(y))
        if len(s.get("Blocks", b"")) != 4096:
            rep.err(f"{where}: section {y} Blocks is not 4096 bytes")
        for k in ("Data", "SkyLight", "BlockLight"):
            if len(s.get(k, b"")) != 2048:
                rep.err(f"{where}: section {y} {k} is not 2048 bytes")
        bad = set(bytes(s.get("Blocks", b""))) & profile.missing_ids
        if bad:
            rep.err(f"{where}: section {y} uses block id(s) {sorted(bad)} unknown to {profile.name}")
    for what in ("Entities", "TileEntities"):
        for prob in find_uuid_problems(level.get(what, []), what):
            rep.stats["uuid_problems"] += 1
            rep.err(f"{where}: invalid UUID data: {prob}")
    for t in level.get("TileEntities", []):
        try:
            if (int(t["x"]) >> 4, int(t["z"]) >> 4) != (ex, ez):
                rep.err(f"{where}: tile entity {t.get('id')} outside its chunk")
        except (KeyError, TypeError, ValueError):
            rep.err(f"{where}: tile entity without integer x/z")
    return level


def _check_region_file(path, dim, rep, profile, loaded):
    m = _MCA.match(path.name)
    rx, rz = int(m.group(1)), int(m.group(2))
    label = f"{DIMENSIONS[dim].label} {path.name}"
    data = path.read_bytes()
    rep.stats["regions"] += 1
    if len(data) < 2 * SECTOR or len(data) % SECTOR:
        rep.err(f"{label}: size {len(data)} is not a multiple of 4096 (or too small)")
        return
    used = {}
    for slot in range(1024):
        loc = struct.unpack_from(">I", data, slot * 4)[0]
        if not loc:
            continue
        sector, count = loc >> 8, loc & 0xFF
        where = f"{label} slot {slot}"
        if sector < 2 or count == 0 or (sector + count) * SECTOR > len(data):
            rep.err(f"{where}: location {sector}+{count} outside the file")
            continue
        for s in range(sector, sector + count):
            if s in used:
                rep.err(f"{where}: sector {s} overlaps slot {used[s]}")
            used[s] = slot
        length, comp = struct.unpack_from(">IB", data, sector * SECTOR)
        if comp not in (1, 2) or length < 2 or length + 4 > count * SECTOR:
            rep.err(f"{where}: bad length/compression ({length}, {comp})")
            continue
        body = data[sector * SECTOR + 5:sector * SECTOR + 4 + length]
        try:
            nbt = zlib.decompress(body) if comp == 2 else __import__("gzip").decompress(body)
        except Exception as exc:
            rep.err(f"{where}: decompression failed: {exc}")
            continue
        rep.stats["chunks"] += 1
        level = _check_chunk(nbt, rx, rz, slot, rep, where, profile)
        if level is not None:
            loaded[(dim, rx * 32 + slot % 32, rz * 32 + slot // 32)] = level


def verify_world(out_dir, target, save=None, progress=None):
    rep = VerifyReport()
    profile = TARGETS[target]
    out = Path(out_dir)
    if not out.is_dir():
        rep.err(f"output directory does not exist: {out}")
        return rep

    lvl = out / "level.dat"
    if not lvl.exists():
        rep.err("level.dat is missing (the conversion did not finish)")
    else:
        try:
            raw = lvl.read_bytes()
            if raw[:2] != b"\x1f\x8b":
                rep.err("level.dat is not gzip-compressed (Java requires gzip)")
            _n, root = load_nbt(raw)
            data = root.get("Data")
            if not isinstance(data, dict):
                rep.err("level.dat has no Data compound")
            else:
                if int(data.get("version", 0)) != 19133:
                    rep.err("level.dat 'version' is not 19133 (Anvil)")
                for k in ("LevelName", "RandomSeed", "SpawnX", "SpawnY", "SpawnZ"):
                    if k not in data:
                        rep.err(f"level.dat is missing '{k}'")
            rep.stats["level_dat"] = 1
        except NbtError as exc:
            rep.err(f"level.dat unreadable: {exc}")

    loaded = {}
    found_any = False
    for dim, d in DIMENSIONS.items():
        rdir = out / d.region_dir
        if not rdir.is_dir():
            continue
        for p in sorted(rdir.iterdir()):
            if p.suffix == ".tmp":
                rep.err(f"leftover temporary file {p.name} (interrupted write)")
            elif _MCA.match(p.name):
                found_any = True
                _check_region_file(p, dim, rep, profile, loaded)
    if not found_any:
        rep.err("no .mca region files found")

    ent_ids, tile_ids = _ids_for(target)
    uuids, unknown_e, unknown_t = {}, Counter(), Counter()
    for (dim, cx, cz), level in loaded.items():
        for e in level.get("Entities", []):
            if e.get("id") not in ent_ids:
                unknown_e[str(e.get("id"))] += 1
            if "UUIDMost" in e and "UUIDLeast" in e:
                uuids.setdefault((int(e["UUIDMost"]), int(e["UUIDLeast"])), []).append((dim, cx, cz))
        for t in level.get("TileEntities", []):
            if t.get("id") not in tile_ids:
                unknown_t[str(t.get("id"))] += 1
    rep.stats["entity_uuids_checked"] = len(uuids)
    dups = {k: v for k, v in uuids.items() if len(v) > 1}
    if dups:
        rep.warnings.append(f"NBT compat: {len(dups)} entity UUID(s) occur more than once in the "
                            "world; Java keeps only the first loaded entity of each")
    if unknown_e:
        rep.warnings.append(f"NBT compat: entity ids unknown to Java {target} (ignored by the game): "
                            + ", ".join(f"{k} x{v}" for k, v in unknown_e.items()))
    if unknown_t:
        rep.warnings.append(f"NBT compat: tile entity ids unknown to Java {target}: "
                            + ", ".join(f"{k} x{v}" for k, v in unknown_t.items()))

    if save is not None:
        rep.compared_with_source = True
        source_keys = set()
        for dim, rx, rz, slot, fmt, chunk, err in iter_source_chunks(save):
            if slot is None:
                continue
            cx, cz = rx * 32 + slot % 32, rz * 32 + slot // 32
            key = (dim, cx, cz)
            source_keys.add(key)
            if err:
                rep.stats["source_failed"] += 1
                if key in loaded:
                    rep.err(f"{DIMENSIONS[dim].label} chunk ({cx},{cz}) failed to decode "
                            "from the source but exists in the output (invented chunk)")
                continue
            out_level = loaded.get(key)
            if out_level is None:
                rep.err(f"{DIMENSIONS[dim].label} chunk ({cx},{cz}) decodes from the source "
                        "but is missing from the output")
                continue
            rep.stats["compared"] += 1
            exp = convert_blocks(chunk, profile)
            got = _java_to_console(out_level.get("Sections", []))
            data_ok = all(g == e for g, e, b in zip(got["Data"], exp.data, exp.blocks) if b)
            same = (got["Blocks"] == exp.blocks and data_ok
                    and got["SkyLight"] == chunk.sky_light
                    and got["BlockLight"] == chunk.block_light)
            if same:
                rep.stats["identical"] += 1
            else:
                what = [k for k, a in (("Blocks", exp.blocks), ("SkyLight", chunk.sky_light),
                                       ("BlockLight", chunk.block_light)) if got[k] != a]
                if not data_ok:
                    what.append("Data")
                rep.err(f"{DIMENSIONS[dim].label} chunk ({cx},{cz}) differs from the source in: "
                        + ", ".join(what))
            if progress:
                progress(rep.stats["compared"], len(loaded), "compare")
        for dim, cx, cz in loaded:
            if (dim, cx, cz) not in source_keys:
                rep.err(f"{DIMENSIONS[dim].label} chunk ({cx},{cz}) exists in the output "
                        "but has no counterpart in the source")
    return rep
