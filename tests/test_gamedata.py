import hashlib
import os
import pathlib
import tempfile
import unittest
import zipfile

from ps32java.ps3.gamedata import (GameDataError, classify_region_name,
                                      parse_gamedata)
from ps32java.ps3.save_parser import (AmbiguousSave, SaveStructureError,
                                         load_ps3_save, parse_param_sfo)
from tests import support as S


def sha(path):
    return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()


class GameDataTests(unittest.TestCase):
    def test_parse_header_table_and_regions(self):
        files = S.standard_world_files()
        gd = parse_gamedata(S.build_gamedata(files, save_version=9, original=7))
        self.assertEqual((gd.save_version, gd.original_save_version), (9, 7))
        self.assertEqual([e.name for e in gd.entries], list(files))
        self.assertEqual(gd.read(gd.find("LEVEL.DAT")), files["level.dat"])
        regs = {(r.dim, r.rx, r.rz) for r in gd.regions()}
        self.assertEqual(regs, {("", 0, 0), ("DIM-1", 0, 0), ("DIM1", 0, 0)})
        self.assertEqual(gd.warnings, [])

    def test_region_name_classification(self):
        self.assertEqual(classify_region_name("r.-1.2.mcr"), ("", -1, 2))
        self.assertEqual(classify_region_name("DIM-1r.0.0.mcr"), ("DIM-1", 0, 0))
        self.assertEqual(classify_region_name("DIM1/r.3.-4.mcr"), ("DIM1", 3, -4))
        self.assertIsNone(classify_region_name("players/r.0.0.dat"))
        self.assertIsNone(classify_region_name("level.dat"))

    def test_rejects_garbage_and_encrypted_looking_data(self):
        with self.assertRaises(GameDataError):
            parse_gamedata(b"short")
        with self.assertRaises(GameDataError) as cm:
            parse_gamedata(os.urandom(5000))
        self.assertIn("encrypted", str(cm.exception))

    def test_little_endian_container_is_named(self):
        be = S.build_gamedata({"level.dat": b"abc"})
        import struct
        fto, ne = struct.unpack_from(">II", be, 0)
        le = struct.pack("<IIhh", fto, ne, 9, 9) + be[12:]
        with self.assertRaises(GameDataError) as cm:
            parse_gamedata(le)
        self.assertIn("little-endian", str(cm.exception))

    def test_entry_outside_body_is_flagged_not_trusted(self):
        raw = bytearray(S.build_gamedata({"a.bin": b"12345"}))
        import struct
        fto = struct.unpack_from(">I", raw, 0)[0]
        struct.pack_into(">I", raw, fto + 128, 999999)
        gd = parse_gamedata(bytes(raw))
        self.assertFalse(gd.entries[0].valid)
        with self.assertRaises(GameDataError):
            gd.read(gd.entries[0])
        self.assertTrue(gd.warnings)

    def test_param_sfo(self):
        self.assertEqual(parse_param_sfo(S.make_param_sfo("Hello")).get("SUB_TITLE"), "Hello")
        self.assertEqual(parse_param_sfo(b"junk"), {})


class SaveParserTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.files = S.standard_world_files(n_overworld=1)

    def test_folder_zip_and_file_inputs(self):
        folder = S.write_save_folder(os.path.join(self.tmp.name, "NPEB01899--X"), self.files, "Island")
        s1 = load_ps3_save(folder)
        self.assertEqual((s1.kind, s1.title, s1.has_thumb), ("folder", "Island", True))
        s3 = load_ps3_save(os.path.join(folder, "GAMEDATA"))
        self.assertEqual(s3.kind, "file")
        zp = os.path.join(self.tmp.name, "save.zip")
        with zipfile.ZipFile(zp, "w") as z:
            for n in os.listdir(folder):
                z.write(os.path.join(folder, n), f"NPEB01899--X/{n}")
        s2 = load_ps3_save(zp)
        self.assertEqual((s2.kind, s2.title), ("zip", "Island"))
        self.assertEqual(s2.gamedata.entries[0].name, s1.gamedata.entries[0].name)

    def test_source_files_never_modified(self):
        folder = S.write_save_folder(os.path.join(self.tmp.name, "save"), self.files)
        before = {n: (sha(os.path.join(folder, n)), os.stat(os.path.join(folder, n)).st_mtime_ns)
                  for n in os.listdir(folder)}
        load_ps3_save(folder)
        after = {n: (sha(os.path.join(folder, n)), os.stat(os.path.join(folder, n)).st_mtime_ns)
                 for n in os.listdir(folder)}
        self.assertEqual(before, after)
        self.assertEqual(sorted(os.listdir(folder)), ["GAMEDATA", "PARAM.SFO", "THUMB"])

    def test_missing_gamedata_and_missing_path(self):
        empty = os.path.join(self.tmp.name, "empty")
        os.makedirs(empty)
        with self.assertRaises(SaveStructureError):
            load_ps3_save(empty)
        with self.assertRaises(SaveStructureError):
            load_ps3_save(os.path.join(self.tmp.name, "nope"))

    def test_nested_and_ambiguous(self):
        root = os.path.join(self.tmp.name, "pack")
        S.write_save_folder(os.path.join(root, "one", "A"), self.files, "A")
        s = load_ps3_save(root)
        self.assertEqual(s.title, "A")
        S.write_save_folder(os.path.join(root, "two", "B"), self.files, "B")
        with self.assertRaises(AmbiguousSave) as cm:
            load_ps3_save(root)
        self.assertEqual(len(cm.exception.candidates), 2)
        self.assertEqual(load_ps3_save(root, cm.exception.candidates[1]).title, "B")

    def test_invalid_gamedata_reports_reason(self):
        d = os.path.join(self.tmp.name, "bad")
        os.makedirs(d)
        pathlib.Path(d, "GAMEDATA").write_bytes(os.urandom(4096))
        with self.assertRaises(GameDataError):
            load_ps3_save(d)


if __name__ == "__main__":
    unittest.main()
