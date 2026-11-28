import hashlib
import re
import uuid
from collections import Counter

from ..nbt import Byte, Short, Long, Compound, List, TAG_COMPOUND

ENTITY_IDS_1_7 = frozenset("""
Item XPOrb LeashKnot Painting ItemFrame Arrow Snowball Fireball SmallFireball
ThrownEnderpearl EyeOfEnderSignal ThrownPotion ThrownExpBottle WitherSkull
PrimedTnt FallingSand FireworksRocketEntity Boat MinecartRideable MinecartChest
MinecartFurnace MinecartTNT MinecartHopper MinecartSpawner MinecartCommandBlock
Minecart Mob Monster Creeper Skeleton Spider Giant Zombie Slime Ghast PigZombie
Enderman CaveSpider Silverfish Blaze LavaSlime EnderDragon WitherBoss Bat Witch
Pig Sheep Cow Chicken Squid Wolf MushroomCow SnowMan Ozelot VillagerGolem
EntityHorse Villager EnderCrystal ThrownEgg
""".split())
ENTITY_IDS_1_8 = ENTITY_IDS_1_7 | {"ArmorStand", "Endermite", "Guardian", "Rabbit"}

TILE_IDS_1_7 = frozenset("""
Furnace Chest EnderChest RecordPlayer Trap Dropper Sign MobSpawner Control
Beacon Skull DLDetector Hopper Comparator FlowerPot Piston Music Cauldron
EnchantTable Airportal
""".split())
TILE_IDS_1_8 = TILE_IDS_1_7 | {"Banner"}

TILE_BLOCKS = {
    "Chest": {54, 146}, "Furnace": {61, 62}, "EnderChest": {130},
    "Sign": {63, 68}, "Trap": {23}, "Dropper": {158}, "Hopper": {154},
    "MobSpawner": {52}, "Beacon": {138}, "Cauldron": {117},
    "EnchantTable": {116}, "Music": {25}, "RecordPlayer": {84},
    "Skull": {144}, "Comparator": {149, 150}, "DLDetector": {151, 178},
    "FlowerPot": {140}, "Control": {137, 210, 211}, "Piston": {36},
    "Airportal": {119}, "Banner": {176, 177},
}

_INVENTORY_KEYS = ("Items", "Inventory", "Equipment")


_HEX32 = re.compile(r"^(?:ent)?([0-9a-fA-F]{32})$")
_ENT32 = re.compile(r"^ent[0-9a-fA-F]{32}$")
_DASHED = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-"
                     r"[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")
_M64 = (1 << 64) - 1


class NbtCompatibilityError(ValueError):
    pass


def _signed(v):
    return v - (1 << 64) if v >= (1 << 63) else v


def _split(u128):
    return _signed((u128 >> 64) & _M64), _signed(u128 & _M64)


def parse_uuid_text(text):
    m = _HEX32.match(text)
    if m:
        return _split(int(m.group(1), 16))
    if _DASHED.match(text):
        return _split(int(text.replace("-", ""), 16))
    return None


def fallback_uuid(text, salt=""):
    h = hashlib.sha1(f"ps32java-uuid:{salt}:{text}".encode("utf-8")).digest()[:16]
    return _split(uuid.UUID(bytes=h, version=5).int)


def to_dashed(most, least):
    return str(uuid.UUID(int=((most & _M64) << 64) | (least & _M64)))


def java_uuid_from_string(text):
    parts = text.split("-")
    if len(parts) != 5:
        raise ValueError(f"Invalid UUID string: {text}")
    try:
        for p in parts:
            if not p or not re.fullmatch(r"[0-9a-fA-F]+", p) or len(p) > 16:
                raise ValueError
    except ValueError:
        raise ValueError(f"Invalid UUID string: {text}") from None
    return text


