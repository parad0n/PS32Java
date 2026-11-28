import hashlib
import json
import logging
import os
import pathlib
import struct
import tempfile
import unittest
from unittest import mock

from ps32java.conversion import java_writer
from ps32java.conversion.java_writer import (ConversionError, OutputDirectoryError,
                                                convert_world)
from ps32java.conversion.entities import find_uuid_problems
from ps32java.nbt.reader import load_nbt
from ps32java.ps3.save_parser import load_ps3_save
from ps32java.validation.analyzer import analyze_save
from ps32java.validation.verifier import verify_world
from tests import support as S

LOG = logging.getLogger("ps32java.test")
LOG.addHandler(logging.NullHandler())


def tree_hash(path):
    h = hashlib.sha256()
    for root, dirs, files in sorted(os.walk(path)):
        dirs.sort()
        for f in sorted(files):
            p = os.path.join(root, f)
            h.update(p.encode())
            h.update(pathlib.Path(p).read_bytes())
            h.update(str(os.stat(p).st_mtime_ns).encode())
    return h.hexdigest()


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = pathlib.Path(self.tmp.name)

    def make(self, files, name="save"):
        folder = S.write_save_folder(str(self.root / name), files, "Test World")
        return folder, load_ps3_save(folder)

    def convert(self, save, out=None, target="1.12.2", **kw):
        out = out or str(self.root / "out")
        return convert_world(save, out, target, log=LOG, **kw), out


class FullConversionTests(Base):
    def test_v10_world_converts_verifies_and_leaves_source_untouched(self):
        folder, save = self.make(S.standard_world_files(10))
        before = tree_hash(folder)
        calls = []
        rep, out = self.convert(save, progress=lambda d, t, x: calls.append((d, t)))
        self.assertEqual(tree_hash(folder), before)
        self.assertEqual((rep.found, rep.converted, rep.skipped), (6, 6, 0))
        self.assertEqual(dict(rep.formats), {"tile-storage v10": 6})
        self.assertTrue(rep.complete)
        self.assertEqual(calls[-1], (6, 6))
        o = pathlib.Path(out)
        for rel in ("level.dat", "region/r.0.0.mca", "DIM-1/region/r.0.0.mca",
                    "DIM1/region/r.0.0.mca", "ps32java_report.json", "ps32java_state.json"):
            self.assertTrue((o / rel).exists(), rel)
        self.assertEqual(sorted(p.name for p in o.rglob("*.tmp")), [])
        self.assertEqual(set(rep.not_converted_files), {"players", "data"})
        d = load_nbt((o / "level.dat").read_bytes())[1]["Data"]
        self.assertEqual((d["LevelName"], d["RandomSeed"], d["SpawnX"], d["SpawnY"]), ("Test World", 12345, 8, 70))
        v = verify_world(out, "1.12.2", save=save)
        self.assertTrue(v.ok, v.errors)
        self.assertEqual((v.stats["compared"], v.stats["identical"]), (6, 6))
        rj = json.loads((o / "ps32java_report.json").read_text("utf-8"))
        self.assertEqual(rj["chunks_converted"], 6)
        self.assertEqual(rj["entity_counts"]["entities kept"], 4)

    def test_each_chunk_version_and_legacy_format_end_to_end(self):
        for version in (8, 9, 10, 11):
            with self.subTest(version=version):
                _f, save = self.make(S.standard_world_files(version, 2), name=f"s{version}")
                rep, out = self.convert(save, out=str(self.root / f"o{version}"))
                self.assertEqual(rep.converted, 4)
                self.assertEqual(dict(rep.formats), {f"tile-storage v{version}": 4})
                self.assertTrue(verify_world(out, "1.12.2", save=save).ok)

    def test_legacy_nbt_world(self):
        frames = {}
        for i, tall in enumerate((True, False)):
            raw = S.encode_legacy_chunk(i, 0, S.make_arrays(i + 1, False), tall=tall,
                                        entities=S.sample_entities(i, 0))
            frames[i] = S.ps3_frame(raw, use_rle=bool(i))
        files = {"level.dat": S.make_level_dat(), "r.0.0.mcr": S.build_region(frames)}
        _f, save = self.make(files, name="legacy")
        rep, out = self.convert(save)
        self.assertEqual(dict(rep.formats), {"legacy-nbt": 2})
        self.assertEqual(rep.converted, 2)
        v = verify_world(out, "1.12.2", save=save)
        self.assertTrue(v.ok, v.errors)

    def test_target_older_than_blocks_reports_replacements(self):
        arr = list(S.make_arrays(1, False))
        arr[0][(1 * 16 + 1) * 256 + 100] = 165
        raw = S.encode_tile_chunk(10, 0, 0, tuple(arr), tail=S.tail_nbt())
        _f, save = self.make({"level.dat": S.make_level_dat(),
                              "r.0.0.mcr": S.build_region({0: S.ps3_frame(raw)})}, name="slime")
        rep, out = self.convert(save, target="1.7.10")
        self.assertEqual(dict(rep.blocks_replaced), {165: 1})
        v = verify_world(out, "1.7.10", save=save)
        self.assertTrue(v.ok, v.errors)
        rep2, out2 = self.convert(save, out=str(self.root / "o2"), target="1.8.9")
        self.assertEqual(dict(rep2.blocks_replaced), {})


