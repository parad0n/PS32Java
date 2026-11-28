import hashlib
import json
import os
import struct
import time
import zlib
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from ..chunks import ChunkDecodeError
from ..chunks.decoder import (identify_payload, inflate_ps3_payload,
                              iter_region_chunks, decode_chunk)
from ..nbt import (Byte, ByteArray, Compound, Int, IntArray, List, Long,
                   TAG_COMPOUND)
from ..nbt.writer import write_gzip, write_nbt
from .blocks import DEFAULT_TARGET, TARGETS, compute_height_map, convert_blocks
from .dimensions import DIMENSIONS, read_level_info, region_chunk_coords
from .entities import (NbtCompatibilityError, as_compound_list, convert_entities,
                       find_uuid_problems)

TOOL_VERSION = "0.1.1"
STATE_FILE = "ps32java_state.json"
REPORT_FILE = "ps32java_report.json"
SECTOR = 4096
JAVA_ANVIL_VERSION = 19133
MAX_RECORDED = 300


class ConversionError(RuntimeError):
    pass


class OutputDirectoryError(ConversionError):
    pass


def _transpose_layer(layer):
    out = bytearray(256)
    for z in range(16):
        out[z * 16:z * 16 + 16] = layer[z::16]
    return out


def _pack_nibbles(values):
    return bytes(lo | (hi << 4) for lo, hi in zip(values[0::2], values[1::2]))


def _build_sections(blocks, data, sky, light):
    sections = []
    for sy in range(16):
        base = sy * 16
        b, d, s, l = bytearray(), bytearray(), bytearray(), bytearray()
        for i in range(16):
            y = base + i
            b += _transpose_layer(blocks[y::256])
            d += _transpose_layer(data[y::256])
            s += _transpose_layer(sky[y::256])
            l += _transpose_layer(light[y::256])
        if not any(b) and s.count(15) == 4096 and not any(l):
            continue
        sections.append(Compound(
            Y=Byte(sy), Blocks=ByteArray(b), Data=ByteArray(_pack_nibbles(d)),
            SkyLight=ByteArray(_pack_nibbles(s)),
            BlockLight=ByteArray(_pack_nibbles(l))))
    return sections


def build_java_chunk(chunk, blocks, data, entities, tiles, ticks):
    level = Compound()
    level["xPos"] = Int(chunk.x)
    level["zPos"] = Int(chunk.z)
    level["LastUpdate"] = Long(chunk.last_update)
    level["InhabitedTime"] = Long(chunk.inhabited_time)
    populated = 1 if chunk.terrain_populated is None else (1 if chunk.terrain_populated else 0)
    level["TerrainPopulated"] = Byte(populated)
    level["LightPopulated"] = Byte(1)
    level["HeightMap"] = IntArray(compute_height_map(blocks))
    level["Biomes"] = ByteArray(chunk.biomes if chunk.biomes else b"\xff" * 256)
    level["Sections"] = List(_build_sections(blocks, data, chunk.sky_light,
                                             chunk.block_light), elem_type=TAG_COMPOUND)
    level["Entities"] = as_compound_list(entities)
    level["TileEntities"] = as_compound_list(tiles)
    problems = find_uuid_problems(level["Entities"], "Entities") \
        + find_uuid_problems(level["TileEntities"], "TileEntities")
    if problems:
        raise NbtCompatibilityError(
            f"refusing to save chunk ({chunk.x},{chunk.z}): {problems[0]}")
    if ticks:
        level["TileTicks"] = as_compound_list(ticks)
    return write_nbt(Compound(Level=level), "")


