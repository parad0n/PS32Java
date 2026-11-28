import gzip
import struct
import unittest
import zlib

from ps32java.chunks.decoder import decode_chunk
from ps32java.conversion.blocks import TARGETS, compute_height_map, convert_blocks
from ps32java.conversion.entities import convert_entities
from ps32java.conversion.java_writer import (AnvilRegionWriter, build_java_chunk,
                                                build_level_dat)
from ps32java.nbt import Byte, Compound, Double, Int, List, Short, TAG_COMPOUND
from ps32java.nbt.reader import load_nbt
from ps32java.validation.verifier import _java_to_console
from tests import support as S


def chunk_with(blocks_by_pos, **kw):
    arr = [bytearray(65536) for _ in range(4)]
    for (x, y, z), v in blocks_by_pos.items():
        arr[0][(x * 16 + z) * 256 + y] = v
        arr[1][(x * 16 + z) * 256 + y] = 5
    raw = S.encode_tile_chunk(10, 0, 0, arr, **kw)
    return decode_chunk(raw)


class BlockTests(unittest.TestCase):
    def test_ids_unknown_to_target_become_air_and_are_counted(self):
        c = chunk_with({(1, 10, 1): 165, (2, 10, 2): 253, (3, 10, 3): 1, (4, 10, 4): 200})
        r = convert_blocks(c, TARGETS["1.7.10"])
        self.assertEqual(dict(r.replaced), {165: 1, 253: 1, 200: 1})
        self.assertEqual(r.blocks[(1 * 16 + 1) * 256 + 10], 0)
        self.assertEqual(r.data[(1 * 16 + 1) * 256 + 10], 0)
        self.assertEqual(r.blocks[(3 * 16 + 3) * 256 + 10], 1)
        self.assertEqual(r.data[(3 * 16 + 3) * 256 + 10], 5)
        r = convert_blocks(c, TARGETS["1.12.2"])
        self.assertEqual(dict(r.replaced), {253: 1})
        self.assertEqual(bytes(c.blocks[:50]), bytes(c.blocks[:50]))
        self.assertEqual(c.blocks[(1 * 16 + 1) * 256 + 10], 165)

    def test_height_map_uses_java_axis_order(self):
        c = chunk_with({(3, 40, 9): 1, (9, 70, 3): 1})
        hm = compute_height_map(c.blocks)
        self.assertEqual(hm[9 * 16 + 3], 41)
        self.assertEqual(hm[3 * 16 + 9], 71)
        self.assertEqual(hm[0], 0)


