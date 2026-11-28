import sys
import time
from pathlib import Path

from .chunks import ChunkDecodeError
from .conversion.blocks import DEFAULT_TARGET, TARGETS
from .conversion.java_writer import ConversionError, convert_world
from .ps3.gamedata import GameDataError
from .ps3.save_parser import AmbiguousSave, SaveStructureError, load_ps3_save
from .validation.analyzer import analyze_save
from .validation.verifier import verify_world

BANNER = "PS32JAVA\nPS3 TO JAVA EDITION"
MENU = """\
[1] Select PS3 save
[2] Analyze save
[3] Select output directory
[4] Select Java target version
[5] Convert world
[6] Verify converted world
[7] Exit"""


class Progress:

    def __init__(self, out, label):
        self.out = out
        self.label = label
        self.last = 0.0
        self.last_pct = -1
        self.tty = hasattr(out, "isatty") and out.isatty()

    def __call__(self, done, total, text=""):
        total = max(total, 1)
        pct = int(done * 100 / total)
        now = time.time()
        final = done >= total
        if self.tty:
            if now - self.last < 0.1 and not final:
                return
            self.last = now
            filled = pct * 30 // 100
            self.out.write(f"\r{self.label} [{'#' * filled}{'.' * (30 - filled)}] "
                           f"{pct:3d}% {done}/{total} {text[:28]:<28}")
            if final:
                self.out.write("\n")
            self.out.flush()
        elif pct // 10 != self.last_pct // 10 or final:
            self.last_pct = pct
            self.out.write(f"{self.label}: {pct}% ({done}/{total})\n")


