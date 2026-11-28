import os
import struct
import zipfile
from dataclasses import dataclass, field

from .gamedata import GameData, GameDataError, parse_gamedata

MAX_GAMEDATA_BYTES = 4 * 1024 ** 3
MAX_SEARCH_DEPTH = 3


class SaveStructureError(ValueError):
    pass


class AmbiguousSave(SaveStructureError):

    def __init__(self, candidates):
        super().__init__("multiple GAMEDATA files found: " + ", ".join(candidates))
        self.candidates = candidates


@dataclass
class Ps3Save:
    source: str
    kind: str
    gamedata_path: str
    gamedata: GameData
    sfo: dict = field(default_factory=dict)
    title: str = ""
    has_thumb: bool = False
    siblings: list = field(default_factory=list)
    warnings: list = field(default_factory=list)


def parse_param_sfo(data):
    if len(data) < 0x14 or data[:4] != b"\x00PSF":
        return {}
    try:
        _ver, key_tbl, data_tbl, n = struct.unpack_from("<IIII", data, 4)
        out = {}
        for i in range(n):
            e = 0x14 + i * 16
            if e + 16 > len(data):
                break
            key_off, fmt, dlen, _dmax, doff = struct.unpack_from("<HHIII", data, e)
            ka = key_tbl + key_off
            ke = data.index(b"\x00", ka)
            key = data[ka:ke].decode("utf-8", "replace")
            da = data_tbl + doff
            if fmt in (0x0004, 0x0204):
                out[key] = data[da:da + dlen].split(b"\x00", 1)[0].decode("utf-8", "replace")
            elif fmt == 0x0404:
                out[key] = struct.unpack_from("<I", data, da)[0]
        return out
    except (struct.error, ValueError):
        return {}


def _is_gamedata(name):
    return os.path.basename(name.replace("\\", "/")).lower() == "gamedata"


def find_candidates(path):
    path = os.path.abspath(os.path.expanduser(path.strip().strip('"')))
    if os.path.isfile(path):
        if zipfile.is_zipfile(path):
            with zipfile.ZipFile(path) as zf:
                return [i.filename for i in zf.infolist()
                        if not i.is_dir() and _is_gamedata(i.filename)]
        return [path]
    if os.path.isdir(path):
        found = []
        base_depth = path.rstrip(os.sep).count(os.sep)
        for root, dirs, files in os.walk(path):
            if root.count(os.sep) - base_depth >= MAX_SEARCH_DEPTH:
                dirs[:] = []
            for f in files:
                if f.lower() == "gamedata":
                    found.append(os.path.join(root, f))
        return sorted(found)
    raise SaveStructureError(f"path does not exist: {path}")


def load_ps3_save(path, candidate=None):
    path = os.path.abspath(os.path.expanduser(path.strip().strip('"')))
    if not os.path.exists(path):
        raise SaveStructureError(f"path does not exist: {path}")
    cands = find_candidates(path)
    if not cands:
        raise SaveStructureError(
            "no GAMEDATA file found. Select the PS3 save folder (the one that "
            "contains GAMEDATA, PARAM.SFO, THUMB) or a ZIP of it")
    if candidate is None:
        if len(cands) > 1:
            raise AmbiguousSave(cands)
        candidate = cands[0]
    elif candidate not in cands:
        raise SaveStructureError(f"'{candidate}' is not among the GAMEDATA files found")

    sfo_data = b""
    siblings = []
    if os.path.isfile(path) and zipfile.is_zipfile(path):
        kind = "zip"
        with zipfile.ZipFile(path) as zf:
            info = zf.getinfo(candidate)
            if info.file_size > MAX_GAMEDATA_BYTES:
                raise SaveStructureError("GAMEDATA inside the ZIP is unreasonably large")
            raw = zf.read(info)
            parent = candidate.rsplit("/", 1)[0] + "/" if "/" in candidate else ""
            for i in zf.infolist():
                if i.is_dir() or not i.filename.startswith(parent):
                    continue
                rel = i.filename[len(parent):]
                if "/" in rel:
                    continue
                siblings.append(rel)
                if rel.upper() == "PARAM.SFO":
                    sfo_data = zf.read(i)
    else:
        kind = "file" if os.path.isfile(path) else "folder"
        if os.path.getsize(candidate) > MAX_GAMEDATA_BYTES:
            raise SaveStructureError("GAMEDATA is unreasonably large")
        with open(candidate, "rb") as f:
            raw = f.read()
        folder = os.path.dirname(candidate)
        siblings = sorted(os.listdir(folder))
        for name in siblings:
            if name.upper() == "PARAM.SFO":
                with open(os.path.join(folder, name), "rb") as f:
                    sfo_data = f.read()

    gd = parse_gamedata(raw)
    sfo = parse_param_sfo(sfo_data) if sfo_data else {}
    save = Ps3Save(source=path, kind=kind, gamedata_path=candidate, gamedata=gd,
                   sfo=sfo, title=str(sfo.get("SUB_TITLE") or ""),
                   has_thumb=any(s.upper() == "THUMB" for s in siblings),
                   siblings=siblings, warnings=list(gd.warnings))
    if not sfo_data:
        save.warnings.append("PARAM.SFO not found; world name will come from the folder name")
    return save
