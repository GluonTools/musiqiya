"""Run Musiqiya's tests, the GUI ones on a private headless display: never on your screen.

    python3 run_tests.py            # unit + GUI tests
    python3 run_tests.py --no-gui   # only the fast ones, no display needed
    python3 run_tests.py --show     # GUI tests on your real display, to watch them
    python3 run_tests.py -v         # print the tests' output, not only failures'
    python3 run_tests.py --packaged build/deb   # the desktop app as packaging/build_deb.py packed it,
                                                # with the system's Python and PyGObject

GUI tests need Xvfb, or GTK's Broadway daemon (gtk4-broadwayd); see tests/headless.py.
"""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from tests.headless import TIERS_VAR, displays, toolkit_env, unsnap  # noqa: E402

# (name, uv project folder, tests folder, toolkit)
SUITES = [
    ("musiqiya", ".", "tests", "gtk4"),
    ("phone app", "mobile", "mobile/tests", None),     # the phone app has its own environment
]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--no-gui", action="store_true", help="skip the GUI tests")
    parser.add_argument("--show", action="store_true", help="run GUI tests on your real display")
    parser.add_argument("-v", "--verbose", action="store_true", help="print the tests' output")
    parser.add_argument("--packaged", type=Path, metavar="FOLDER", help="test the unpacked .deb in FOLDER (/ if installed)")
    args = parser.parse_args()

    unsnap()
    if not args.packaged and not shutil.which("uv"):
        sys.exit("uv is not on PATH: https://docs.astral.sh/uv/")
    tier_names = ["unit"] + ([] if args.no_gui else ["gui"])
    base_env = {**os.environ, TIERS_VAR: ",".join(tier_names), "PYTHONUNBUFFERED": "1"}
    bus = ["dbus-run-session", "--"] if shutil.which("dbus-run-session") else []

    with displays() if not args.show and "gui" in tier_names else _nothing() as (display_env, notes):
        base_env.update(display_env)
        if args.show:
            base_env["AUTOMATALL_TEST_SHOW"] = "1"
        for note in notes:
            print(f"note: {note}")
        failed = False
        suites = SUITES
        if args.packaged:
            suites = SUITES[:1]
            base_env["PYTHONPATH"] = str(args.packaged.resolve() / "usr/lib/musiqiya/lib")
        for name, project, tests, toolkit in suites:
            print(f"== {name}", flush=True)
            started = time.monotonic()
            python = ["/usr/bin/python3"] if args.packaged else ["uv", "run", "--quiet", "--project", project, "python"]
            command = [*python, "-m", "unittest", "discover", "-s", tests]
            proc = subprocess.run(bus + command, cwd=ROOT, env=toolkit_env(toolkit, base_env),
                                  stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
            if args.verbose or proc.returncode:
                print(proc.stdout.rstrip())
            last = [line for line in proc.stdout.splitlines() if line.startswith(("OK", "FAILED"))]
            print(f"   {last[-1] if last else proc.returncode}  [{time.monotonic() - started:.0f}s]", flush=True)
            failed |= proc.returncode != 0
    return 1 if failed else 0


class _nothing:
    def __enter__(self):
        return {}, []

    def __exit__(self, *exc):
        return False


if __name__ == "__main__":
    sys.exit(main())