class Session:
    def __init__(self, log, log_path, input_fn=input, out=None):
        self.log = log
        self.log_path = log_path
        self.input = input_fn
        self.out = out or sys.stdout
        self.save = None
        self.save_path = None
        self.out_dir = None
        self.target = DEFAULT_TARGET
        self.last_report = None

    def say(self, text=""):
        self.out.write(text + "\n")
        self.out.flush()

    def ask(self, prompt):
        self.out.write(prompt)
        self.out.flush()
        return self.input("").strip().strip('"')

    def select_save(self, path=None):
        path = path or self.ask("Path to PS3 save (ZIP, save folder or GAMEDATA file): ")
        if not path:
            return False
        try:
            try:
                save = load_ps3_save(path)
            except AmbiguousSave as amb:
                self.say("Several GAMEDATA files were found:")
                for i, c in enumerate(amb.candidates, 1):
                    self.say(f"  [{i}] {c}")
                pick = self.ask("Choose number: ")
                if not pick.isdigit() or not 1 <= int(pick) <= len(amb.candidates):
                    self.say("Cancelled.")
                    return False
                save = load_ps3_save(path, amb.candidates[int(pick) - 1])
        except (SaveStructureError, GameDataError, OSError) as exc:
            self.say(f"ERROR: {exc}")
            self.log.error("select save failed: %s", exc)
            return False
        self.save, self.save_path = save, path
        gd = save.gamedata
        self.say(f"Loaded: {save.gamedata_path}")
        self.say(f"  Name: {save.title or '(none)'}   Container: {gd.num_entries} files, "
                 f"save version {gd.save_version}")
        for w in save.warnings:
            self.say(f"  WARNING: {w}")
        self.log.info("Selected save %s (%s), %d entries, save version %d",
                      path, save.kind, gd.num_entries, gd.save_version)
        return True

    def need_save(self):
        if self.save is None:
            self.say("Select a PS3 save first ([1]).")
            return False
        return True

    def analyze(self):
        if not self.need_save():
            return None
        rep = analyze_save(self.save, progress=Progress(self.out, "Analyzing"))
        for line in rep.lines():
            self.say(line)
            self.log.info("ANALYSIS: %s", line)
        return rep

    def select_output(self, path=None):
        path = path or self.ask("Output directory (new or empty folder): ")
        if not path:
            return False
        self.out_dir = str(Path(path).expanduser())
        self.say(f"Output directory: {self.out_dir}")
        self.log.info("Output directory: %s", self.out_dir)
        return True

    def select_target(self, choice=None):
        names = list(TARGETS)
        self.say("Java target version (1.13+ block flattening is NOT supported):")
        for i, n in enumerate(names, 1):
            self.say(f"  [{i}] {n}" + ("  (default)" if n == DEFAULT_TARGET else ""))
        choice = choice or self.ask("Choose number: ")
        if choice.isdigit() and 1 <= int(choice) <= len(names):
            self.target = names[int(choice) - 1]
        elif choice in TARGETS:
            self.target = choice
        else:
            self.say("Unchanged.")
            return False
        self.say(f"Target: Java {self.target}")
        self.log.info("Target: %s", self.target)
        return True

    def convert(self):
        if not self.need_save():
            return None
        if not self.out_dir:
            self.say("Select an output directory first ([3]).")
            return None
        self.say(f"Converting to Java {self.target} -> {self.out_dir}")
        try:
            rep = convert_world(self.save, self.out_dir, self.target,
                                progress=Progress(self.out, "Converting"), log=self.log)
        except ConversionError as exc:
            self.say(f"\nERROR: {exc}")
            self.say("The source save was not modified. After fixing the cause, run "
                     "[5] again: finished regions are kept and not redone.")
            self.log.error("conversion failed: %s", exc)
            return None
        except Exception as exc:
            self.say(f"\nUNEXPECTED ERROR: {type(exc).__name__}: {exc}")
            self.say("Run [5] again to resume. Details are in the log.")
            self.log.exception("unexpected conversion failure")
            return None
        self.last_report = rep
        self.print_report(rep)
        return rep

    def print_report(self, rep):
        say = self.say
        say("")
        say(f"Chunks found     : {rep.found}")
        say(f"Chunks converted : {rep.converted}")
        say(f"Chunks skipped   : {rep.skipped}" + ("   <-- DATA NOT CONVERTED" if rep.skipped else ""))
        say(f"Region files     : {rep.regions_written} written, {rep.regions_resumed} reused from an earlier run")
        for fmt, n in sorted(rep.formats.items()):
            say(f"  format {fmt}: {n}")
        if rep.blocks_replaced:
            say(f"Blocks replaced by air (id unknown to Java {rep.target}): "
                + ", ".join(f"id {k} x{v}" for k, v in sorted(rep.blocks_replaced.items())))
        if rep.data_loss_total:
            say(f"DATA LOSS entries: {rep.data_loss_total} (see log / {out_name(rep)})")
        if rep.not_converted_files:
            say("Not converted (outside scope): "
                + ", ".join(f"{k} x{v}" for k, v in sorted(rep.not_converted_files.items())))
        for e in rep.errors[:10]:
            say(f"  skipped: {e['region']} {e.get('chunk', '')} - {e['message']}")
        if len(rep.errors) > 10:
            say(f"  ... {len(rep.errors) - 10} more skipped chunk(s) in the log")
        say("Result: " + ("COMPLETE" if rep.complete else "INCOMPLETE - some data was not converted"))
        say(f"Log file: {self.log_path}")
        for line in (f"REPORT chunks found={rep.found} converted={rep.converted} "
                     f"skipped={rep.skipped} data_loss={rep.data_loss_total}",):
            self.log.info(line)

    def verify(self):
        if not self.out_dir:
            self.say("Select an output directory first ([3]).")
            return None
        rep = verify_world(self.out_dir, self.target, save=self.save,
                           progress=Progress(self.out, "Verifying"))
        for line in rep.lines():
            self.say(line)
            self.log.info("VERIFY: %s", line)
        return rep

    def run(self):
        self.say(BANNER)
        while True:
            self.say("")
            self.say(MENU)
            self.say(f"(save: {self.save.gamedata_path if self.save else '-'} | "
                     f"output: {self.out_dir or '-'} | target: Java {self.target})")
            try:
                choice = self.ask("> ")
            except EOFError:
                return 0
            if choice == "1":
                self.select_save()
            elif choice == "2":
                self.analyze()
            elif choice == "3":
                self.select_output()
            elif choice == "4":
                self.select_target()
            elif choice == "5":
                self.convert()
            elif choice == "6":
                self.verify()
            elif choice == "7":
                return 0
            else:
                self.say("Enter a number from 1 to 7.")


def out_name(rep):
    return "ps32java_report.json"