class AnvilRegionWriter:

    def __init__(self):
        self.chunks = {}

    def add(self, local_x, local_z, nbt_bytes):
        self.chunks[(local_x & 31, local_z & 31)] = nbt_bytes

    def to_bytes(self):
        header = bytearray(SECTOR)
        times = bytearray(SECTOR)
        body = bytearray()
        nxt = 2
        now = int(time.time())
        for (lx, lz), nbt in sorted(self.chunks.items(), key=lambda kv: (kv[0][1], kv[0][0])):
            comp = zlib.compress(nbt, 6)
            frame = struct.pack(">IB", len(comp) + 1, 2) + comp
            frame += b"\x00" * ((-len(frame)) % SECTOR)
            count = len(frame) // SECTOR
            if count > 255:
                raise ConversionError(
                    f"chunk {lx},{lz} needs {count} sectors; Anvil allows 255")
            slot = (lx + lz * 32) * 4
            struct.pack_into(">I", header, slot, (nxt << 8) | count)
            struct.pack_into(">I", times, slot, now)
            body += frame
            nxt += count
        return bytes(header + times + body)


def build_level_dat(info, world_name):
    def num(key, default, cls):
        try:
            return cls(int(info.get(key, default)))
        except (TypeError, ValueError):
            return cls(default)

    data = Compound(
        version=Int(JAVA_ANVIL_VERSION),
        initialized=Byte(1),
        LevelName=world_name,
        RandomSeed=num("RandomSeed", 0, Long),
        SpawnX=num("SpawnX", 0, Int), SpawnY=num("SpawnY", 64, Int),
        SpawnZ=num("SpawnZ", 0, Int),
        Time=num("Time", 0, Long), DayTime=num("DayTime", 0, Long),
        LastPlayed=Long(int(time.time() * 1000)), SizeOnDisk=Long(0),
        GameType=num("GameType", 0, Int), MapFeatures=num("MapFeatures", 1, Byte),
        hardcore=num("hardcore", 0, Byte), allowCommands=num("allowCommands", 0, Byte),
        raining=num("raining", 0, Byte), thundering=num("thundering", 0, Byte),
        rainTime=num("rainTime", 0, Int), thunderTime=num("thunderTime", 0, Int),
        generatorName=str(info.get("generatorName") or "default"),
        generatorVersion=Int(1),
        generatorOptions=str(info.get("generatorOptions") or ""),
    )
    return write_gzip(Compound(Data=data), "")


def _counter(d):
    return Counter({k: int(v) for k, v in (d or {}).items()})


@dataclass
class RegionResult:
    key: str
    dim: str = ""
    found: int = 0
    converted: int = 0
    skipped: int = 0
    formats: Counter = field(default_factory=Counter)
    errors: list = field(default_factory=list)
    errors_total: int = 0
    data_loss: list = field(default_factory=list)
    data_loss_total: int = 0
    notes: Counter = field(default_factory=Counter)
    blocks_replaced: Counter = field(default_factory=Counter)
    entity_counts: Counter = field(default_factory=Counter)
    entity_notes: Counter = field(default_factory=Counter)
    unknown_entities: Counter = field(default_factory=Counter)
    unknown_tiles: Counter = field(default_factory=Counter)
    size: int = 0

    def add_error(self, msg, **ctx):
        self.errors_total += 1
        if len(self.errors) < MAX_RECORDED:
            self.errors.append(dict(ctx, message=msg))

    def add_loss(self, msg):
        self.data_loss_total += 1
        if len(self.data_loss) < MAX_RECORDED:
            self.data_loss.append(msg)

    def to_dict(self):
        d = dict(self.__dict__)
        for k in ("formats", "notes", "blocks_replaced", "entity_counts",
                  "entity_notes", "unknown_entities", "unknown_tiles"):
            d[k] = dict(d[k])
        return d

    @classmethod
    def from_dict(cls, d):
        r = cls(d["key"])
        for k, v in d.items():
            if k in ("formats", "notes", "blocks_replaced", "entity_counts",
                     "entity_notes", "unknown_entities", "unknown_tiles"):
                v = _counter(v)
            setattr(r, k, v)
        return r


