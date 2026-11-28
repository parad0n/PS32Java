import os
import pathlib
import struct
import unittest
import zlib

from ps32java.chunks import ChunkDecodeError, UnsupportedChunkFormat
from ps32java.chunks.decoder import (decode_chunk, identify_payload, inflate_ps3_payload,
                                        iter_region_chunks, rle_decode)
from tests import support as S

FIX = os.path.join(os.path.dirname(__file__), "fixtures")


def fixture(name):
    return zlib.decompress(pathlib.Path(FIX, name + ".bin.z").read_bytes())


def expected():
    raw = zlib.decompress(pathlib.Path(FIX, "expected_arrays.bin.z").read_bytes())
    n = 65536
    return dict(blocks=raw[:n], data=raw[n:2 * n], sky=raw[2 * n:3 * n], light=raw[3 * n:4 * n],
                height=raw[4 * n:4 * n + 256], biomes=raw[4 * n + 256:])


class LcestudioFixtureTests(unittest.TestCase):

    def check(self, version):
        e = expected()
        c = decode_chunk(fixture(f"lcestudio_chunk_v{version}"))
        self.assertEqual(c.format, f"tile-storage v{version}")
        self.assertEqual((c.x, c.z, c.last_update, c.terrain_populated), (-3, 5, 123456, 2))
        self.assertEqual(c.inhabited_time, 777 if version >= 9 else 0)
        self.assertEqual(bytes(c.blocks), e["blocks"])
        self.assertEqual(bytes(c.data), e["data"])
        self.assertEqual(bytes(c.sky_light), e["sky"])
        self.assertEqual(bytes(c.block_light), e["light"])
        self.assertEqual(c.height_map, e["height"])
        self.assertEqual(c.biomes, e["biomes"])

    def test_v8(self):
        self.check(8)

    def test_v9(self):
        self.check(9)

    def test_v10_priority_format(self):
        self.check(10)

    def test_v11(self):
        self.check(11)

    def test_legacy_nbt_256_and_128(self):
        e = expected()
        c = decode_chunk(fixture("lcestudio_nbt_256"))
        self.assertEqual((c.format, c.source_height), ("legacy-nbt-256", 256))
        self.assertEqual(bytes(c.blocks), e["blocks"])
        c = decode_chunk(fixture("lcestudio_nbt_128"))
        self.assertEqual((c.format, c.source_height), ("legacy-nbt-128", 128))
        for xz in range(256):
            self.assertEqual(bytes(c.blocks[xz * 256:xz * 256 + 128]), e["blocks"][xz * 256:xz * 256 + 128])
            self.assertEqual(set(c.blocks[xz * 256 + 128:xz * 256 + 256]), {0})
            self.assertEqual(set(c.sky_light[xz * 256 + 128:xz * 256 + 256]), {15})
        self.assertTrue(any("promoted" in w for w in c.warnings))