class ErrorHandlingTests(Base):
    def damaged_world(self):
        good = lambda cx, seed: S.ps3_frame(S.encode_tile_chunk(10, cx, 0, S.make_arrays(seed), tail=S.tail_nbt()))
        frames = {0: good(0, 1), 1: good(1, 2)}
        bad_deflate = bytearray(good(2, 3))
        for i in range(40, 90):
            bad_deflate[i] ^= 0xFF
        frames[2] = bytes(bad_deflate)
        frames[3] = S.ps3_frame(S.encode_v12_stub(3, 0))
        frames[4] = S.ps3_frame(S.encode_tile_chunk(10, 9, 9, S.make_arrays(5)))
        return {"level.dat": S.make_level_dat(), "r.0.0.mcr": S.build_region(frames)}

    def test_bad_chunks_are_skipped_reported_and_never_invented(self):
        _f, save = self.make(self.damaged_world())
        rep, out = self.convert(save)
        self.assertEqual((rep.found, rep.converted, rep.skipped), (5, 2, 3))
        self.assertFalse(rep.complete)
        msgs = " | ".join(e["message"] for e in rep.errors)
        self.assertIn("deflate", msgs)
        self.assertIn("version 12", msgs)
        self.assertIn("slot", msgs)
        self.assertEqual({tuple(e["chunk"]) for e in rep.errors}, {(2, 0), (3, 0), (4, 0)})
        mca = pathlib.Path(out, "region", "r.0.0.mca").read_bytes()
        present = [s for s in range(1024) if struct.unpack_from(">I", mca, s * 4)[0]]
        self.assertEqual(present, [0, 1])
        v = verify_world(out, "1.12.2", save=save)
        self.assertTrue(v.ok, v.errors)
        self.assertEqual(v.stats["source_failed"], 3)

    def test_analysis_lists_versions_counts_and_errors(self):
        _f, save = self.make(self.damaged_world())
        a = analyze_save(save)
        self.assertEqual((a.chunks, a.ok, a.errors_total), (5, 2, 3))
        text = "\n".join(a.lines())
        self.assertIn("tile-storage v10", text)
        self.assertIn("sectioned tile storage v12", text)
        self.assertIn("save version 9", text)
        self.assertIn("Unsupported formats", text)

    def test_all_chunks_failing_writes_no_level_dat(self):
        raw = S.ps3_frame(S.encode_v12_stub(0, 0))
        _f, save = self.make({"level.dat": S.make_level_dat(), "r.0.0.mcr": S.build_region({0: raw})})
        with self.assertRaises(ConversionError):
            self.convert(save)
        self.assertFalse(pathlib.Path(self.root, "out", "level.dat").exists())

    def test_verifier_catches_tampering_and_missing_pieces(self):
        _f, save = self.make(S.standard_world_files(10, 1))
        _rep, out = self.convert(save)
        o = pathlib.Path(out)
        mca = o / "region" / "r.0.0.mca"
        original = mca.read_bytes()
        import zlib
        from ps32java.nbt.writer import write_nbt
        loc = struct.unpack_from(">I", original, 0)[0]
        sec = loc >> 8
        length, _c = struct.unpack_from(">IB", original, sec * 4096)
        nbt = load_nbt(zlib.decompress(original[sec * 4096 + 5:sec * 4096 + 4 + length]))[1]
        nbt["Level"]["Sections"][0]["Blocks"] = type(nbt["Level"]["Sections"][0]["Blocks"])(b"\x04" * 4096)
        comp = zlib.compress(write_nbt(nbt, ""))
        frame = struct.pack(">IB", len(comp) + 1, 2) + comp
        tampered = bytearray(original)
        tampered[sec * 4096:sec * 4096 + len(frame)] = frame
        mca.write_bytes(bytes(tampered))
        v = verify_world(out, "1.12.2", save=save)
        self.assertFalse(v.ok)
        self.assertTrue(any("differs from the source" in e for e in v.errors))
        mca.write_bytes(original)
        self.assertTrue(verify_world(out, "1.12.2", save=save).ok)
        data = bytearray(original)
        struct.pack_into(">I", data, 4 * 77, struct.unpack_from(">I", original, 0)[0])
        mca.write_bytes(bytes(data))
        v = verify_world(out, "1.12.2", save=save)
        self.assertTrue(any("no counterpart" in e or "do not match slot" in e for e in v.errors))
        mca.write_bytes(original)
        (o / "level.dat").unlink()
        self.assertTrue(any("level.dat is missing" in e for e in verify_world(out, "1.12.2").errors))
        mca.write_bytes(original[:5000])
        self.assertFalse(verify_world(out, "1.12.2").ok)

    def test_verifier_without_source_still_checks_structure(self):
        _f, save = self.make(S.standard_world_files(10, 1))
        _rep, out = self.convert(save)
        v = verify_world(out, "1.12.2")
        self.assertTrue(v.ok)
        self.assertFalse(v.compared_with_source)
        self.assertFalse(verify_world(str(self.root / "nowhere"), "1.12.2").ok)


