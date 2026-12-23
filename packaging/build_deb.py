"""Build the .deb that installs Musiqiya on its own (Ubuntu 24.04 or newer, Debian 13 or newer).

    python3 packaging/build_deb.py           # builds dist/musiqiya_<version>_amd64.deb
    python3 packaging/build_deb.py --check   # builds it, then runs the packaged app on a private display
    python3 packaging/build_deb.py --with-yt-dlp   # names yt-dlp's version in the package's (for build_apt.py)
    python3 packaging/build_deb.py --check-installed   # the same check on the installed package

GTK, libadwaita and PyGObject are the system's own: apt installs them with the
package. What Debian does not have (or has too old) is copied into
/usr/lib/musiqiya/lib, so nothing is downloaded or compiled when installing.
Needs uv and dpkg-deb; no root.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "packaging")]

from build_apt import full_version  # noqa: E402

NAME = "Musiqiya"
PACKAGE = "musiqiya"                # also the command
APP_ID = "io.github.agussomacal.Musiqiya"   # same as musiqiya.app.APP_ID
ENTRY = "musiqiya.cli"
SUMMARY = "Search YouTube for music, download it and see what you listen to most"
DESCRIPTION = """ Finds music on YouTube, downloads the sound only and plays it from your own
 files. Keeps stars, tags and playlists with the music, and shows what you
 listen to most and the data saved compared to streaming."""
SECTION = "sound"
MENU = """Categories=AudioVideo;Audio;Player;
Keywords=music;youtube;download;audio;"""
ARCHITECTURE = "amd64"
FROM_APT = ["pygobject", "brotli"]      # not bundled: apt installs them (DEPENDS)
UV_ARGS = ["--only-binary", ":all:", "--no-binary", "automatall-musiqiya",
           "--python-platform", "x86_64-manylinux_2_28"]
DEPENDS = ["python3 (>= 3.12)", "python3-gi", "python3-brotli", "gir1.2-gtk-4.0 (>= 4.12)", "gir1.2-adw-1 (>= 1.5)",
           "ffmpeg", "libgtk-4-media-gstreamer", "gstreamer1.0-plugins-good"]
RECOMMENDS = ["gstreamer1.0-libav", "xdg-user-dirs"]    # AAC (.m4a) sound; the localized Music folder
BUNDLED_NOTE = "  deno (in /usr/lib/musiqiya/bin): MIT, https://github.com/denoland/deno\n"
CHECK = """
import subprocess
import Cryptodome.Cipher.AES, certifi, mutagen, requests, websockets, yt_dlp, yt_dlp_ejs
from musiqiya.youtube import YouTube
deno = YouTube().deno
assert deno, 'Deno not found'
print(subprocess.run([deno, '--version'], check=True, capture_output=True, text=True).stdout.splitlines()[0])
print('yt-dlp', yt_dlp.version.__version__)
"""


def arrange(home: Path) -> None:
    (home / "bin").mkdir()
    shutil.move(home / "lib" / "bin" / "deno", home / "bin" / "deno")   # where youtube.find_deno looks
    for tools in ("bin", "share"):      # the bundled packages' command-line tools and their manuals
        shutil.rmtree(home / "lib" / tools)


def version() -> str:
    return re.search(r'^version = "(.+)"', (ROOT / "pyproject.toml").read_text(), re.M).group(1)


def yt_dlp_version(lib: Path) -> str:
    [info] = lib.glob("yt_dlp-*.dist-info")
    return info.name.removeprefix("yt_dlp-").removesuffix(".dist-info")


def bundle(lib: Path) -> None:
    """The app and the Python packages it needs, except those apt provides."""
    with tempfile.TemporaryDirectory() as tmp:
        overrides = Path(tmp) / "overrides.txt"
        overrides.write_text("".join(f"{name}; sys_platform == 'never'\n" for name in FROM_APT))
        subprocess.run(["uv", "pip", "install", "--quiet", "--target", str(lib), "--overrides", str(overrides),
                        "--python", "/usr/bin/python3", "--link-mode", "copy",
                        *UV_ARGS, str(ROOT)], check=True)
    # Compiled for one Python version only; these packages also work without
    # them, and so the same .deb serves every Python 3.
    for compiled in lib.rglob("*.cpython-*.so"):
        compiled.unlink()
    for cache in list(lib.rglob("__pycache__")):
        shutil.rmtree(cache)
    for lock in lib.glob(".lock"):
        lock.unlink()
    for record in lib.glob("*.dist-info/direct_url.json"):     # paths of the build machine
        record.unlink()


def write(path: Path, text: str, mode: int = 0o644) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    path.chmod(mode)


def build(with_yt_dlp: bool = False) -> Path:
    tree = ROOT / "build" / "deb"
    shutil.rmtree(tree, ignore_errors=True)
    home = tree / "usr" / "lib" / PACKAGE
    bundle(home / "lib")
    package_version = full_version(version(), yt_dlp_version(home / "lib")) if with_yt_dlp else version()
    arrange(home)

    # -I: only the system's packages and ours, never what pip left in the user's home
    write(home / PACKAGE, f"""#!/usr/bin/python3 -I
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "lib"))
from {ENTRY} import main