class TileStorageTests(unittest.TestCase):
    def test_v10_round_trip_with_entities_and_tiles(self):
        arr = S.make_arrays(7)
        tail = S.tail_nbt(S.sample_entities(2, -1), S.sample_tiles(2, -1), [])
        raw = S.encode_tile_chunk(10, 2, -1, arr, tail=tail, inhabited=99, last_update=5)
        c = decode_chunk(raw)
        self.assertEqual((c.x, c.z, c.version, c.inhabited_time, c.last_update), (2, -1, 10, 99, 5))
        for got, want in ((c.blocks, arr[0]), (c.data, arr[1]), (c.sky_light, arr[2]), (c.block_light, arr[3])):
            self.assertEqual(bytes(got), bytes(want))
        self.assertEqual(c.entities[0]["id"], "Pig")
        self.assertEqual(c.tile_entities[0]["Items"][0]["Count"], 3)
        self.assertEqual(c.warnings, [])

    def test_every_descriptor_kind_decodes(self):
        arr = S.make_arrays(3)
        for fk in (None, 0, 1, 2, "lit"):
            c = decode_chunk(S.encode_tile_chunk(10, 0, 0, arr, force_kind=fk))
            self.assertEqual(bytes(c.blocks), bytes(arr[0]), f"force_kind={fk}")

    def test_v8_has_no_inhabited_time_field(self):
        raw8 = S.encode_tile_chunk(8, 0, 0, S.make_arrays(1))
        raw9 = S.encode_tile_chunk(9, 0, 0, S.make_arrays(1))
        self.assertEqual(len(raw9) - len(raw8), 8)

    def test_truncation_anywhere_raises_decode_error_not_garbage(self):
        raw = S.encode_tile_chunk(10, 0, 0, S.make_arrays(2))
        for cut in (3, 20, 100, 2000, len(raw) // 2, len(raw) - 600):
            with self.assertRaises(ChunkDecodeError, msg=f"cut={cut}"):
                decode_chunk(raw[:cut])

    def test_bad_nibble_plane_id_and_count(self):
        raw = bytearray(S.encode_tile_chunk(10, 0, 0, S.make_arrays(2)))
        off = 2 + 8 + 8 + 8
        for _ in range(2):
            off += 4 + struct.unpack_from(">i", raw, off)[0]
        struct.pack_into(">i", raw, off, 9999)
        with self.assertRaises(ChunkDecodeError):
            decode_chunk(bytes(raw))

    def test_damaged_tail_keeps_blocks_but_reports_data_loss(self):
        arr = S.make_arrays(2)
        raw = S.encode_tile_chunk(10, 0, 0, arr, tail=b"\x0a\x00\x00\x09\x00\x01x")
        c = decode_chunk(raw)
        self.assertEqual(bytes(c.blocks), bytes(arr[0]))
        self.assertTrue(any(w.startswith("DATA LOSS") for w in c.warnings))

    def test_unknown_version_and_v12(self):
        with self.assertRaises(UnsupportedChunkFormat):
            decode_chunk(struct.pack(">h", 77) + bytes(100))
        self.assertEqual(identify_payload(S.encode_v12_stub(1, 2))[0], "sectioned tile storage v12")
        with self.assertRaises(UnsupportedChunkFormat) as cm:
            decode_chunk(S.encode_v12_stub(1, 2))
        self.assertIn("(1, 2)", str(cm.exception))


class LegacyTests(unittest.TestCase):
    def test_round_trip_both_heights(self):
        arr = S.make_arrays(4, with_upper=False)
        c = decode_chunk(S.encode_legacy_chunk(1, 1, arr, tall=True))
        self.assertEqual(bytes(c.blocks), bytes(arr[0]))
        self.assertEqual(bytes(c.data), bytes(arr[1]))
        c = decode_chunk(S.encode_legacy_chunk(1, 1, arr, tall=False))
        self.assertEqual(c.source_height, 128)
        self.assertEqual(c.biomes, None)

    def test_wrong_blocks_length_rejected(self):
        from ps32java.nbt import ByteArray, Compound, Int
        from ps32java.nbt.writer import write_nbt
        bad = write_nbt(Compound(Level=Compound(xPos=Int(0), zPos=Int(0), Blocks=ByteArray(b"\x00" * 1000))), "")
        with self.assertRaises(ChunkDecodeError):
            decode_chunk(bad)


class RegionAndRleTests(unittest.TestCase):
    def test_rle_known_vectors(self):
        self.assertEqual(rle_decode(bytes([1, 2, 3])), bytes([1, 2, 3]))
        self.assertEqual(rle_decode(bytes([255, 0])), b"\xff")
        self.assertEqual(rle_decode(bytes([255, 2])), b"\xff\xff\xff")
        self.assertEqual(rle_decode(bytes([255, 3, 7])), b"\x07" * 4)
        self.assertEqual(rle_decode(bytes([255, 255, 0])), b"\x00" * 256)
        with self.assertRaises(ChunkDecodeError):
            rle_decode(bytes([5, 255]))
        with self.assertRaises(ChunkDecodeError):
            rle_decode(bytes([255, 9]))

    def test_rle_round_trip_random_and_runs(self):
        import random
        rnd = random.Random(1)
        data = bytes(rnd.choice([0, 0, 0, 255, 7, 200]) for _ in range(5000)) + b"\xff" * 300 + b"\x00" * 1000
        self.assertEqual(rle_decode(S.rle_encode(data)), data)

    def test_region_chunk_end_to_end(self):
        raw = S.encode_tile_chunk(10, 33, 1, S.make_arrays(9))
        region = S.build_region({1 + 32: S.ps3_frame(raw)})
        items = list(iter_region_chunks(region))
        self.assertEqual(len(items), 1)
        slot, rc, err = items[0]
        self.assertEqual((slot, err), (33, None))
        self.assertTrue(rc.flags & 0x80000000)
        self.assertEqual(inflate_ps3_payload(rc), raw)

    def test_bit30_flag_is_not_part_of_length(self):
        raw = S.encode_tile_chunk(11, 0, 0, S.make_arrays(9))
        region = S.build_region({0: S.ps3_frame(raw, flags_extra=0x40000000)})
        _, rc, err = next(iter_region_chunks(region))
        self.assertIsNone(err)
        self.assertEqual(inflate_ps3_payload(rc), raw)

    def test_damaged_regions_yield_errors_not_chunks(self):
        raw = S.encode_tile_chunk(10, 0, 0, S.make_arrays(9))
        region = bytearray(S.build_region({0: S.ps3_frame(raw)}))
        struct.pack_into(">I", region, 4, (500 << 8) | 1)
        struct.pack_into(">I", region, 8, (1 << 8) | 1)
        res = {slot: err for slot, rc, err in iter_region_chunks(bytes(region))}
        self.assertIsNone(res[0])
        self.assertIn("beyond end", res[1])
        self.assertIn("header", res[2])
        with self.assertRaises(ChunkDecodeError):
            list(iter_region_chunks(b"\x00" * 100))

    def test_corrupt_deflate_raises(self):
        region = bytearray(S.build_region({0: S.ps3_frame(S.encode_tile_chunk(10, 0, 0, S.make_arrays(9)))}))
        for i in range(8192 + 20, 8192 + 60):
            region[i] ^= 0xFF
        _, rc, err = next(iter_region_chunks(bytes(region)))
        with self.assertRaises(ChunkDecodeError):
            inflate_ps3_payload(rc)


if __name__ == "__main__":
    unittest.main()