class UuidRegressionTests(Base):
    BAD = "ent90796010a44d4941b4f37e92943337ce"

    def world(self, entities, tiles=()):
        raw = S.encode_tile_chunk(10, 0, 0, S.make_arrays(1), tail=S.tail_nbt(entities, tiles))
        return {"level.dat": S.make_level_dat(), "r.0.0.mcr": S.build_region({0: S.ps3_frame(raw)})}

    def out_entities(self, out):
        mca = pathlib.Path(out, "region", "r.0.0.mca").read_bytes()
        import zlib
        sec = struct.unpack_from(">I", mca, 0)[0] >> 8
        n = struct.unpack_from(">I", mca, sec * 4096)[0]
        return load_nbt(zlib.decompress(mca[sec * 4096 + 5:sec * 4096 + 4 + n]))[1]["Level"]["Entities"]

    def pig(self, **extra):
        from ps32java.nbt import Compound, Double, List
        return Compound(id="Pig", Pos=List([Double(3), Double(70), Double(4)], elem_type=6), **extra)

    def test_ent_uuid_string_becomes_uuidmost_uuidleast(self):
        _f, save = self.make(self.world([self.pig(UUID=self.BAD)]))
        rep, out = self.convert(save)
        e = self.out_entities(out)[0]
        self.assertNotIn("UUID", e)
        from ps32java.nbt import Long
        self.assertIs(type(e["UUIDMost"]), Long)
        self.assertEqual(e["UUIDMost"] & (2**64 - 1), 0x90796010a44d4941)
        self.assertEqual(e["UUIDLeast"] & (2**64 - 1), 0xb4f37e92943337ce)
        self.assertEqual(e["id"], "Pig")
        self.assertEqual(rep.skipped, 0)
        self.assertEqual(rep.converted, 1)
        v = verify_world(out, "1.12.2", save=save)
        self.assertTrue(v.ok, v.errors)
        self.assertEqual((v.stats["uuid_problems"], v.stats["entity_uuids_checked"]), (0, 1))

    def test_other_uuid_locations_and_references(self):
        from ps32java.nbt import Compound, Double, List, Long, TAG_COMPOUND
        ent = lambda h: "ent" + h
        a, b = "11" * 16, "22" * 16
        wolf = self.pig(UUID=ent(a), OwnerUUID=ent(b))
        wolf["id"] = "Wolf"
        rider = Compound(id="Zombie", UUID=ent(b), Pos=List([Double(1), Double(70), Double(1)], elem_type=6))
        carrier = self.pig(UUID=ent("33" * 16), Passengers=List([rider], elem_type=TAG_COMPOUND),
                           Leash=Compound(UUID=ent(a)))
        skull = Compound(id="Skull", x=16 * 0 + 1, y=64, z=1, Owner=Compound(Id=ent("44" * 16), Name="x"))
        from ps32java.nbt import Int
        skull["x"], skull["y"], skull["z"] = Int(1), Int(64), Int(1)
        _f, save = self.make(self.world([wolf, carrier], [skull]))
        rep, out = self.convert(save)
        ents = self.out_entities(out)
        w, c = ents
        self.assertEqual(w["OwnerUUID"], "22222222-2222-2222-2222-222222222222")
        self.assertEqual(c["Passengers"][0]["UUIDMost"], Long(0x2222222222222222))
        self.assertEqual(c["Leash"]["UUIDMost"], Long(0x1111111111111111))
        self.assertEqual(w["UUIDMost"], c["Leash"]["UUIDMost"])
        self.assertEqual(w["UUIDLeast"], c["Leash"]["UUIDLeast"])
        self.assertTrue(verify_world(out, "1.12.2", save=save).ok)
        self.assertFalse(find_uuid_problems(ents, "Entities"))

    def test_unparseable_uuid_keeps_entity_with_deterministic_uuid_and_reports(self):
        _f, save = self.make(self.world([self.pig(UUID="not-a-uuid-at-all")]))
        rep, out = self.convert(save)
        e = self.out_entities(out)[0]
        self.assertIn("UUIDMost", e)
        notes = rep.results[0].entity_notes
        self.assertTrue(any("is not a UUID" in k for k in notes), notes)
        _f2, save2 = self.make(self.world([self.pig(UUID="not-a-uuid-at-all")]), name="again")
        _rep2, out2 = self.convert(save2, out=str(self.root / "out2"))
        self.assertEqual(self.out_entities(out2)[0]["UUIDMost"], e["UUIDMost"])

    def test_duplicate_uuids_are_made_unique_not_dropped(self):
        a = self.pig(UUID=self.BAD)
        b = self.pig(UUID=self.BAD)
        _f, save = self.make(self.world([a, b]))
        rep, out = self.convert(save)
        e1, e2 = self.out_entities(out)
        self.assertNotEqual((e1["UUIDMost"], e1["UUIDLeast"]), (e2["UUIDMost"], e2["UUIDLeast"]))
        self.assertEqual(rep.results[0].entity_counts["entities kept"], 2)

    def test_writer_refuses_to_save_bad_uuid(self):
        from ps32java.chunks.decoder import decode_chunk
        from ps32java.conversion.blocks import TARGETS, convert_blocks
        from ps32java.conversion.entities import NbtCompatibilityError
        c = decode_chunk(S.encode_tile_chunk(10, 0, 0, S.make_arrays(1)))
        conv = convert_blocks(c, TARGETS["1.12.2"])
        with self.assertRaises(NbtCompatibilityError):
            java_writer.build_java_chunk(c, conv.blocks, conv.data, [self.pig(UUID=self.BAD)], [], [])

    def test_verifier_flags_a_world_that_still_has_the_bad_uuid(self):
        import zlib
        from ps32java.nbt.writer import write_nbt
        _f, save = self.make(self.world([self.pig(UUID=self.BAD)]))
        rep, out = self.convert(save)
        p = pathlib.Path(out, "region", "r.0.0.mca")
        data = bytearray(p.read_bytes())
        sec = struct.unpack_from(">I", data, 0)[0] >> 8
        n = struct.unpack_from(">I", data, sec * 4096)[0]
        nbt = load_nbt(zlib.decompress(bytes(data[sec * 4096 + 5:sec * 4096 + 4 + n])))[1]
        ent = nbt["Level"]["Entities"][0]
        del ent["UUIDMost"], ent["UUIDLeast"]
        ent["UUID"] = self.BAD
        comp = zlib.compress(write_nbt(nbt, ""))
        frame = struct.pack(">IB", len(comp) + 1, 2) + comp
        data[sec * 4096:sec * 4096 + len(frame)] = frame
        p.write_bytes(bytes(data))
        v = verify_world(out, "1.12.2")
        self.assertFalse(v.ok)
        self.assertTrue(any("invalid UUID" in e for e in v.errors))

    def test_output_from_older_converter_build_is_redone_on_rerun(self):
        _f, save = self.make(self.world([self.pig(UUID=self.BAD)]))
        rep, out = self.convert(save)
        st = pathlib.Path(out, "ps32java_state.json")
        state = json.loads(st.read_text("utf-8"))
        state["tool_version"] = "0.1.0"
        st.write_text(json.dumps(state))
        rep2 = convert_world(save, out, "1.12.2", log=LOG)
        self.assertEqual((rep2.regions_resumed, rep2.regions_written), (0, 1))
        self.assertTrue(verify_world(out, "1.12.2", save=save).ok)


