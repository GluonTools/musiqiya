"""Songs asked for on one device (the phone) for another one (the computer) to download.

Each device keeps its own list, `.musiqiya/wanted/<device>.json` in the music
folder, so it travels like the listening logs do (see devicelog) and never
conflicts: only its device writes it. The computer reads the others' lists;
once the song arrives with the next sync, the device that asked drops it.
"""
from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path

from .devicelog import FOLDER, is_conflict_copy, safe_name
from .library import Track

_VIDEO = re.compile(r"[\w-]{11}", re.ASCII)


def _read(path: Path) -> list[Track]:
    """Only YouTube ids are trusted from the file: addresses are made here."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        items = data["tracks"]
    except (OSError, ValueError, KeyError, TypeError):
        return []       # missing, or still being synced
    tracks: dict[str, Track] = {}
    for item in items if isinstance(items, list) else []:
        video = item.get("video") if isinstance(item, dict) else None
        if not isinstance(video, str) or not _VIDEO.fullmatch(video):
            continue
        at, duration = item.get("at"), item.get("duration")
        tracks[video] = Track(video, str(item.get("title") or video), str(item.get("artist") or ""),
                              str(item.get("album") or ""),
                              int(duration) if isinstance(duration, (int, float)) else None,
                              f"https://www.youtube.com/watch?v={video}",
                              added_at=at if isinstance(at, (int, float)) else 0.0)
    return list(tracks.values())


class WantedList:
    def __init__(self, music_folder: Path | str, device: str):
        self.folder = Path(music_folder).expanduser() / FOLDER / "wanted"
        self.path = self.folder / f"{safe_name(device)}.json"

    def tracks(self) -> list[Track]:
        """What this device asked for, oldest first."""
        return _read(self.path)

    def add(self, track: Track) -> None:
        if not track.video_id or not _VIDEO.fullmatch(track.video_id):
            raise ValueError("Only songs from YouTube can be asked for")
        tracks = self.tracks()
        if track.id not in [t.id for t in tracks]:
            asked = Track(track.id, track.title, track.artist, track.album, track.duration, added_at=time.time())
            self._write(tracks + [asked])

    def remove(self, *ids: str) -> None:
        tracks = self.tracks()
        left = [t for t in tracks if t.id not in ids]
        if len(left) != len(tracks):
            self._write(left)

    def rename(self, device: str) -> None:
        """This device has a new name: its list follows."""
        new = self.folder / f"{safe_name(device)}.json"
        if new != self.path and self.path.is_file() and not new.exists():
            self.path.rename(new)
        self.path = new

    def others(self) -> dict[str, list[Track]]:
        """What the other devices ask for, by device."""
        if not self.folder.is_dir():
            return {}
        found = {}
        for path in sorted(self.folder.glob("*.json")):
            if path != self.path and not is_conflict_copy(path):
                tracks = _read(path)
                if tracks:
                    found[path.stem] = tracks
        return found

    def _write(self, tracks: list[Track]) -> None:
        if not tracks:
            self.path.unlink(missing_ok=True)
            return
        self.folder.mkdir(parents=True, exist_ok=True)
        text = json.dumps({"tracks": [{"video": t.id, "title": t.title, "artist": t.artist, "album": t.album,
                                       "duration": t.duration, "at": round(t.added_at)} for t in tracks]},
                          ensure_ascii=False, indent=1)
        temp = self.path.with_name(self.path.name + ".tmp")
        temp.write_text(text + "\n", encoding="utf-8")
        os.replace(temp, self.path)
