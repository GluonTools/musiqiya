"""Listening statistics shared between devices through the music folder.

Each device appends what it listens to (and downloads) to a file of its own,
`.musiqiya/<device>.jsonl` inside the main music folder. Whatever keeps the
music folder in step between devices (Syncthing, Sync Master, a USB stick)
carries these files along. Each file has a single writer and only grows, so
syncing never conflicts: every device reads the others' files and adds them up.

A line is one JSON object:

    {"kind": "listen", "at": 1766000000.0, "seconds": 183, "measured": 1, "counted": 1,
     "video": "dQw4w9WgXcQ", "file": "Artist/Song.mp3", "title": "…", "artist": "…",
     "album": "…", "duration": 212}
    {"kind": "download", "at": …, "bytes": 3500000, "video": …, "file": …, "title": …}

`video` is the YouTube id (null for local music); `file` is the path relative
to the music folder, which identifies local music. A half-synced last line is
skipped and read once it is complete.
"""
from __future__ import annotations

import json
import os
import re
import socket
from dataclasses import dataclass
from pathlib import Path
from typing import Iterator

FOLDER = ".musiqiya"
SUFFIX = ".jsonl"


def default_device_name() -> str:
    name = socket.gethostname().split(".")[0]
    return safe_name(name) if name and name != "localhost" else "device"


def safe_name(name: str) -> str:
    """A device name usable as a file name on every system."""
    return re.sub(r"[^A-Za-z0-9._-]+", "-", name.strip()).strip("-.")[:60] or "device"


def is_conflict_copy(path: Path) -> bool:
    """A clashing copy kept by a sync tool, not another device's file: Syncthing's
    "name.sync-conflict-….ext" or Sync Master's "name_<device>_conflicted_copy.ext"."""
    return ".sync-conflict-" in path.name or path.stem.endswith("_conflicted_copy")


@dataclass
class LogFile:
    device: str
    path: Path

    def signature(self) -> str:
        """Changes when the file does (to read it again only then)."""
        try:
            stat = self.path.stat()
        except OSError:
            return ""
        return f"{stat.st_size}:{stat.st_mtime_ns}"

    def entries(self) -> Iterator[dict]:
        try:
            text = self.path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return
        for line in text.splitlines():
            try:
                entry = json.loads(line)
            except json.JSONDecodeError:
                continue  # still being synced, or damaged
            if isinstance(entry, dict) and isinstance(entry.get("at"), (int, float)):
                yield entry


class DeviceLog:
    """This device's log in `music_folder`, and the other devices' logs next to it."""

    def __init__(self, music_folder: Path, device: str):
        self.music_folder = Path(music_folder).expanduser()
        self.device = safe_name(device)
        self.folder = self.music_folder / FOLDER
        self.path = self.folder / f"{self.device}{SUFFIX}"

    def exists(self) -> bool:
        return self.path.is_file()

    def append(self, entry: dict) -> None:
        self.append_many([entry])

    def append_many(self, entries: list[dict]) -> None:
        if not entries:
            return
        self.folder.mkdir(parents=True, exist_ok=True)
        text = "".join(json.dumps(e, ensure_ascii=False, separators=(",", ":")) + "\n" for e in entries)
        with open(self.path, "a", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())

    def others(self) -> list[LogFile]:
        """Logs written by other devices."""
        if not self.folder.is_dir():
            return []
        logs = []
        for path in sorted(self.folder.glob(f"*{SUFFIX}")):
            device = path.name[: -len(SUFFIX)]
            if device != self.device and not is_conflict_copy(path) and path.is_file():
                logs.append(LogFile(device, path))
        return logs

    def relative(self, path: str | Path | None) -> str | None:
        """A file's path relative to the music folder (as the other devices see it), else its name."""
        if not path:
            return None
        path = Path(path)
        try:
            return path.relative_to(self.music_folder).as_posix()
        except ValueError:
            return path.name

    def rename(self, device: str) -> None:
        """This device has a new name: its log follows."""
        new = DeviceLog(self.music_folder, device)
        if new.path != self.path and self.exists() and not new.exists():
            self.path.rename(new.path)
        self.device, self.path = new.device, new.path