def _fix_uuid_tag(node, rep):
    text = node["UUID"]
    parsed = parse_uuid_text(text)
    if parsed is None:
        parsed = fallback_uuid(text)
        rep.notes[f"UUID '{text[:40]}' is not a UUID; replaced by a deterministic "
                  "UUID derived from it (entity kept)"] += 1
    has_longs = (isinstance(node.get("UUIDMost"), int) and isinstance(node.get("UUIDLeast"), int))
    if has_longs and (int(node["UUIDMost"]), int(node["UUIDLeast"])) != parsed:
        rep.notes["entity had both a UUID string and different UUIDMost/UUIDLeast; "
                  "the Long pair was kept"] += 1
        parsed = (int(node["UUIDMost"]), int(node["UUIDLeast"]))
    del node["UUID"]
    node["UUIDMost"] = Long(parsed[0])
    node["UUIDLeast"] = Long(parsed[1])
    rep.counts["UUID strings converted to UUIDMost/UUIDLeast"] += 1


def _fix_uuid_strings(node, rep, entities):
    if isinstance(node, dict):
        if isinstance(node.get("UUID"), str):
            _fix_uuid_tag(node, rep)
        if "id" in node and isinstance(node.get("UUIDMost"), int) \
                and isinstance(node.get("UUIDLeast"), int):
            entities.append(node)
        for k in list(node.keys()):
            v = node[k]
            if isinstance(v, str):
                if k.endswith("UUID") and v:
                    parsed = parse_uuid_text(v)
                    if parsed is None:
                        parsed = fallback_uuid(v)
                        rep.notes[f"{k} '{v[:40]}' is not a UUID; replaced by a "
                                  "deterministic UUID derived from it"] += 1
                    new = to_dashed(*parsed)
                    if new != v:
                        node[k] = new
                        rep.counts[f"{k} strings converted to dashed UUID"] += 1
                elif _ENT32.match(v):
                    node[k] = to_dashed(*parse_uuid_text(v))
                    rep.counts[f"'{k}' ent-strings converted to dashed UUID"] += 1
            elif isinstance(v, (dict, list)):
                _fix_uuid_strings(v, rep, entities)
    elif isinstance(node, list):
        for item in node:
            if isinstance(item, (dict, list)):
                _fix_uuid_strings(item, rep, entities)


def find_uuid_problems(node, path="$"):
    out = []
    if isinstance(node, dict):
        if "UUID" in node and isinstance(node["UUID"], str):
            out.append(f"{path}.UUID is a string ('{node['UUID'][:40]}'); "
                       "1.12.2's StringToUUID fixer would call UUID.fromString on it")
        has_m, has_l = "UUIDMost" in node, "UUIDLeast" in node
        if has_m != has_l:
            out.append(f"{path} has only one of UUIDMost/UUIDLeast")
        for key in ("UUIDMost", "UUIDLeast"):
            if key in node and not isinstance(node[key], Long):
                out.append(f"{path}.{key} is not a TAG_Long")
        for k, v in node.items():
            if isinstance(v, str):
                if _ENT32.match(v):
                    out.append(f"{path}.{k} still holds an 'ent...' string")
                elif k.endswith("UUID") and v and not _DASHED.match(v):
                    out.append(f"{path}.{k} '{v[:40]}' is not a canonical UUID")
            elif isinstance(v, (dict, list)):
                out += find_uuid_problems(v, f"{path}.{k}")
    elif isinstance(node, list):
        for i, item in enumerate(node):
            if isinstance(item, (dict, list)):
                out += find_uuid_problems(item, f"{path}[{i}]")
    return out


def _dedupe_entities(entities, seen, rep, chunk):
    for n, e in enumerate(entities):
        key = (int(e["UUIDMost"]), int(e["UUIDLeast"]))
        if key in seen:
            new = fallback_uuid(f"{key}", f"{chunk.x},{chunk.z},{n}")
            e["UUIDMost"], e["UUIDLeast"] = Long(new[0]), Long(new[1])
            rep.notes["duplicate entity UUID; the later entity got a new UUID "
                      "(Java would otherwise discard it)"] += 1
            key = new
        seen.add(key)


def _ids_for(target):
    if target == "1.7.10":
        return ENTITY_IDS_1_7, TILE_IDS_1_7
    return ENTITY_IDS_1_8, TILE_IDS_1_8