@dataclass
class ConversionReport:
    source: str = ""
    out_dir: str = ""
    target: str = ""
    world_name: str = ""
    save_version: int = 0
    started: float = 0.0
    finished: float = 0.0
    complete: bool = False
    regions_written: int = 0
    regions_resumed: int = 0
    results: list = field(default_factory=list)
    not_converted_files: dict = field(default_factory=dict)
    notes: list = field(default_factory=list)

    def _sum(self, attr):
        total = Counter()
        for r in self.results:
            total.update(getattr(r, attr))
        return total

    @property
    def found(self):
        return sum(r.found for r in self.results)

    @property
    def converted(self):
        return sum(r.converted for r in self.results)

    @property
    def skipped(self):
        return sum(r.skipped for r in self.results)

    @property
    def formats(self):
        return self._sum("formats")

    @property
    def blocks_replaced(self):
        return self._sum("blocks_replaced")

    @property
    def errors(self):
        return [dict(e, dim=r.dim, region=r.key) for r in self.results for e in r.errors]

    @property
    def data_loss(self):
        return [m for r in self.results for m in r.data_loss]

    @property
    def data_loss_total(self):
        return sum(r.data_loss_total for r in self.results)

    def per_dimension(self):
        out = {}
        for r in self.results:
            d = out.setdefault(r.dim, Counter())
            d["found"] += r.found
            d["converted"] += r.converted
            d["skipped"] += r.skipped
            d["regions"] += 1 if r.converted else 0
        return out

    def to_dict(self):
        return {
            "tool_version": TOOL_VERSION, "source": self.source,
            "out_dir": self.out_dir, "target": self.target,
            "world_name": self.world_name, "save_version": self.save_version,
            "complete": self.complete, "started": self.started,
            "finished": self.finished, "chunks_found": self.found,
            "chunks_converted": self.converted, "chunks_skipped": self.skipped,
            "regions_written": self.regions_written,
            "regions_resumed": self.regions_resumed,
            "formats": dict(self.formats),
            "blocks_replaced_with_air": {str(k): v for k, v in self.blocks_replaced.items()},
            "not_converted_files": self.not_converted_files,
            "notes": self.notes,
            "unknown_entity_ids": dict(self._sum("unknown_entities")),
            "unknown_tile_entity_ids": dict(self._sum("unknown_tiles")),
            "entity_counts": dict(self._sum("entity_counts")),
            "entity_notes": dict(self._sum("entity_notes")),
            "regions": [r.to_dict() for r in self.results],
        }