class ResumeAndSafetyTests(Base):
    def test_rerun_after_crash_resumes_without_redoing_finished_regions(self):
        files = S.standard_world_files(10, 2)
        _f, save = self.make(files)
        real = java_writer.convert_region
        seen = []

        def flaky(gd, ref, profile, log, on_chunk=None, **kw):
            if (ref.dim, ref.rx, ref.rz) == ("DIM-1", 0, 0):
                raise RuntimeError("simulated crash")
            seen.append(ref.dim)
            return real(gd, ref, profile, log, on_chunk, **kw)

        out = str(self.root / "out")
        with mock.patch.object(java_writer, "convert_region", flaky):
            with self.assertRaises(RuntimeError):
                convert_world(save, out, "1.12.2", log=LOG)
        o = pathlib.Path(out)
        self.assertTrue((o / "region" / "r.0.0.mca").exists())
        self.assertFalse((o / "level.dat").exists(), "unfinished world must not look loadable")
        self.assertFalse(verify_world(out, "1.12.2").ok)

        counting = []

        def counting_real(gd, ref, profile, log, on_chunk=None, **kw):
            counting.append(ref.dim)
            return real(gd, ref, profile, log, on_chunk, **kw)

        with mock.patch.object(java_writer, "convert_region", counting_real):
            rep = convert_world(save, out, "1.12.2", log=LOG)
        self.assertEqual(sorted(counting), ["DIM-1", "DIM1"])
        self.assertEqual((rep.regions_resumed, rep.found, rep.converted), (1, 4, 4))
        self.assertTrue(rep.complete)
        self.assertTrue(verify_world(out, "1.12.2", save=save).ok)

    def test_partially_written_tmp_file_is_not_mistaken_for_result(self):
        _f, save = self.make(S.standard_world_files(10, 1))
        out = pathlib.Path(self.root, "out")
        (out / "region").mkdir(parents=True)
        with self.assertRaises(OutputDirectoryError):
            convert_world(save, str(out), "1.12.2", log=LOG)

    def test_output_directory_rules(self):
        folder, save = self.make(S.standard_world_files(10, 1))
        with self.assertRaises(OutputDirectoryError):
            convert_world(save, os.path.join(folder, "inside"), "1.12.2", log=LOG)
        with self.assertRaises(OutputDirectoryError):
            convert_world(save, folder, "1.12.2", log=LOG)
        with self.assertRaises(OutputDirectoryError):
            convert_world(save, str(self.root), "1.12.2", log=LOG)
        foreign = self.root / "foreign"
        foreign.mkdir()
        (foreign / "precious.txt").write_text("keep me")
        with self.assertRaises(OutputDirectoryError):
            convert_world(save, str(foreign), "1.12.2", log=LOG)
        self.assertEqual((foreign / "precious.txt").read_text(), "keep me")
        _rep, out = self.convert(save)
        _f2, other = self.make(S.standard_world_files(9, 1), name="other")
        with self.assertRaises(OutputDirectoryError):
            convert_world(other, out, "1.12.2", log=LOG)
        with self.assertRaises(OutputDirectoryError):
            convert_world(save, out, "1.8.9", log=LOG)

    def test_unsupported_target_rejected(self):
        _f, save = self.make(S.standard_world_files(10, 1))
        with self.assertRaises(ConversionError):
            convert_world(save, str(self.root / "o"), "1.20.4", log=LOG)

    def test_zip_input_converts_and_zip_is_unchanged(self):
        import zipfile
        folder = S.write_save_folder(str(self.root / "zsrc"), S.standard_world_files(10, 1))
        zp = self.root / "world.zip"
        with zipfile.ZipFile(zp, "w") as z:
            for n in os.listdir(folder):
                z.write(os.path.join(folder, n), n)
        before = hashlib.sha256(zp.read_bytes()).hexdigest()
        save = load_ps3_save(str(zp))
        rep, out = self.convert(save, out=str(self.root / "zout"))
        self.assertEqual(rep.converted, 3)
        self.assertEqual(hashlib.sha256(zp.read_bytes()).hexdigest(), before)
        self.assertTrue(verify_world(out, "1.12.2", save=save).ok)


if __name__ == "__main__":
    unittest.main()
