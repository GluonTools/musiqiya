"""The music library: what was found, saved, downloaded and how often it was played.

SQLite, two tables. `tracks`: a track is either a YouTube video (id = its video
id) or a local file found in a music folder (id = "file:" + its path). It is
"on device" when it has a file that exists, otherwise "online". `plays`: one
row per play, for statistics.

Stars and tags live in the audio files (see filetags); the database keeps a
copy, refreshed when a file changes, so lists can be filtered quickly.

Plays and downloads are also written to this device's log in the music
folder, and other devices' logs are read back (see devicelog): their plays sit
in `plays` with the device's name, so every statistic covers every device.
Only the GTK main thread touches the database.
"""
from __future__ import annotations

import errno
import os
import shutil
import sqlite3
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable

from . import filetags, paths
from .devicelog import DeviceLog

ON_DEVICE, ONLINE, ALL = "on_device", "online", "all"
FILTERS = {ON_DEVICE: "On device", ONLINE: "Online", ALL: "All"}

_SCHEMA = """
CREATE TABLE IF NOT EXISTS tracks (
    id            TEXT PRIMARY KEY,
    title         TEXT NOT NULL,
    artist        TEXT NOT NULL DEFAULT '',
    album         TEXT NOT NULL DEFAULT '',
    duration      INTEGER,
    webpage_url   TEXT,
    path          TEXT,
    plays         INTEGER NOT NULL DEFAULT 0,
    last_played   REAL,
    added_at      REAL NOT NULL,
    downloaded_at REAL
);
CREATE INDEX IF NOT EXISTS tracks_path ON tracks(path);
CREATE TABLE IF NOT EXISTS plays (
    track_id  TEXT NOT NULL,
    played_at REAL NOT NULL,
    seconds   INTEGER          -- listened: measured by the player, or the track's length when estimated
);
CREATE TABLE IF NOT EXISTS remote_downloads (   -- what other devices downloaded, from their logs
    device     TEXT NOT NULL,
    at         REAL NOT NULL,
    bytes      INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS device_logs (        -- other devices' logs as last read
    device     TEXT PRIMARY KEY,
    signature  TEXT NOT NULL
);
"""
_NEW_PLAY_COLUMNS = [
    ("measured", "INTEGER NOT NULL DEFAULT 0"),    # 1: heard in Musiqiya's player; 0: opened in another app
    ("counted", "INTEGER NOT NULL DEFAULT 1"),     # 1: counts as a play (enough of it was heard)
    ("device", "TEXT"),                            # NULL: this device; else the device whose log it came from
]
# Columns added after the first version: (name, SQL type and default)
_NEW_COLUMNS = [
    ("rating", "INTEGER NOT NULL DEFAULT 0"),      # stars, 0-5
    ("tags", "TEXT NOT NULL DEFAULT ''"),          # "tag1; tag2"
    ("file_mtime", "REAL"),                        # when the file's tags were last read
    ("downloaded_bytes", "INTEGER"),               # size of the download, for the savings
]


@dataclass
class Track:
    id: str
    title: str
    artist: str = ""
    album: str = ""
    duration: int | None = None
    webpage_url: str | None = None
    path: str | None = None
    plays: int = 0
    last_played: float | None = None
    added_at: float = 0.0
    downloaded_at: float | None = None
    rating: int = 0
    tags: str = ""
    file_mtime: float | None = None
    downloaded_bytes: int | None = None
    here: bool | None = field(default=None, compare=False, repr=False)   # whether the file is there, if known

    @property
    def video_id(self) -> str | None:
        return None if self.id.startswith("file:") else self.id

    @property
    def on_device(self) -> bool:
        if self.here is not None:
            return self.here
        return bool(self.path) and os.path.isfile(self.path)

    @property
    def subtitle(self) -> str:
        return " · ".join(part for part in (self.artist, self.album, format_duration(self.duration)) if part)


@dataclass
class FileUsage:
    path: Path
    size: int
    plays: int
    title: str


