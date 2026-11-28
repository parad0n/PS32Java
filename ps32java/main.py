import argparse
import sys
from pathlib import Path

from .cli import Session
from .conversion.blocks import DEFAULT_TARGET, TARGETS
from .logutil import setup_logging


def build_parser():
    p = argparse.ArgumentParser(
        prog="ps32java",
        description="PS3 Minecraft Legacy Console Edition -> Java Edition converter")
    p.add_argument("--save", help="PS3 save: ZIP, save folder or GAMEDATA file")
    p.add_argument("--out", help="output directory (new or empty)")
    p.add_argument("--target", default=DEFAULT_TARGET, choices=list(TARGETS))
    p.add_argument("--log-dir", help="where log files go (default: ./logs)")
    p.add_argument("--analyze", action="store_true")
    p.add_argument("--convert", action="store_true")
    p.add_argument("--verify", action="store_true")
    return p


def main(argv=None, input_fn=input, out=None):
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    args = build_parser().parse_args(argv)
    log_dir = Path(args.log_dir) if args.log_dir else Path.cwd() / "logs"
    log, log_path = setup_logging(log_dir)
    sess = Session(log, log_path, input_fn=input_fn, out=out)
    sess.target = args.target
    if not (args.analyze or args.convert or args.verify):
        if args.save:
            sess.select_save(args.save)
        if args.out:
            sess.select_output(args.out)
        return sess.run()

    if args.verify and not (args.analyze or args.convert) and args.out and not args.save:
        sess.select_output(args.out)
        vr = sess.verify()
        return 0 if vr is not None and vr.ok else 4
    if not args.save or not sess.select_save(args.save):
        return 2
    code = 0
    if args.out:
        sess.select_output(args.out)
    if args.analyze:
        rep = sess.analyze()
        if rep is not None and rep.errors_total:
            code = 1
    if args.convert:
        rep = sess.convert()
        if rep is None:
            return 3
        if not rep.complete:
            code = 1
    if args.verify:
        vr = sess.verify()
        if vr is None or not vr.ok:
            code = 4
    return code


if __name__ == "__main__":
    sys.exit(main())
