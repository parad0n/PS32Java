import io
import pathlib
import tempfile
import unittest

from ps32java.main import main
from tests import support as S


def scripted(answers):
    it = iter(answers)

    def fake(prompt=""):
        try:
            return next(it)
        except StopIteration:
            raise EOFError
    return fake


class CliTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = pathlib.Path(self.tmp.name)
        self.save = S.write_save_folder(str(self.root / "save"), S.standard_world_files(10, 2), "CLI World")
        self.logs = str(self.root / "logs")

    def run_menu(self, answers):
        out = io.StringIO()
        code = main(["--log-dir", self.logs], input_fn=scripted(answers), out=out)
        return code, out.getvalue()

    def test_menu_text_matches_spec(self):
        code, text = self.run_menu(["7"])
        self.assertEqual(code, 0)
        for line in ("PS32JAVA", "PS3 TO JAVA EDITION", "[1] Select PS3 save",
                     "[2] Analyze save", "[3] Select output directory",
                     "[4] Select Java target version", "[5] Convert world",
                     "[6] Verify converted world", "[7] Exit"):
            self.assertIn(line, text)

    def test_full_session_select_analyze_convert_verify(self):
        out_dir = str(self.root / "out")
        code, text = self.run_menu(["1", self.save, "2", "3", out_dir, "4", "3", "5", "6", "7"])
        self.assertEqual(code, 0)
        self.assertIn("Loaded:", text)
        self.assertIn("tile-storage v10", text)
        self.assertIn("TOTAL chunks    : 4 found", text)
        self.assertIn("Target: Java 1.12.2", text)
        self.assertIn("Chunks converted : 4", text)
        self.assertIn("Result: COMPLETE", text)
        self.assertIn("RESULT: OK", text)
        self.assertIn("Converting: 100%", text)
        self.assertTrue((self.root / "out" / "level.dat").exists())
        logs = list(pathlib.Path(self.logs).glob("ps32java_*.log"))
        self.assertEqual(len(logs), 1)
        content = logs[0].read_text("utf-8")
        self.assertIn("Selected save", content)
        self.assertIn("Done: 4/4 chunks converted", content)

    def test_errors_are_shown_and_logged_and_menu_continues(self):
        code, text = self.run_menu(["1", str(self.root / "missing"), "5", "2", "9", "7"])
        self.assertEqual(code, 0)
        self.assertIn("ERROR: path does not exist", text)
        self.assertIn("Select a PS3 save first", text)
        self.assertIn("Enter a number from 1 to 7", text)
        log = next(pathlib.Path(self.logs).glob("*.log")).read_text("utf-8")
        self.assertIn("select save failed", log)

    def test_decode_errors_printed_after_conversion(self):
        frames = {0: S.ps3_frame(S.encode_v12_stub(0, 0)),
                  1: S.ps3_frame(S.encode_tile_chunk(10, 1, 0, S.make_arrays(1)))}
        save = S.write_save_folder(str(self.root / "s2"), {
            "level.dat": S.make_level_dat(), "r.0.0.mcr": S.build_region(frames)})
        out = io.StringIO()
        code = main(["--log-dir", self.logs, "--save", save, "--out", str(self.root / "o2"),
                     "--convert", "--verify"], out=out)
        text = out.getvalue()
        self.assertEqual(code, 1)
        self.assertIn("Chunks skipped   : 1", text)
        self.assertIn("DATA NOT CONVERTED", text)
        self.assertIn("version 12", text)
        self.assertIn("INCOMPLETE", text)

    def test_verify_only_without_source(self):
        out = io.StringIO()
        main(["--log-dir", self.logs, "--save", self.save, "--out", str(self.root / "o4"), "--convert"], out=io.StringIO())
        code = main(["--log-dir", self.logs, "--out", str(self.root / "o4"), "--verify"], out=out)
        self.assertEqual(code, 0)
        self.assertIn("Entity UUIDs checked", out.getvalue())
        self.assertIn("RESULT: OK", out.getvalue())

    def test_scripted_flags_return_codes(self):
        out = io.StringIO()
        ok = main(["--log-dir", self.logs, "--save", self.save, "--out", str(self.root / "o3"),
                   "--analyze", "--convert", "--verify"], out=out)
        self.assertEqual(ok, 0)
        self.assertEqual(main(["--log-dir", self.logs, "--save", str(self.root / "none"), "--analyze"],
                              out=io.StringIO()), 2)


if __name__ == "__main__":
    unittest.main()