@dataclass
class FolderUsage:
    path: Path
    size: int
    files: int
    plays: int


@dataclass
class StorageReport:
    total_size: int
    total_files: int
    folders: list[FolderUsage]   # most listened first
    files: list[FileUsage]       # most listened first


def format_duration(seconds: int | float | None) -> str:
    if not seconds:
        return ""
    seconds = int(seconds)
    hours, rest = divmod(seconds, 3600)
    return f"{hours}:{rest // 60:02d}:{rest % 60:02d}" if hours else f"{rest // 60}:{rest % 60:02d}"


def format_size(size: int) -> str:
    value = float(size)
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024 or unit == "GB":
            return f"{value:.0f} {unit}" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1024
    return f"{value:.1f} TB"


def is_audio(path: Path) -> bool:
    return path.suffix.lower() in paths.AUDIO_EXTENSIONS


def iter_audio_files(folders: Iterable[Path]) -> Iterable[Path]:
    for folder in folders:
        if not folder.is_dir():
            continue
        for root, dirs, files in os.walk(folder):
            dirs[:] = [d for d in dirs if not d.startswith(".")]
            for name in files:
                path = Path(root) / name
                if is_audio(path) and not name.startswith("."):
                    yield path


def move_file(old: Path, new: Path) -> None:
    """Rename; copy only to another disk. (shutil.move also copies when renaming is refused, and
    would leave two copies when deleting the first is refused too.)"""
    try:
        os.rename(old, new)
    except OSError as error:
        if error.errno != errno.EXDEV:
            raise
        shutil.move(old, new)


@dataclass
class Disk:
    """What `read_disk` found in the music folders."""
    files: dict[str, float] = field(default_factory=dict)                  # music file -> when it changed
    infos: dict[str, filetags.FileInfo] = field(default_factory=dict)      # the new and changed ones, read
    others: list[Path] = field(default_factory=list)                       # every other file (playlists, folder tags…)


def read_disk(folders: Iterable[Path], known: dict[str, float | None]) -> Disk:
    """Look through the folders once, reading the files that are not as in `known`
    (`Library.known_files`). It does not touch the library: it can run on another thread."""
    disk = Disk()
    for folder in folders:
        if not Path(folder).is_dir():
            continue
        for root, dirs, names in os.walk(folder):
            dirs[:] = [d for d in dirs if not d.startswith(".")]
            for name in names:
                path = Path(root) / name
                if not is_audio(path) or name.startswith("."):
                    disk.others.append(path)
                    continue
                try:
                    mtime = path.stat().st_mtime
                except OSError:
                    continue
                disk.files[str(path)] = mtime
                if known.get(str(path)) != mtime:
                    disk.infos[str(path)] = filetags.read(path)
    return disk


