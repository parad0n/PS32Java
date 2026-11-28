from dataclasses import dataclass

from ..nbt.reader import NbtError, load_nbt


@dataclass(frozen=True)
class Dimension:
    key: str
    label: str
    java_dir: str

    @property
    def region_dir(self):
        return f"{self.java_dir}/region" if self.java_dir else "region"


DIMENSIONS = {
    "": Dimension("", "Overworld", ""),
    "DIM-1": Dimension("DIM-1", "Nether", "DIM-1"),
    "DIM1": Dimension("DIM1", "End", "DIM1"),
}


def region_chunk_coords(rx, rz, slot):
    return rx * 32 + slot % 32, rz * 32 + slot // 32


def read_level_info(level_dat_bytes):
    warnings = []
    if not level_dat_bytes:
        return {}, ["level.dat not present in the save; world will use defaults"]
    try:
        _n, root = load_nbt(level_dat_bytes)
    except NbtError as exc:
        return {}, [f"level.dat unreadable ({exc}); world will use defaults"]
    data = root.get("Data", root)
    info = {}
    for key in ("RandomSeed", "SpawnX", "SpawnY", "SpawnZ", "Time", "DayTime",
                "GameType", "MapFeatures", "hardcore", "raining", "thundering",
                "rainTime", "thunderTime", "allowCommands", "generatorName",
                "generatorOptions", "XZSize", "HellScale", "LevelName"):
        if key in data:
            info[key] = data[key]
    return info, warnings
