"""Headless displays and test tiers (shared with the Automatall manager's tests/headless.py), so test runs never open windows on your screen.

`run_tests.py` starts private displays with `displays()` and tells the tests
about them through environment variables; `toolkit_env()` turns those into the
environment a GTK 3, GTK 4, Qt, pygame or Tk program needs to draw off screen:

- Xvfb, when installed, serves every toolkit (it is the only option for Tk);
- otherwise GTK uses Broadway (gtk4-broadwayd / broadwayd draw into a local
  web server nobody looks at), Qt its offscreen platform, and SDL its dummy driver.

To run any program the same way (it draws, but nowhere you can see):

    python3 tests/headless.py gtk4 -- uv run musiqiya

Tests are grouped in tiers; a plain `python -m unittest` runs only "unit":
- unit:        fast, no windows, nothing installed
- gui:         drive real windows on the headless displays
- integration: real `uv tool install`s into a throwaway sandbox (minutes)
"""
from __future__ import annotations

import contextlib
import os
import shutil
import socket
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from typing import Iterator, MutableMapping

_ORIG_SUFFIX = "_VSCODE_SNAP_ORIG"
_KEEP = {"PATH"}


def unsnap(environ: MutableMapping[str, str] = os.environ) -> list[str]:
    """Remove snap-injected values from `environ`; returns the names changed."""
    if "SNAP" not in environ:
        return []
    snap_dirs = [environ[k] for k in ("SNAP", "SNAP_USER_DATA", "SNAP_USER_COMMON", "SNAP_DATA", "SNAP_COMMON")
                 if environ.get(k)]
    real_home = environ.get("SNAP_REAL_HOME")
    changed = []

    for name in list(environ):
        if name.endswith(_ORIG_SUFFIX) or name in _KEEP or name.startswith("SNAP"):
            continue
        value = environ[name]
        if not any(d in value for d in snap_dirs):
            continue
        original = environ.get(name + _ORIG_SUFFIX)
        if original:
            environ[name] = original
        elif name == "HOME" and real_home:
            environ[name] = real_home
        else:
            del environ[name]
        changed.append(name)

    for name in list(environ):
        if name.startswith("SNAP") or name.endswith(_ORIG_SUFFIX) or name.startswith("GIO_LAUNCHED_DESKTOP_FILE"):
            del environ[name]
            changed.append(name)
    return changed


TIERS_VAR = "AUTOMATALL_TEST_TIERS"
X_DISPLAY_VAR = "AUTOMATALL_TEST_X_DISPLAY"
BROADWAY_VARS = {"gtk3": "AUTOMATALL_TEST_BROADWAY_GTK3", "gtk4": "AUTOMATALL_TEST_BROADWAY_GTK4"}
_BROADWAY_DAEMONS = {"gtk3": "broadwayd", "gtk4": "gtk4-broadwayd"}


def tiers() -> set[str]:
    return set(filter(None, (os.environ.get(TIERS_VAR) or "unit").split(",")))


def tier(name: str):
    """Skip the test (class) unless the runner enabled this tier."""
    return unittest.skipUnless(name in tiers(), f"{name} tier: run with `python3 run_tests.py`")


def toolkit_of(system_dependencies: list[str]) -> str | None:
    """The GUI toolkit an app uses, from the names of its system dependencies."""
    names = set(system_dependencies)
    return "gtk4" if "gtk4" in names else "gtk3" if "gtk3" in names else None


def toolkit_env(toolkit: str | None, base: dict[str, str] | None = None) -> dict[str, str]:
    """Environment that sends `toolkit`'s windows to the private displays, never to yours."""
    env = dict(os.environ if base is None else base)
    private = env.get(X_DISPLAY_VAR) or any(env.get(var) for var in BROADWAY_VARS.values())
    if not private and "gui" not in set((env.get(TIERS_VAR) or "").split(",")):
        return env  # unit tier, no private display: nothing draws
    if env.get("AUTOMATALL_TEST_SHOW") == "1":
        return env  # `run_tests.py --show`: the real display, on purpose
    env.pop("WAYLAND_DISPLAY", None)
    x_display = env.get(X_DISPLAY_VAR)
    if x_display:
        env["DISPLAY"] = x_display
        env["GDK_BACKEND"] = "x11"
    else:
        env.pop("DISPLAY", None)
        if toolkit in BROADWAY_VARS and env.get(BROADWAY_VARS[toolkit]):
            env["GDK_BACKEND"] = "broadway"
            env["BROADWAY_DISPLAY"] = env[BROADWAY_VARS[toolkit]]
    env.update({
        "QT_QPA_PLATFORM": "offscreen",
        "SDL_VIDEODRIVER": "dummy",
        "SDL_AUDIODRIVER": "dummy",
        "GDK_DEBUG": "no-portals",       # portals would show dialogs on your desktop
        "NO_AT_BRIDGE": "1",
        "GTK_A11Y": "none",
        "GSETTINGS_BACKEND": "memory",
    })
    return env