class Library:
    def __init__(self, db_path: Path | None = None, trust_paths: bool = False):
        """`trust_paths`: take the last scan's word for which files are there, instead of
        asking the disk about each song each time (slow on a phone's shared storage)."""
        self.trust_paths = trust_paths
        self.log: DeviceLog | None = None
        self.db_path = db_path or paths.data_dir() / "library.sqlite3"
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(self.db_path)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(_SCHEMA)
        with self.db:
            for table, columns in (("tracks", _NEW_COLUMNS), ("plays", _NEW_PLAY_COLUMNS)):
                have = {row["name"] for row in self.db.execute(f"PRAGMA table_info({table})")}
                for name, kind in columns:
                    if name not in have:
                        self.db.execute(f"ALTER TABLE {table} ADD COLUMN {name} {kind}")

    def close(self) -> None:
        self.db.close()

    # ----- reading -----

    def get(self, track_id: str) -> Track | None:
        row = self.db.execute("SELECT * FROM tracks WHERE id = ?", (track_id,)).fetchone()
        return self._track(row) if row else None

    def _track(self, row) -> Track:
        track = Track(**row)
        if self.trust_paths:
            track.here = bool(track.path)
        return track

    def tracks(self, which: str = ALL, text: str = "") -> list[Track]:
        """Tracks for the Library view, most listened first."""
        rows = self.db.execute("SELECT * FROM tracks ORDER BY plays DESC, COALESCE(last_played, 0) DESC, "
                               "COALESCE(downloaded_at, added_at) DESC, title COLLATE NOCASE").fetchall()
        result = [self._track(row) for row in rows]
        if which == ON_DEVICE:
            result = [t for t in result if t.on_device]
        elif which == ONLINE:
            result = [t for t in result if not t.on_device]
        text = text.strip().lower()
        if text:
            result = [t for t in result if text in f"{t.title} {t.artist} {t.album} {t.tags}".lower()]
        return result

    # ----- writing -----

    def save_for_later(self, track: Track) -> Track:
        """Remember an online track (search result) without downloading it."""
        existing = self.get(track.id)
        if existing:
            return existing
        track.added_at = track.added_at or time.time()
        self._insert(track)
        return track

    def mark_downloaded(self, track: Track, path: Path) -> Track:
        now = time.time()
        existing = self.get(track.id)
        track.path = str(path)
        track.downloaded_at = now
        try:
            track.downloaded_bytes = Path(path).stat().st_size
            track.file_mtime = Path(path).stat().st_mtime
        except OSError:
            pass
        if track.downloaded_bytes:
            self._log_entry("download", track, now, bytes=track.downloaded_bytes)
        if existing:
            track.plays, track.last_played, track.added_at = existing.plays, existing.last_played, existing.added_at
            track.rating, track.tags = existing.rating, existing.tags
            track.downloaded_bytes = (existing.downloaded_bytes or 0) + (track.downloaded_bytes or 0)
        track.added_at = track.added_at or now
        # A local entry for the same file (found by a scan) is replaced by this richer one
        self.db.execute("DELETE FROM tracks WHERE id = ?", (f"file:{path}",))
        self._insert(track)
        return track

    def record_play(self, track_id: str) -> None:
        now = time.time()
        track = self.get(track_id)
        seconds = track.duration if track else None
        if track and not seconds and track.on_device:
            seconds = filetags.read(Path(track.path)).duration
            if seconds:
                self.db.execute("UPDATE tracks SET duration = ? WHERE id = ?", (seconds, track_id))
        with self.db:
            self.db.execute("UPDATE tracks SET plays = plays + 1, last_played = ? WHERE id = ?", (now, track_id))
            self.db.execute("INSERT INTO plays (track_id, played_at, seconds) VALUES (?, ?, ?)",
                            (track_id, now, seconds))
        self._log_listen(track or Track(track_id, track_id), now, seconds, measured=False, counted=True)

    def record_listen(self, track_id: str, seconds: float, counted: bool) -> None:
        """A listen measured by Musiqiya's player: `seconds` really heard."""
        if seconds <= 0:
            return
        now = time.time()
        with self.db:
            if counted:
                self.db.execute("UPDATE tracks SET plays = plays + 1, last_played = ? WHERE id = ?", (now, track_id))
            self.db.execute("INSERT INTO plays (track_id, played_at, seconds, measured, counted) VALUES (?, ?, ?, 1, ?)",
                            (track_id, now, round(seconds), int(counted)))
        self._log_listen(self.get(track_id) or Track(track_id, track_id), now, round(seconds),
                         measured=True, counted=counted)

    def set_rating(self, track_id: str, stars: int) -> None:
        with self.db:
            self.db.execute("UPDATE tracks SET rating = ? WHERE id = ?", (max(0, min(5, stars)), track_id))

    def set_tags(self, track_id: str, tags: list[str]) -> None:
        with self.db:
            self.db.execute("UPDATE tracks SET tags = ? WHERE id = ?", (filetags.join_tags(tags), track_id))

    def file_written(self, track_id: str) -> None:
        """The app changed the file's tags itself: no need to read them back on the next scan."""
        track = self.get(track_id)
        if track and track.on_device:
            with self.db:
                self.db.execute("UPDATE tracks SET file_mtime = ? WHERE id = ?",
                                (Path(track.path).stat().st_mtime, track_id))

    def move(self, track_id: str, folder: Path) -> tuple[Path, Path]:
        """Move a track's file into `folder`; returns (old path, new path)."""
        track = self.get(track_id)
        if not track or not track.on_device:
            raise FileNotFoundError("This track is not on this device")
        old = Path(track.path)
        new = Path(folder) / old.name
        if new == old:
            return old, new
        if new.exists():
            raise FileExistsError(f"{new.name} is already in that folder")
        new.parent.mkdir(parents=True, exist_ok=True)
        move_file(old, new)
        new_id = f"file:{new}" if track_id.startswith("file:") else track_id
        with self.db:
            self.db.execute("UPDATE tracks SET id = ?, path = ? WHERE id = ?", (new_id, str(new), track_id))
            self.db.execute("UPDATE plays SET track_id = ? WHERE track_id = ?", (new_id, track_id))
        return old, new

    def move_folder(self, old: Path, new: Path) -> dict[Path, Path]:
        """Move a folder with all its songs; returns {old path: new path} of the songs."""
        if new == old:
            return {}
        if old in new.parents:
            raise ValueError("A folder cannot go inside itself")
        if new.exists():
            raise FileExistsError(f"There is already a “{new.name}” in that folder")
        move_file(old, new)
        moves = {}
        with self.db:
            for track_id, path in self._below(old):
                target = new / path.relative_to(old)
                new_id = f"file:{target}" if track_id.startswith("file:") else track_id
                self.db.execute("UPDATE tracks SET id = ?, path = ? WHERE id = ?", (new_id, str(target), track_id))
                self.db.execute("UPDATE plays SET track_id = ? WHERE track_id = ?", (new_id, track_id))
                moves[path] = target
        return moves

    def forget_files(self, path: Path) -> None:
        """The song or folder at `path` was deleted. As a scan does: a download stays as an online
        track (it can be downloaded again), local music is forgotten."""
        with self.db:
            for track_id, _ in self._below(path):
                self._forget_file(track_id)

    def _forget_file(self, track_id: str) -> None:
        if track_id.startswith("file:"):
            self.db.execute("DELETE FROM tracks WHERE id = ?", (track_id,))
        else:
            self.db.execute("UPDATE tracks SET path = NULL WHERE id = ?", (track_id,))

    def _below(self, path: Path) -> list[tuple[str, Path]]:
        """(id, file) of the song at `path`, or of every song in it if it is a folder."""
        rows = self.db.execute("SELECT id, path FROM tracks WHERE path IS NOT NULL").fetchall()
        return [(row["id"], Path(row["path"])) for row in rows
                if row["path"] == str(path) or row["path"].startswith(f"{path}{os.sep}")]

    def play_history(self) -> list[tuple[str, float, int | None]]:
        """Every listen: (track id, when, seconds). Short listens (not counted as plays) included."""
        return [tuple(row) for row in self.db.execute("SELECT track_id, played_at, seconds FROM plays")]

    def device_totals(self) -> list[tuple[str | None, float, int]]:
        """(device, seconds listened, plays) for each device, this one (None) first."""
        rows = self.db.execute("SELECT device, COALESCE(SUM(seconds), 0), COALESCE(SUM(counted), 0) FROM plays "
                               "GROUP BY device ORDER BY device IS NOT NULL, device").fetchall()
        return [(row[0], row[1], row[2]) for row in rows]

    def listen_totals(self) -> dict[str, float]:
        """Seconds measured by the player and estimated (opened elsewhere), and counted plays."""
        row = self.db.execute(
            "SELECT COALESCE(SUM(CASE WHEN measured = 1 THEN seconds END), 0), "
            "COALESCE(SUM(CASE WHEN measured = 0 THEN seconds END), 0), COALESCE(SUM(counted), 0) "
            "FROM plays").fetchone()
        return {"measured": row[0], "estimated": row[1], "plays": row[2]}

    def downloaded_bytes(self) -> int:
        """Bytes downloaded on every device (another device's downloads come from its log)."""
        here = self.db.execute("SELECT COALESCE(SUM(downloaded_bytes), 0) FROM tracks").fetchone()[0]
        there = self.db.execute("SELECT COALESCE(SUM(bytes), 0) FROM remote_downloads").fetchone()[0]
        return int(here) + int(there)

    def remove(self, track_id: str) -> None:
        with self.db:
            self.db.execute("DELETE FROM tracks WHERE id = ?", (track_id,))

    def _insert(self, track: Track) -> None:
        with self.db:
            self.db.execute(
                "INSERT OR REPLACE INTO tracks (id, title, artist, album, duration, webpage_url, path, plays, "
                "last_played, added_at, downloaded_at, rating, tags, file_mtime, downloaded_bytes) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (track.id, track.title, track.artist, track.album, track.duration, track.webpage_url, track.path,
                 track.plays, track.last_played, track.added_at, track.downloaded_at, track.rating, track.tags,
                 track.file_mtime, track.downloaded_bytes))

    # ----- keeping in step with the disk -----

    def known_files(self) -> dict[str, float | None]:
        """Song file -> when it had changed last, as the library knows it (for `read_disk`)."""
        return {row["path"]: row["file_mtime"] for row in
                self.db.execute("SELECT path, file_mtime FROM tracks WHERE path IS NOT NULL")}

    def scan(self, folders: Iterable[Path], disk: Disk | None = None) -> dict[Path, Path]:
        """Bring the library in step with the files in `folders`.

        New files are added; files whose tags changed are read again. A file that
        appeared where a known one disappeared is that track, moved (matched by
        the YouTube address in its tags, else by its name): it keeps its plays,
        stars and tags. A deleted download stays as an online track (it can be
        downloaded again); a deleted local-only file is forgotten.

        `disk` is what `read_disk` found, if it was done before. Returns the moves
        it found, {old path: new path}, to repair playlists.
        """
        if disk is None:
            disk = read_disk(folders, self.known_files())
        rows = self.db.execute("SELECT * FROM tracks WHERE path IS NOT NULL").fetchall()
        by_path = {row["path"]: Track(**row) for row in rows}
        missing = {t.id: t for t in by_path.values() if t.path not in disk.files and not os.path.isfile(t.path)}
        moves: dict[Path, Path] = {}
        now = time.time()
        with self.db:
            for name, mtime in disk.files.items():
                path = Path(name)
                known = by_path.get(name)
                if known is not None and known.file_mtime == mtime:
                    continue
                info = disk.infos.get(name) or filetags.read(path)
                if known is not None:
                    self._update_from_file(known.id, info, mtime)
                    continue
                moved = self._moved_here(missing, path, info)
                if moved is not None:
                    del missing[moved.id]
                    moves[Path(moved.path)] = path
                    new_id = f"file:{path}" if moved.id.startswith("file:") else moved.id
                    self.db.execute("UPDATE tracks SET id = ?, path = ? WHERE id = ?", (new_id, str(path), moved.id))
                    self.db.execute("UPDATE plays SET track_id = ? WHERE track_id = ?", (new_id, moved.id))
                    self._update_from_file(new_id, info, mtime)
                    continue
                online = self.get(info.video_id) if info.video_id else None
                if online is not None and not online.path:
                    # a saved track, downloaded elsewhere (another machine, another app)
                    self.db.execute("UPDATE tracks SET path = ?, downloaded_at = ? WHERE id = ?",
                                    (str(path), mtime, online.id))
                    self._update_from_file(online.id, info, mtime)
                    continue
                if info.video_id and online is None:
                    track_id, url = info.video_id, f"https://www.youtube.com/watch?v={info.video_id}"
                else:
                    track_id, url = f"file:{path}", None  # local music, or a second copy of a download
                self.db.execute(
                    "INSERT OR IGNORE INTO tracks (id, title, artist, album, duration, webpage_url, path, added_at, "
                    "downloaded_at, rating, tags, file_mtime) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (track_id, info.title or path.stem, info.artist or path.parent.name, info.album, info.duration,
                     url, str(path), now, mtime, info.rating, filetags.join_tags(info.tags), mtime))
            for track in missing.values():
                self._forget_file(track.id)
        return moves

    @staticmethod
    def _moved_here(missing: dict[str, Track], path: Path, info: filetags.FileInfo) -> Track | None:
        if info.video_id and info.video_id in missing:
            return missing[info.video_id]
        same_name = [t for t in missing.values() if Path(t.path).name == path.name]
        return same_name[0] if len(same_name) == 1 else None

    def _update_from_file(self, track_id: str, info: filetags.FileInfo, mtime: float) -> None:
        """What the file says wins: it may have been edited by another player or on another machine."""
        self.db.execute("UPDATE tracks SET file_mtime = ?, duration = COALESCE(?, duration) WHERE id = ?",
                        (mtime, info.duration, track_id))
        if info.holds_tags:
            self.db.execute("UPDATE tracks SET rating = ?, tags = ? WHERE id = ?",
                            (info.rating, filetags.join_tags(info.tags), track_id))

    # ----- other devices -----

    def attach_log(self, log: DeviceLog | None) -> None:
        """Write plays and downloads to `log` from now on. A device's first log gets its history so far."""
        self.log = log
        if log is None or log.exists():
            return
        entries = []
        rows = self.db.execute("SELECT p.*, t.title, t.artist, t.album, t.duration, t.path FROM plays p "
                               "LEFT JOIN tracks t ON t.id = p.track_id WHERE p.device IS NULL "
                               "ORDER BY p.played_at").fetchall()
        for row in rows:
            track = Track(row["track_id"], row["title"] or row["track_id"], row["artist"] or "", row["album"] or "",
                          row["duration"], path=row["path"])
            entries.append(self._entry("listen", track, row["played_at"], seconds=row["seconds"],
                                       measured=row["measured"], counted=row["counted"]))
        for track in (Track(**row) for row in self.db.execute(
                "SELECT * FROM tracks WHERE downloaded_bytes > 0 ORDER BY downloaded_at")):
            entries.append(self._entry("download", track, track.downloaded_at or track.added_at,
                                       bytes=track.downloaded_bytes))
        entries.sort(key=lambda e: e["at"])
        try:
            log.append_many(entries)
        except OSError:
            pass  # a read-only music folder: statistics stay on this device

    def import_logs(self) -> bool:
        """Read other devices' logs that changed since last time; True if anything did."""
        if self.log is None:
            return False
        logs = {log.device: log for log in self.log.others()}
        known = {row["device"]: row["signature"] for row in self.db.execute("SELECT * FROM device_logs")}
        changed = False
        with self.db:
            for device in set(known) - set(logs) | ({self.log.device} & set(known)):
                self._forget_device(device)   # its log is gone (or it is now this device's own)
                changed = True
            for device, log in logs.items():
                signature = log.signature()
                if known.get(device) == signature:
                    continue
                self._forget_device(device)
                for entry in log.entries():
                    self._import_entry(device, entry)
                self.db.execute("INSERT OR REPLACE INTO device_logs VALUES (?, ?)", (device, signature))
                changed = True
            if changed:
                self._recount()
        return changed

    def _forget_device(self, device: str) -> None:
        self.db.execute("DELETE FROM plays WHERE device = ?", (device,))
        self.db.execute("DELETE FROM remote_downloads WHERE device = ?", (device,))
        self.db.execute("DELETE FROM device_logs WHERE device = ?", (device,))

    def _import_entry(self, device: str, entry: dict) -> None:
        if entry.get("kind") == "download":
            self.db.execute("INSERT INTO remote_downloads VALUES (?, ?, ?)",
                            (device, entry["at"], int(entry.get("bytes") or 0)))
        elif entry.get("kind") == "listen":
            self.db.execute("INSERT INTO plays (track_id, played_at, seconds, measured, counted, device) "
                            "VALUES (?, ?, ?, ?, ?, ?)",
                            (self._track_for(device, entry), entry["at"], entry.get("seconds"),
                             int(bool(entry.get("measured"))), int(bool(entry.get("counted", 1))), device))

    def _track_for(self, device: str, entry: dict) -> str:
        """This library's id for the track another device played; a YouTube track not known here is
        added as online (it can be downloaded, or arrives with the next sync)."""
        video, file = entry.get("video"), entry.get("file")
        if video:
            if self.get(video) is None:
                self._insert(Track(video, str(entry.get("title") or video), str(entry.get("artist") or ""),
                                   str(entry.get("album") or ""), entry.get("duration"),
                                   f"https://www.youtube.com/watch?v={video}", added_at=entry["at"]))
            return video
        if file and self.log is not None:
            here = self.log.music_folder / file
            row = self.db.execute("SELECT id FROM tracks WHERE path = ?", (str(here),)).fetchone()
            if row is None:
                same = self.db.execute("SELECT id FROM tracks WHERE path LIKE ? ESCAPE '\\'",
                                       ("%/" + Path(file).name.replace("%", "\\%").replace("_", "\\_"),)).fetchall()
                row = same[0] if len(same) == 1 else None
            if row is not None:
                return row["id"]
        return f"remote:{device}:{file or entry.get('title') or '?'}"

    def _recount(self) -> None:
        """Plays and last play of every track, from the plays of every device."""
        self.db.execute(
            "UPDATE tracks SET plays = (SELECT COUNT(*) FROM plays WHERE plays.track_id = tracks.id AND counted = 1), "
            "last_played = (SELECT MAX(played_at) FROM plays WHERE plays.track_id = tracks.id AND counted = 1)")

    def _entry(self, kind: str, track: Track, at: float, **fields) -> dict:
        assert self.log is not None
        return {"kind": kind, "at": round(at, 3), **fields, "video": track.video_id,
                "file": self.log.relative(track.path), "title": track.title, "artist": track.artist,
                "album": track.album, "duration": track.duration}

    def _log_entry(self, kind: str, track: Track, at: float, **fields) -> None:
        if self.log is None:
            return
        try:
            self.log.append(self._entry(kind, track, at, **fields))
        except OSError:
            pass  # a read-only or missing music folder: the play is still in the database

    def _log_listen(self, track: Track, at: float, seconds, *, measured: bool, counted: bool) -> None:
        self._log_entry("listen", track, at, seconds=seconds, measured=int(measured), counted=int(counted))

    # ----- storage -----

    def listened(self) -> dict[str, tuple[int, str]]:
        """Path -> (plays, title) of the tracks on device, for `storage_report`."""
        return {t.path: (t.plays, t.title) for t in self.tracks(ON_DEVICE)}


def storage_report(folders: Iterable[Path], listened: dict[str, tuple[int, str]]) -> StorageReport:
    """Disk space used by music in `folders`, most listened first.

    Walks the disk, so the app runs it on a worker thread; `listened` comes from
    `Library.listened()` on the main thread.
    """
    files: list[FileUsage] = []
    by_folder: dict[Path, FolderUsage] = {}
    for path in iter_audio_files(folders):
        try:
            size = path.stat().st_size
        except OSError:
            continue
        plays, title = listened.get(str(path), (0, path.stem))
        files.append(FileUsage(path, size, plays, title))
        usage = by_folder.setdefault(path.parent, FolderUsage(path.parent, 0, 0, 0))
        usage.size += size
        usage.files += 1
        usage.plays += plays
    files.sort(key=lambda f: (-f.plays, -f.size, str(f.path)))
    folder_list = sorted(by_folder.values(), key=lambda f: (-f.plays, -f.size, str(f.path)))
    return StorageReport(sum(f.size for f in files), len(files), folder_list, files)