sys.exit(main())
""", 0o755)
    (tree / "usr" / "bin").mkdir(parents=True)
    (tree / "usr" / "bin" / PACKAGE).symlink_to(f"../lib/{PACKAGE}/{PACKAGE}")

    # Named after the application id, so the desktop matches windows to the entry
    write(tree / "usr" / "share" / "applications" / f"{APP_ID}.desktop", f"""[Desktop Entry]
Type=Application
Name={NAME}
Comment={SUMMARY}
Exec=/usr/bin/{PACKAGE}
Icon={APP_ID}
Terminal=false
{MENU}
StartupWMClass={APP_ID}
""")
    write(tree / "usr" / "share" / "icons" / "hicolor" / "scalable" / "apps" / f"{APP_ID}.svg",
          (ROOT / "icon.svg").read_text())
    licences = "".join(f"  {p.name.removesuffix('.dist-info')}\n" for p in sorted((home / "lib").glob("*.dist-info")))
    write(tree / "usr" / "share" / "doc" / PACKAGE / "copyright", f"""{NAME}: https://github.com/GluonTools/{PACKAGE}

The packages in /usr/lib/{PACKAGE}/lib keep their own licences, each in its
.dist-info folder there:
{licences}{BUNDLED_NOTE}
{NAME} itself:

""" + (ROOT / "LICENCE").read_text())

    size = sum(f.stat().st_size for f in tree.rglob("*") if f.is_file() and not f.is_symlink()) // 1024
    write(tree / "DEBIAN" / "control", f"""Package: {PACKAGE}
Version: {package_version}
Architecture: {ARCHITECTURE}
Maintainer: GluonTools <noreply@github.com>
Installed-Size: {size}
Depends: {", ".join(DEPENDS)}
{"Recommends: " + ", ".join(RECOMMENDS) + chr(10) if RECOMMENDS else ""}Section: {SECTION}
Priority: optional
Homepage: https://github.com/GluonTools/{PACKAGE}
Description: {SUMMARY}
{DESCRIPTION}
""")
    write(tree / "DEBIAN" / "postinst", f"""#!/bin/sh
set -e
if [ "$1" = configure ]; then
    # Compile once, for a faster start (the app cannot write here later)
    python3 -I -m compileall -q /usr/lib/{PACKAGE}/lib || true
fi
""", 0o755)
    write(tree / "DEBIAN" / "prerm", f"""#!/bin/sh
set -e
find /usr/lib/{PACKAGE} -type d -name __pycache__ -prune -exec rm -rf {{}} +
""", 0o755)

    for path in [tree, *tree.rglob("*")]:       # whatever the umask of who builds it
        if not path.is_symlink():
            path.chmod(0o755 if path.is_dir() or os.access(path, os.X_OK) else 0o644)
    target = ROOT / "dist" / f"{PACKAGE}_{package_version}_{ARCHITECTURE}.deb"
    target.parent.mkdir(exist_ok=True)
    subprocess.run(["dpkg-deb", "--root-owner-group", "--build", str(tree), str(target)], check=True)
    print(f"{target} ({target.stat().st_size / 1e6:.1f} MB)")
    return target


def check(home: Path) -> None:
    """The packaged app's imports work, and it opens a window and keeps it open.
    On a private display and in a throwaway home folder."""
    from tests.headless import displays, toolkit_env, unsnap

    unsnap()
    code = f"import sys; sys.path.insert(0, {str(home / 'lib')!r})\n{CHECK}"
    subprocess.run(["/usr/bin/python3", "-I", "-c", code], check=True)
    with tempfile.TemporaryDirectory() as tmp, displays() as (display_env, _notes):
        env = {k: v for k, v in os.environ.items() if not k.startswith("XDG_")}
        env = toolkit_env("gtk4", {**env, **display_env, "HOME": tmp, "MUSIQIYA_NO_UPDATE_CHECK": "1"})
        bus = ["dbus-run-session", "--"] if shutil.which("dbus-run-session") else []
        log = Path(tmp) / "log"
        with log.open("w") as out:
            app = subprocess.Popen([*bus, str(home / PACKAGE)], env=env, stdout=out, stderr=subprocess.STDOUT,
                                   start_new_session=True)
        try:
            time.sleep(8)       # without a window, a GTK application ends at once
            running = app.poll() is None
        finally:
            if app.poll() is None:
                os.killpg(app.pid, 15)
                app.wait(timeout=10)
        text = log.read_text()
    if not running or "Traceback" in text:
        sys.exit(f"{NAME} did not open:\n{text}")
    print(f"{NAME} opens and stays open.")


def main() -> None:
    if "--check-installed" in sys.argv:
        check(Path("/usr/lib") / PACKAGE)
        return
    target = build(with_yt_dlp="--with-yt-dlp" in sys.argv)
    if "--check" in sys.argv:
        with tempfile.TemporaryDirectory() as tmp:
            subprocess.run(["dpkg-deb", "-x", str(target), tmp], check=True)
            check(Path(tmp) / "usr" / "lib" / PACKAGE)


if __name__ == "__main__":
    main()