class JavaChunkTests(unittest.TestCase):
    def build(self, arr, **kw):
        c = decode_chunk(S.encode_tile_chunk(10, 4, -2, arr, **kw))
        conv = convert_blocks(c, TARGETS["1.12.2"])
        nbt = build_java_chunk(c, conv.blocks, conv.data, c.entities, c.tile_entities, c.tile_ticks)
        return c, load_nbt(nbt)[1]["Level"]

    def test_section_layout_matches_java_indexing_independently(self):
        arr = S.make_arrays(2)
        c, level = self.build(arr)
        by_y = {int(s["Y"]): s for s in level["Sections"]}
        checked = 0
        for x, y, z in ((0, 0, 0), (3, 62, 9), (15, 65, 1), (9, 200, 3), (7, 130, 15)):
            want = arr[0][(x * 16 + z) * 256 + y]
            sec = by_y.get(y // 16)
            got = sec["Blocks"][(y % 16) * 256 + z * 16 + x] if sec else 0
            self.assertEqual(got, want, (x, y, z))
            checked += 1
            want_d = arr[1][(x * 16 + z) * 256 + y]
            if sec:
                nib = sec["Data"][((y % 16) * 256 + z * 16 + x) // 2]
                self.assertEqual((nib >> 4) if ((y % 16) * 256 + z * 16 + x) % 2 else (nib & 15), want_d)
        self.assertEqual(checked, 5)

    def test_round_trip_through_sections_is_exact_for_all_arrays(self):
        arr = S.make_arrays(5)
        c, level = self.build(arr)
        got = _java_to_console(level["Sections"])
        self.assertEqual(bytes(got["Blocks"]), bytes(arr[0]))
        self.assertTrue(all(g == e for g, e, b in zip(got["Data"], arr[1], arr[0]) if b))
        self.assertEqual(bytes(got["SkyLight"]), bytes(arr[2]))
        self.assertEqual(bytes(got["BlockLight"]), bytes(arr[3]))

    def test_air_section_with_nondefault_light_is_kept(self):
        arr = S.make_arrays(5, with_upper=False)
        arr[3][(5 * 16 + 5) * 256 + 150] = 9
        c, level = self.build(arr)
        self.assertIn(9, [int(s["Y"]) for s in level["Sections"]])
        got = _java_to_console(level["Sections"])
        self.assertEqual(got["BlockLight"][(5 * 16 + 5) * 256 + 150], 9)

    def test_all_air_sections_omitted_and_fields(self):
        arr = S.make_arrays(5, with_upper=False)
        for xz in range(256):
            arr[3][xz * 256 + 80:xz * 256 + 256] = bytes(176)
            arr[2][xz * 256 + 80:xz * 256 + 256] = b"\x0f" * 176
        c, level = self.build(arr)
        ys = sorted(int(s["Y"]) for s in level["Sections"])
        self.assertEqual(ys[:5], [0, 1, 2, 3, 4])
        self.assertNotIn(10, ys)
        self.assertEqual((level["xPos"], level["zPos"]), (4, -2))
        self.assertEqual(len(level["HeightMap"]), 256)
        self.assertEqual(len(level["Biomes"]), 256)
        self.assertEqual(level["LightPopulated"], 1)
        self.assertEqual(level["InhabitedTime"], 55)

    def test_region_writer_structure(self):
        w = AnvilRegionWriter()
        w.add(0, 0, b"\x0a\x00\x00\x00")
        w.add(31, 31, b"\x0a\x00\x00\x00")
        data = w.to_bytes()
        self.assertEqual(len(data) % 4096, 0)
        for slot in (0, 31 + 31 * 32):
            loc = struct.unpack_from(">I", data, slot * 4)[0]
            sector, count = loc >> 8, loc & 255
            length, comp = struct.unpack_from(">IB", data, sector * 4096)
            self.assertEqual((comp, count), (2, 1))
            self.assertEqual(zlib.decompress(data[sector * 4096 + 5:sector * 4096 + 4 + length]), b"\x0a\x00\x00\x00")
        self.assertEqual(struct.unpack_from(">I", data, 4)[0], 0)

    def test_level_dat_is_gzip_with_required_fields(self):
        raw = build_level_dat({"RandomSeed": 99, "SpawnX": 5, "SpawnY": 70, "SpawnZ": -4, "GameType": 1},
                              "Hello")
        self.assertEqual(raw[:2], b"\x1f\x8b")
        d = load_nbt(gzip.decompress(raw))[1]["Data"]
        self.assertEqual((d["version"], d["LevelName"], d["RandomSeed"], d["SpawnX"], d["SpawnZ"], d["GameType"]),
                         (19133, "Hello", 99, 5, -4, 1))
        self.assertNotIn("DataVersion", d)


class EntityTests(unittest.TestCase):
    def conv(self, entities=(), tiles=(), target="1.12.2", blocks=None):
        arr = [bytearray(65536) for _ in range(4)]
        for (x, y, z), v in (blocks or {}).items():
            arr[0][(x * 16 + z) * 256 + y] = v
        c = decode_chunk(S.encode_tile_chunk(10, 1, 1, arr, tail=S.tail_nbt(entities, tiles)))
        return convert_entities(c, bytearray(c.blocks), target)

    def test_known_entities_and_tiles_pass_through_unchanged(self):
        ents, tiles, _t, rep, warns = self.conv(S.sample_entities(1, 1), S.sample_tiles(1, 1), blocks={(2, 64, 2): 54})
        self.assertEqual(len(ents), 1)
        self.assertEqual(len(tiles), 1)
        self.assertEqual(warns, [])
        self.assertEqual(rep.notes, {})
        self.assertEqual(tiles[0]["Items"][0]["id"], 4)

    def test_unknown_entity_kept_but_flagged_and_target_dependent(self):
        e = Compound(id="Rabbit", Pos=List([Double(20), Double(64), Double(20)], elem_type=6))
        ents, _t, _tk, rep, _w = self.conv([e], target="1.8.9")
        self.assertEqual((len(ents), dict(rep.unknown_entities)), (1, {}))
        ents, _t, _tk, rep, _w = self.conv([e], target="1.7.10")
        self.assertEqual((len(ents), dict(rep.unknown_entities)), (1, {"Rabbit": 1}))

    def test_invalid_entries_dropped_with_data_loss_message(self):
        no_pos = Compound(id="Pig")
        far_tile = Compound(id="Chest", x=Int(500), y=Int(64), z=Int(500))
        no_xyz = Compound(id="Sign")
        ents, tiles, _t, rep, warns = self.conv([no_pos], [far_tile, no_xyz])
        self.assertEqual((ents, tiles), ([], []))
        self.assertEqual(len([w for w in warns if w.startswith("DATA LOSS")]), 3)
        self.assertEqual(rep.counts["tile entities dropped"], 2)

    def test_tile_without_matching_block_is_noted(self):
        _e, tiles, _t, rep, _w = self.conv(tiles=S.sample_tiles(1, 1), blocks={(2, 64, 2): 1})
        self.assertEqual(len(tiles), 1)
        self.assertTrue(any("Chest" in k for k in rep.notes))

    def test_inventory_field_types_are_coerced(self):
        t = Compound(id="Chest", x=Int(18), y=Int(64), z=Int(18),
                     Items=List([Compound(id=Short(1), Count=Short(2), Damage=Int(0), Slot=Int(1))],
                                elem_type=TAG_COMPOUND))
        _e, tiles, _t, rep, _w = self.conv(tiles=[t], blocks={(2, 64, 2): 54})
        item = tiles[0]["Items"][0]
        self.assertIs(type(item["Count"]), Byte)
        self.assertIs(type(item["Slot"]), Byte)
        self.assertIs(type(item["Damage"]), Short)


if __name__ == "__main__":
    unittest.main()