def _free_display(base_port: int = 8080, start: int = 60) -> int:
    """A display number whose Broadway web port (base_port + n) is free."""
    for n in range(start, start + 200):
        with socket.socket() as s:
            if s.connect_ex(("127.0.0.1", base_port + n)) != 0:
                return n
    raise RuntimeError("no free Broadway display number")


def _start_broadway(daemon: str, runtime_dir: Path, after: int = 0) -> tuple[subprocess.Popen, int]:
    # Distinct numbers per daemon: two daemons on one number share a socket name
    number = _free_display(start=max(60, after + 1))
    env = {**os.environ, "XDG_RUNTIME_DIR": str(runtime_dir)}
    proc = subprocess.Popen([daemon, "--address", "127.0.0.1", f":{number}"], env=env,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    assert proc.stdout is not None
    line = proc.stdout.readline()  # "Listening on ..." once it accepts clients
    time.sleep(0.3)  # it can still fail to bind its web port right after that line
    if "Listening" not in line or proc.poll() is not None:
        proc.kill()
        raise RuntimeError(f"{daemon} did not start: {line.strip()}")
    return proc, number


def _start_xvfb() -> tuple[subprocess.Popen, str]:
    read_fd, write_fd = os.pipe()
    proc = subprocess.Popen(["Xvfb", "-displayfd", str(write_fd), "-screen", "0", "1280x800x24", "-nolisten", "tcp"],
                            pass_fds=(write_fd,), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    os.close(write_fd)
    with os.fdopen(read_fd) as f:
        number = f.readline().strip()
    if not number:
        proc.kill()
        raise RuntimeError("Xvfb did not start")
    return proc, f":{number}"


@contextlib.contextmanager
def displays() -> Iterator[tuple[dict[str, str], list[str]]]:
    """Start the private displays; yields (environment additions, notes for the user)."""
    procs: list[subprocess.Popen] = []
    env: dict[str, str] = {}
    notes: list[str] = []
    runtime_dir = Path(tempfile.mkdtemp(prefix="automatall-test-runtime-"))
    os.chmod(runtime_dir, 0o700)
    env["XDG_RUNTIME_DIR"] = str(runtime_dir)
    try:
        if shutil.which("Xvfb"):
            proc, display = _start_xvfb()
            procs.append(proc)
            env[X_DISPLAY_VAR] = display
        else:
            last = 0
            for toolkit, daemon in _BROADWAY_DAEMONS.items():
                if shutil.which(daemon):
                    proc, last = _start_broadway(daemon, runtime_dir, after=last)
                    procs.append(proc)
                    env[BROADWAY_VARS[toolkit]] = f":{last}"
                else:
                    notes.append(f"{daemon} not found: {toolkit.upper()} GUI tests are skipped")
            notes.append("Xvfb not installed: the manager's Tk GUI tests are skipped "
                         "(sudo apt install xvfb)")
        yield env, notes
    finally:
        for proc in procs:
            proc.terminate()
        for proc in procs:
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
        shutil.rmtree(runtime_dir, ignore_errors=True)


def main(argv: list[str] | None = None) -> int:
    """`python -m tests.headless <toolkit> -- <command…>`: run a command on private displays."""
    import sys
    args = list(sys.argv[1:] if argv is None else argv)
    if "--" not in args or args.index("--") != 1:
        print("usage: python -m tests.headless gtk3|gtk4|qt|tk|none -- command [args…]", file=sys.stderr)
        return 2
    toolkit, command = args[0], args[2:]
    unsnap()
    with displays() as (display_env, _notes):
        env = toolkit_env(None if toolkit == "none" else toolkit, {**os.environ, **display_env})
        assert "WAYLAND_DISPLAY" not in env and env.get("DISPLAY") in (None, env.get(X_DISPLAY_VAR)), \
            "refusing to run with access to your screen"
        bus = ["dbus-run-session", "--"] if shutil.which("dbus-run-session") else []
        return subprocess.run(bus + command, env=env).returncode


if __name__ == "__main__":
    raise SystemExit(main())
