"""Playlists as .m3u8 files: every music player opens them, and they sync with the music.

New playlists go in a "Playlists" folder inside the music folder. Paths in
them are written relative to the playlist, so the music folder can be moved
or synced to another machine (another home folder) and they still work.
Playlists made by other apps (.m3u8 or .m3u) anywhere in the music folders
are listed too.
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable
from urllib.parse import unquote, urlparse

from .library import Track

PLAYLIST_EXTENSIONS = {".m3u8", ".m3u"}
FOLDER_NAME = "Playlists"


@dataclass
class Playlist:
    path: Path
    entries: list[Path] = field(default_factory=list)   # absolute paths, in order

    @property
    def name(self) -> str:
        return self.path.stem


def safe_name(name: str) -> str:
    name = re.sub(r'[/\\\\:*?"<>|\x00-\x1f]', " ", name)
    return " ".join(name.split()).strip(". ")


def read(path: Path) -> Playlist:
    playlist = Playlist(Path(path))
    try:
        text = path.read_text(encoding="utf-8" if path.suffix.lower() == ".m3u8" else "latin-1")
    except (OSError, UnicodeDecodeError):
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return playlist
    for line in text.splitlines():
        line = line.strip().lstrip("\ufeff")
        if not line or line.startswith("#"):
            continue
        if line.startswith("file://"):
            entry = Path(unquote(urlparse(line).path))
        elif "://" in line:
            continue  # a stream URL: not a file
        else:
            entry = Path(line.replace("\\", "/"))
            if not entry.is_absolute():
                entry = path.parent / entry
        playlist.entries.append(Path(os.path.normpath(entry)))
    return playlist


def write(playlist: Playlist, tracks_by_path: dict[str, Track] | None = None) -> None:
    """Save as extended M3U, UTF-8, with relative paths."""
    tracks_by_path = tracks_by_path or {}
    lines = ["#EXTM3U"]
    for entry in playlist.entries:
        track = tracks_by_path.get(str(entry))
        if track is not None:
            title = f"{track.artist} - {track.title}" if track.artist else track.title
            lines.append(f"#EXTINF:{track.duration or -1},{title}")
        lines.append(os.path.relpath(entry, playlist.path.parent))
    playlist.path.parent.mkdir(parents=True, exist_ok=True)
    partial = playlist.path.with_name(playlist.path.name + ".part")
    partial.write_text("\n".join(lines) + "\n", encoding="utf-8")
    partial.replace(playlist.path)


def find(folders: Iterable[Path]) -> list[Playlist]:
    """Every playlist in the music folders, by name."""
    found: dict[Path, Playlist] = {}
    for folder in folders:
        if not folder.is_dir():
            continue
        for root, dirs, files in os.walk(folder):
            dirs[:] = [d for d in dirs if not d.startswith(".")]
            for name in files:
                path = Path(root) / name
                if path.suffix.lower() in PLAYLIST_EXTENSIONS and not name.startswith("."):
                    found[path] = read(path)
    return sorted(found.values(), key=lambda p: (p.name.lower(), str(p.path)))


def create(music_folder: Path, name: str) -> Playlist:
    name = safe_name(name)
    if not name:
        raise ValueError("Give the playlist a name")
    path = Path(music_folder) / FOLDER_NAME / f"{name}.m3u8"
    if path.exists():
        raise FileExistsError(f"There is already a playlist called “{name}”")
    playlist = Playlist(path)
    write(playlist)
    return playlist


def rename(playlist: Playlist, name: str) -> Playlist:
    name = safe_name(name)
    if not name:
        raise ValueError("Give the playlist a name")
    target = playlist.path.with_name(f"{name}{playlist.path.suffix}")
    if target == playlist.path:
        return playlist
    if target.exists():
        raise FileExistsError(f"There is already a playlist called “{name}”")
    entries = playlist.entries
    playlist.path.rename(target)
    renamed = Playlist(target, entries)
    write(renamed)  # paths are relative to the playlist: same folder, nothing changes, but keep it tidy
    return renamed


def apply_moves(playlists: Iterable[Playlist], moves: dict[Path, Path],
                tracks_by_path: dict[str, Track] | None = None) -> int:
    """Point entries at files' new places; returns how many playlists changed."""
    if not moves:
        return 0
    changed = 0
    for playlist in playlists:
        updated = [moves.get(entry, entry) for entry in playlist.entries]
        if updated != playlist.entries:
            playlist.entries = updated
            write(playlist, tracks_by_path)
            changed += 1
    return changed
