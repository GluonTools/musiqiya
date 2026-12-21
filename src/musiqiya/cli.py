"""The `musiqiya` command: opens the app, or adds it to (removes it from) the system's app menu.

`--add-to-menu` is for installs made without the Automatall manager
(`uv tool install "git+https://github.com/GluonTools/musiqiya.git"`), which would otherwise
have no launcher. It writes the same entry the manager writes, so the two never
show up twice.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from importlib import resources
from pathlib import Path

APP_ID = "io.github.agussomacal.Musiqiya"   # same as app.APP_ID (kept here so this needs no GTK)
ENTRY_NAME = "automatall-musiqiya.desktop"   # the name the Automatall manager uses for its launcher


def _data_home() -> Path:
    return Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share")


def icon_file() -> Path | None:
    packaged = resources.files("musiqiya") / "data" / "icon.svg"     # in an installed package
    if packaged.is_file():
        return Path(str(packaged))
    source = Path(__file__).resolve().parents[2] / "icon.svg"       # run from the source folder
    return source if source.is_file() else None


def _executable() -> str:
    """This command's own path (not resolved: uv's bin folder links into the tool's environment)."""
    me = Path(sys.argv[0])
    if me.name == "musiqiya" and me.is_file():
        return str(me.absolute())
    return shutil.which("musiqiya") or str(me.absolute())


def add_to_menu() -> Path:
    data = _data_home()
    icon = icon_file()
    icon_name = "audio-x-generic"
    if icon is not None:
        target = data / "icons" / "hicolor" / "scalable" / "apps" / f"{APP_ID}.svg"
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(icon, target)
        icon_name = APP_ID
    entry = data / "applications" / ENTRY_NAME
    entry.parent.mkdir(parents=True, exist_ok=True)
    executable = _executable()
    if any(c in executable for c in ' \t"\'\\$`'):
        executable = '"' + executable.replace("\\", "\\\\").replace('"', '\\"') + '"'
    entry.write_text("\n".join([
        "[Desktop Entry]",
        "Type=Application",
        "Name=Musiqiya",
        "Comment=Search YouTube for music, download it and see what you listen to most",
        f"Exec={executable}",
        f"Icon={icon_name}",
        "Terminal=false",
        "Categories=AudioVideo;Audio;Player;",
        "Keywords=music;youtube;download;audio;",
        f"StartupWMClass={APP_ID}",
        "X-Automatall-Id=musiqiya",
    ]) + "\n")
    _refresh(data)
    return entry


def remove_from_menu() -> None:
    data = _data_home()
    (data / "applications" / ENTRY_NAME).unlink(missing_ok=True)
    (data / "icons" / "hicolor" / "scalable" / "apps" / f"{APP_ID}.svg").unlink(missing_ok=True)
    _refresh(data)


def _refresh(data: Path) -> None:
    for cmd in (["update-desktop-database", str(data / "applications")],
                ["gtk-update-icon-cache", "-q", "-t", str(data / "icons" / "hicolor")]):
        if shutil.which(cmd[0]):
            subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


USAGE = """usage: musiqiya [--add-to-menu | --remove-from-menu]

  (no option)          open Musiqiya
  --add-to-menu        add Musiqiya, with its icon, to the system's app menu
  --remove-from-menu   take it out again
"""


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv if argv is None else argv
    options = argv[1:]
    if options in (["-h"], ["--help"]):
        print(USAGE, end="")
        return 0
    if options == ["--add-to-menu"]:
        print(f"Added Musiqiya to the app menu: {add_to_menu()}")
        return 0
    if options == ["--remove-from-menu"]:
        remove_from_menu()
        print("Removed Musiqiya from the app menu.")
        return 0
    from .app import main as run_app     # GTK is only loaded to open the window
    return run_app(argv)


if __name__ == "__main__":
    sys.exit(main())
