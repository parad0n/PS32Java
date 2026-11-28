import re
import struct
from dataclasses import dataclass, field

HEADER_SIZE = 12
ENTRY_SIZE = 144
MAX_ENTRIES = 100_000


class GameDataError(ValueError):
    pass


@dataclass
class FileEntry:
    index: int
    name: str
    length: int
    start: int
    last_modified: int
    valid: bool = True
    problem: str = ""


@dataclass
class RegionRef:
    entry: FileEntry
    dim: str
    rx: int
    rz: int


_REGION_RE = re.compile(r"^(DIM-1/?|DIM1/)?r\.(-?\d+)\.(-?\d+)\.mcr$", re.I)


def classify_region_name(name):
    m = _REGION_RE.match(name.replace("\\", "/"))
    if not m:
        return None
    dim = (m.group(1) or "").rstrip("/").upper()
    return dim, int(m.group(2)), int(m.group(3))


@dataclass
class GameData:
    data: bytes
    file_table_offset: int
    num_entries: int
    original_save_version: int
    save_version: int
    entries: list = field(default_factory=list)
    warnings: list = field(default_factory=list)

    def find(self, name):
        low = name.lower()
        for e in self.entries:
            if e.name.lower() == low:
                return e
        return None

    def read(self, entry):
        if not entry.valid:
            raise GameDataError(f"file '{entry.name}' is damaged: {entry.problem}")
        return self.data[entry.start:entry.start + entry.length]

    def regions(self):
        out = []
        for e in self.entries:
            c = classify_region_name(e.name)
            if c and e.length:
                out.append(RegionRef(e, *c))
        return out


def _plausible(data, endian):
    if len(data) < HEADER_SIZE:
        return False
    fto, ne = struct.unpack_from(endian + "II", data, 0)
    return (HEADER_SIZE <= fto <= len(data) and 0 < ne <= MAX_ENTRIES
            and fto + ne * ENTRY_SIZE <= len(data))


def parse_gamedata(data):
    data = bytes(data) if not isinstance(data, bytes) else data
    if len(data) < HEADER_SIZE:
        raise GameDataError("file is too small to be a 4J save container")
    if not _plausible(data, ">"):
        if _plausible(data, "<"):
            raise GameDataError(
                "container looks little-endian (Windows64/other LCE), "
                "not a PS3 big-endian GAMEDATA; this tool reads PS3 saves only")
        raise GameDataError(
            "header does not look like a 4J save container. The file may be "
            "encrypted (PS3 save data must be decrypted/exported first), "
            "truncated, or not a Minecraft LCE save")
    fto, ne = struct.unpack_from(">II", data, 0)
    orig_v, save_v = struct.unpack_from(">hh", data, 8)
    gd = GameData(data, fto, ne, orig_v, save_v)

    table_end = fto + ne * ENTRY_SIZE
    if table_end != len(data):
        gd.warnings.append(
            f"{len(data) - table_end} unexpected byte(s) after the file table")
    if not (1 <= save_v <= 20):
        gd.warnings.append(f"unusual save version {save_v}")

    for i in range(ne):
        base = fto + i * ENTRY_SIZE
        raw = data[base:base + ENTRY_SIZE]
        try:
            name = raw[:128].decode("utf-16-be").split("\x00", 1)[0]
        except UnicodeDecodeError:
            name = ""
        length, start = struct.unpack_from(">II", raw, 128)
        last_mod = struct.unpack_from(">q", raw, 136)[0]
        e = FileEntry(i, name, length, start, last_mod)
        if not name:
            e.valid, e.problem = False, "empty or undecodable file name"
        elif start < HEADER_SIZE or start + length > fto:
            e.valid = False
            e.problem = (f"data range {start}..{start + length} lies outside "
                         f"the body area (12..{fto})")
        gd.entries.append(e)
        if not e.valid:
            gd.warnings.append(f"entry #{i} '{name}': {e.problem}")
    return gd
