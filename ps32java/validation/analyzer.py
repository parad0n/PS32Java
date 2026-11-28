from collections import Counter
from dataclasses import dataclass, field

from ..chunks import ChunkDecodeError, UnsupportedChunkFormat
from ..chunks.decoder import (decode_chunk, identify_payload,
                              inflate_ps3_payload, iter_region_chunks)
from ..conversion.dimensions import DIMENSIONS, read_level_info, region_chunk_coords

MAX_ERRORS = 500


def iter_source_chunks(save, decode=True):
    gd = save.gamedata
    regions = sorted(gd.regions(), key=lambda r: (list(DIMENSIONS).index(r.dim), r.rz, r.rx))
    for ref in regions:
        if not ref.entry.valid:
            yield ref.dim, ref.rx, ref.rz, None, "?", None, f"region entry damaged: {ref.entry.problem}"
            continue
        try:
            items = list(iter_region_chunks(gd.read(ref.entry)))
        except ChunkDecodeError as exc:
            yield ref.dim, ref.rx, ref.rz, None, "?", None, str(exc)
            continue
        for slot, rc, err in items:
            if err:
                yield ref.dim, ref.rx, ref.rz, slot, "?", None, err
                continue
            fmt = "?"
            try:
                raw = inflate_ps3_payload(rc)
                fmt, _ = identify_payload(raw)
                chunk = decode_chunk(raw) if decode else None
                if chunk is not None:
                    ecx, ecz = region_chunk_coords(ref.rx, ref.rz, slot)
                    if (chunk.x, chunk.z) != (ecx, ecz):
                        raise ChunkDecodeError(
                            f"chunk header says ({chunk.x},{chunk.z}) but its slot is ({ecx},{ecz})")
                yield ref.dim, ref.rx, ref.rz, slot, fmt, chunk, None
            except ChunkDecodeError as exc:
                yield ref.dim, ref.rx, ref.rz, slot, fmt, None, str(exc)


@dataclass
class AnalysisReport:
    source: str = ""
    kind: str = ""
    gamedata_path: str = ""
    title: str = ""
    size: int = 0
    num_entries: int = 0
    original_save_version: int = 0
    save_version: int = 0
    files: Counter = field(default_factory=Counter)
    per_dim: dict = field(default_factory=dict)
    formats: dict = field(default_factory=dict)
    errors: list = field(default_factory=list)
    errors_total: int = 0
    unsupported: Counter = field(default_factory=Counter)
    level_info: dict = field(default_factory=dict)
    warnings: list = field(default_factory=list)

    @property
    def chunks(self):
        return sum(d["chunks"] for d in self.per_dim.values())

    @property
    def ok(self):
        return sum(d["ok"] for d in self.per_dim.values())

    def format_totals(self):
        t = Counter()
        for c in self.formats.values():
            t.update(c)
        return t

    def lines(self):
        L = []
        L.append(f"Source          : {self.source} ({self.kind})")
        L.append(f"GAMEDATA        : {self.gamedata_path} ({self.size:,} bytes)")
        if self.title:
            L.append(f"World name      : {self.title}")
        L.append(f"Container       : {self.num_entries} file(s), save version "
                 f"{self.save_version} (original {self.original_save_version})")
        if self.level_info:
            bits = [f"{k}={self.level_info[k]}" for k in
                    ("RandomSeed", "SpawnX", "SpawnY", "SpawnZ", "XZSize", "HellScale")
                    if k in self.level_info]
            L.append("level.dat       : " + ", ".join(bits))
        for dim, label in ((k, v.label) for k, v in DIMENSIONS.items()):
            d = self.per_dim.get(dim)
            if not d:
                continue
            L.append(f"{label:<15} : {d['regions']} region(s), {d['chunks']} chunk(s) found, "
                     f"{d['ok']} decodable, {d['failed']} failed")
            for fmt, n in sorted(self.formats.get(dim, {}).items()):
                L.append(f"    format {fmt}: {n}")
        other = {k: v for k, v in self.files.items()}
        if other:
            L.append("Other files     : " + ", ".join(f"{k} x{v}" for k, v in sorted(other.items())))
        L.append(f"TOTAL chunks    : {self.chunks} found, {self.ok} decodable, "
                 f"{self.chunks - self.ok} failed")
        if self.unsupported:
            L.append("Unsupported formats (will be skipped, not converted):")
            for k, v in self.unsupported.items():
                L.append(f"    {v} x {k}")
        if self.errors_total:
            L.append(f"Decode errors   : {self.errors_total}"
                     + (f" (first {len(self.errors)} shown)" if self.errors_total > len(self.errors) else ""))
            for e in self.errors[:20]:
                L.append("    " + e)
        for w in self.warnings:
            L.append("WARNING: " + w)
        return L


def analyze_save(save, progress=None, decode=True):
    gd = save.gamedata
    rep = AnalysisReport(source=save.source, kind=save.kind,
                         gamedata_path=save.gamedata_path, title=save.title,
                         size=len(gd.data), num_entries=gd.num_entries,
                         original_save_version=gd.original_save_version,
                         save_version=gd.save_version,
                         warnings=list(save.warnings))
    region_ents = set()
    for ref in gd.regions():
        region_ents.add(id(ref.entry))
        d = rep.per_dim.setdefault(ref.dim, Counter())
        d["regions"] += 1
    for e in gd.entries:
        if id(e) in region_ents or e.name.lower() == "level.dat":
            continue
        n = e.name.replace("\\", "/")
        rep.files[n.split("/")[0] if "/" in n else n] += 1
    entry = gd.find("level.dat")
    if entry and entry.valid:
        rep.level_info, w = read_level_info(gd.read(entry))
        rep.warnings += w
    else:
        rep.warnings.append("level.dat missing from the save")

    total = 0
    if progress:
        from ..conversion.java_writer import _region_total
        total = sum(_region_total(gd.read(r.entry)) for r in gd.regions() if r.entry.valid)
    done = 0
    for dim, rx, rz, slot, fmt, chunk, err in iter_source_chunks(save, decode=decode):
        d = rep.per_dim.setdefault(dim, Counter())
        if slot is None:
            rep.errors_total += 1
            if len(rep.errors) < MAX_ERRORS:
                rep.errors.append(f"{DIMENSIONS[dim].label} r.{rx}.{rz}: {err}")
            continue
        d["chunks"] += 1
        done += 1
        if fmt != "?":
            rep.formats.setdefault(dim, Counter())[fmt] += 1
        if err:
            d["failed"] += 1
            rep.errors_total += 1
            if "not supported" in err or "unrecognised" in err:
                rep.unsupported[err.split(" is not supported")[0][:80] if "not supported" in err else err] += 1
            if len(rep.errors) < MAX_ERRORS:
                cx, cz = region_chunk_coords(rx, rz, slot)
                rep.errors.append(f"{DIMENSIONS[dim].label} chunk ({cx},{cz}): {err}")
        else:
            d["ok"] += 1
        if progress:
            progress(done, total, DIMENSIONS[dim].label)
    return rep