class EntityReport:
    def __init__(self):
        self.counts = Counter()
        self.notes = Counter()
        self.unknown_entities = Counter()
        self.unknown_tiles = Counter()

    def merge(self, other):
        self.counts.update(other.counts)
        self.notes.update(other.notes)
        self.unknown_entities.update(other.unknown_entities)
        self.unknown_tiles.update(other.unknown_tiles)


def _normalise_item(item, rep):
    if not isinstance(item, dict):
        rep.notes["inventory entry that is not a compound was kept as-is"] += 1
        return
    if "id" not in item:
        rep.notes["inventory item without id (Java treats it as empty)"] += 1
    for key, cls in (("Count", Byte), ("Slot", Byte), ("Damage", Short)):
        if key in item and not isinstance(item[key], cls) and isinstance(item[key], int):
            item[key] = cls(int(item[key]))
            rep.notes[f"inventory field {key} coerced to {cls.__name__}"] += 1
    if "Count" not in item:
        rep.notes["inventory item without Count"] += 1


def _normalise_inventories(compound, rep):
    for key in _INVENTORY_KEYS:
        lst = compound.get(key)
        if isinstance(lst, list):
            for it in lst:
                _normalise_item(it, rep)
                rep.counts["inventory items"] += 1


def convert_entities(chunk, blocks, target, seen_uuids=None):
    ent_ids, tile_ids = _ids_for(target)
    rep = EntityReport()
    warnings = []
    uuid_nodes = []

    entities = []
    for e in chunk.entities:
        if not isinstance(e, dict) or "id" not in e:
            warnings.append("DATA LOSS: entity without id dropped")
            rep.counts["entities dropped"] += 1
            continue
        pos = e.get("Pos")
        if not (isinstance(pos, list) and len(pos) == 3):
            warnings.append(f"DATA LOSS: entity '{e['id']}' without a valid Pos dropped")
            rep.counts["entities dropped"] += 1
            continue
        if e["id"] not in ent_ids:
            rep.unknown_entities[str(e["id"])] += 1
        _normalise_inventories(e, rep)
        _fix_uuid_strings(e, rep, uuid_nodes)
        entities.append(e)
        rep.counts["entities kept"] += 1

    tiles = []
    for t in chunk.tile_entities:
        if not isinstance(t, dict) or "id" not in t:
            warnings.append("DATA LOSS: tile entity without id dropped")
            rep.counts["tile entities dropped"] += 1
            continue
        try:
            x, y, z = int(t["x"]), int(t["y"]), int(t["z"])
        except (KeyError, TypeError, ValueError):
            warnings.append(f"DATA LOSS: tile entity '{t['id']}' without integer x/y/z dropped")
            rep.counts["tile entities dropped"] += 1
            continue
        if (x >> 4) != chunk.x or (z >> 4) != chunk.z or not (0 <= y <= 255):
            warnings.append(
                f"DATA LOSS: tile entity '{t['id']}' at ({x},{y},{z}) lies outside "
                f"chunk ({chunk.x},{chunk.z}); dropped")
            rep.counts["tile entities dropped"] += 1
            continue
        if t["id"] not in tile_ids:
            rep.unknown_tiles[str(t["id"])] += 1
        want = TILE_BLOCKS.get(t["id"])
        if want is not None:
            bid = blocks[((x & 15) * 16 + (z & 15)) * 256 + y]
            if bid not in want:
                rep.notes[f"tile entity {t['id']} sits on block id {bid} "
                          "(Java may discard it on load)"] += 1
        _normalise_inventories(t, rep)
        _fix_uuid_strings(t, rep, uuid_nodes)
        tiles.append(t)
        rep.counts["tile entities kept"] += 1

    _dedupe_entities(uuid_nodes, seen_uuids if seen_uuids is not None else set(), rep, chunk)
    problems = find_uuid_problems(entities, "Entities") + find_uuid_problems(tiles, "TileEntities")
    if problems:
        raise NbtCompatibilityError(
            f"chunk ({chunk.x},{chunk.z}): {len(problems)} UUID problem(s) remain, e.g. {problems[0]}")
    ticks = list(chunk.tile_ticks)
    return entities, tiles, ticks, rep, warnings


def as_compound_list(items):
    return List(items, elem_type=TAG_COMPOUND)