def _atomic_write(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def fingerprint(gamedata_bytes):
    return hashlib.sha256(gamedata_bytes).hexdigest()


def check_output_dir(save, out_dir):
    out = Path(out_dir).resolve()
    src = Path(save.source).resolve()
    gd = src if save.kind == "zip" else Path(save.gamedata_path).resolve()
    if out == src or out == gd:
        raise OutputDirectoryError("output directory must differ from the source")
    if src.is_dir() and (out == src or src in out.parents):
        raise OutputDirectoryError("output directory must not be inside the source save")
    if out in gd.parents:
        raise OutputDirectoryError(
            "output directory contains the source save; choose a separate folder")
    return out


def prepare_output(out, fp, target):
    state_path = out / STATE_FILE
    if out.exists():
        if not out.is_dir():
            raise OutputDirectoryError(f"{out} exists and is not a directory")
        if state_path.exists():
            try:
                state = json.loads(state_path.read_text("utf-8"))
            except (OSError, ValueError):
                raise OutputDirectoryError(
                    f"{state_path} is unreadable; use an empty output directory")
            if state.get("fingerprint") != fp or state.get("target") != target:
                raise OutputDirectoryError(
                    "this output directory holds a conversion of a different "
                    "save or Java target; choose an empty directory "
                    "(existing files are never deleted)")
            if state.get("tool_version") != TOOL_VERSION:
                state["regions"] = {}
                state["tool_version"] = TOOL_VERSION
            return state
        if any(out.iterdir()):
            raise OutputDirectoryError(
                f"{out} is not empty and was not created by this tool; "
                "choose an empty or new directory (nothing is overwritten)")
    out.mkdir(parents=True, exist_ok=True)
    return {"fingerprint": fp, "target": target, "tool_version": TOOL_VERSION,
            "regions": {}}


def _region_total(blob):
    if len(blob) < SECTOR:
        return 0
    return sum(1 for s in range(1024) if struct.unpack_from(">I", blob, s * 4)[0])


def convert_region(gd, ref, profile, log, on_chunk=None, seen_uuids=None):
    dim = DIMENSIONS.get(ref.dim)
    key = f"{dim.region_dir}/r.{ref.rx}.{ref.rz}.mca"
    res = RegionResult(key=key, dim=ref.dim)
    tag = f"{dim.label} r.{ref.rx}.{ref.rz}"
    blob = gd.read(ref.entry)
    writer = AnvilRegionWriter()
    try:
        chunks = list(iter_region_chunks(blob))
    except ChunkDecodeError as exc:
        res.add_error(str(exc), slot=None)
        log.error("%s: %s", tag, exc)
        return res, None

    for slot, rc, err in chunks:
        res.found += 1
        ecx, ecz = region_chunk_coords(ref.rx, ref.rz, slot)
        try:
            if err:
                raise ChunkDecodeError(err)
            raw = inflate_ps3_payload(rc)
            fmt, _ver = identify_payload(raw)
            res.formats[fmt] += 1
            chunk = decode_chunk(raw)
            if (chunk.x, chunk.z) != (ecx, ecz):
                raise ChunkDecodeError(
                    f"chunk header says ({chunk.x},{chunk.z}) but its slot is "
                    f"({ecx},{ecz})")
            for w in rc.warnings:
                res.notes[w] += 1
            conv = convert_blocks(chunk, profile)
            ents, tiles, ticks, erep, ewarn = convert_entities(chunk, conv.blocks, profile.name, seen_uuids)
            for w in list(chunk.warnings) + ewarn:
                if w.startswith("DATA LOSS"):
                    res.add_loss(f"{tag} chunk ({ecx},{ecz}): {w}")
                    log.warning("%s chunk (%d,%d): %s", tag, ecx, ecz, w)
                else:
                    res.notes[w] += 1
            if conv.replaced:
                res.blocks_replaced.update(conv.replaced)
                log.warning("%s chunk (%d,%d): %d block(s) with ids unknown to %s replaced by air: %s",
                            tag, ecx, ecz, sum(conv.replaced.values()), profile.name,
                            dict(conv.replaced))
            res.entity_counts.update(erep.counts)
            res.entity_notes.update(erep.notes)
            res.unknown_entities.update(erep.unknown_entities)
            res.unknown_tiles.update(erep.unknown_tiles)
            writer.add(ecx, ecz, build_java_chunk(chunk, conv.blocks, conv.data,
                                                  ents, tiles, ticks))
            res.converted += 1
        except ChunkDecodeError as exc:
            res.skipped += 1
            res.add_error(str(exc), slot=slot, chunk=[ecx, ecz])
            log.error("%s chunk (%d,%d) SKIPPED: %s", tag, ecx, ecz, exc)
        except Exception as exc:
            res.skipped += 1
            res.add_error(f"unexpected {type(exc).__name__}: {exc}", slot=slot, chunk=[ecx, ecz])
            log.exception("%s chunk (%d,%d) SKIPPED (unexpected error)", tag, ecx, ecz)
        if on_chunk:
            on_chunk(tag)

    if not writer.chunks:
        return res, None
    data = writer.to_bytes()
    res.size = len(data)
    return res, data


def convert_world(save, out_dir, target=DEFAULT_TARGET, progress=None, log=None,
                  world_name=None):
    import logging
    log = log or logging.getLogger("ps32java")
    if target not in TARGETS:
        raise ConversionError(f"unsupported Java target '{target}'; choose one of "
                              f"{', '.join(TARGETS)} (1.13+ flattening is not supported)")
    profile = TARGETS[target]
    gd = save.gamedata
    out = check_output_dir(save, out_dir)
    fp = fingerprint(gd.data)
    state = prepare_output(out, fp, target)
    name = world_name or save.title or Path(save.source).stem or "Converted PS3 World"

    report = ConversionReport(source=save.source, out_dir=str(out), target=target,
                              world_name=name, save_version=gd.save_version,
                              started=time.time())
    log.info("Converting %s -> %s (target Java %s)", save.source, out, target)
    log.info("Container: %d file(s), save version %d (original %d)",
             gd.num_entries, gd.save_version, gd.original_save_version)

    stale = out / "level.dat"
    if stale.exists():
        stale.unlink()

    regions = sorted(gd.regions(), key=lambda r: (list(DIMENSIONS).index(r.dim), r.rz, r.rx))
    if not regions:
        raise ConversionError("the save contains no region files")
    totals = {id(r): _region_total(gd.read(r.entry)) if r.entry.valid else 0 for r in regions}
    grand = sum(totals.values())
    done = 0
    seen_uuids = set()

    def tick(tag):
        nonlocal done
        done += 1
        if progress:
            progress(done, grand, tag)

    for ref in regions:
        dim = DIMENSIONS[ref.dim]
        key = f"{dim.region_dir}/r.{ref.rx}.{ref.rz}.mca"
        target_path = out / key
        prev = state["regions"].get(key)
        if prev and target_path.exists() and target_path.stat().st_size == prev.get("size", -1):
            res = RegionResult.from_dict(prev)
            report.results.append(res)
            report.regions_resumed += 1
            done += totals[id(ref)]
            log.info("%s: already converted in an earlier run, kept", key)
            if progress:
                progress(done, grand, key)
            continue
        if not ref.entry.valid:
            res = RegionResult(key=key, dim=ref.dim)
            res.add_error(f"region file entry is damaged: {ref.entry.problem}")
            log.error("%s: %s", key, ref.entry.problem)
            report.results.append(res)
            continue
        res, data = convert_region(gd, ref, profile, log, on_chunk=tick, seen_uuids=seen_uuids)
        if data is not None:
            _atomic_write(target_path, data)
            report.regions_written += 1
            state["regions"][key] = res.to_dict()
            _atomic_write(out / STATE_FILE, json.dumps(state).encode("utf-8"))
        log.info("%s: %d/%d chunk(s) converted, %d skipped", key, res.converted,
                 res.found, res.skipped)
        report.results.append(res)

    skipped_files = Counter()
    for e in gd.entries:
        n = e.name.replace("\\", "/")
        if e.name.lower() == "level.dat" or any(r.entry is e for r in regions):
            continue
        skipped_files[n.split("/")[0] if "/" in n else n] += 1
    report.not_converted_files = dict(skipped_files)
    if skipped_files:
        log.warning("Not converted (outside this tool's scope): %s", dict(skipped_files))

    if report.converted == 0:
        report.finished = time.time()
        raise ConversionError(
            "no chunk could be converted; level.dat was not written "
            f"({report.skipped} chunk(s) skipped - see the log)")

    entry = gd.find("level.dat")
    info, warns = read_level_info(gd.read(entry) if entry and entry.valid else b"")
    for w in warns:
        report.notes.append(w)
        log.warning(w)
    _atomic_write(out / "level.dat", build_level_dat(info, name))

    report.complete = report.skipped == 0 and not any(not r.converted and r.errors_total for r in report.results)
    report.finished = time.time()
    _atomic_write(out / REPORT_FILE,
                  json.dumps(report.to_dict(), indent=1, ensure_ascii=False).encode("utf-8"))
    log.info("Done: %d/%d chunks converted, %d skipped, %d region file(s) written, "
             "%d resumed", report.converted, report.found, report.skipped,
             report.regions_written, report.regions_resumed)
    return report
