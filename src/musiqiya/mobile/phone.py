"""The phone app's logic, kept apart from Flet so it can be tested on any machine.

The phone shares the desktop's library code: the same music folder layout,
stars and tags in the files, `.m3u8` playlists, and listening logs in
`.musiqiya/` that a sync tool carries between devices (see devicelog).
"""
from __future__ import annotations

import errno
import json
import os
import shutil
import sys
import time
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path

from .. import browse, carbon, devicelog, filetags, playlists, rediscover, savings
from ..browse import FOLDER_SORTS, TRACK_SORTS, FolderEntry, FolderTree
from ..library import ALL, ON_DEVICE, Disk, Library, Track, read_disk
from ..listening import ListenClock, counts_as_play
from ..playlists import Playlist
from ..settings import Settings
from ..wanted import WantedList

ANDROID_STORAGE = Path("/storage/emulated/0")
RESTART_AFTER_S = 3.0      # "previous" restarts the track when this much of it was played
SAVE_EVERY_S = 10.0        # what was heard so far is saved this often, in case the app is closed
END_SLACK_S = 1.5          # a track stopped this close to its end has ended
PENDING_FILE = "listening-now.json"
TRACE_FILE = "player-trace.txt"
TRACE_LINES = 60
WRITE_TEST = ".write-test"
NO_ACCESS = "Android does not let Musiqiya change files in this folder: it needs “All files access”."


def on_android(env=os.environ) -> bool:
    return sys.platform == "android" or hasattr(sys, "getandroidapilevel") or "ANDROID_ROOT" in env


def setup_storage(env=os.environ) -> None:
    """On the phone, keep settings, database and cache in the app's private storage
    (Flet passes its folders in FLET_APP_STORAGE_DATA and FLET_APP_STORAGE_TEMP)."""
    data = env.get("FLET_APP_STORAGE_DATA")
    if data:
        env.setdefault("XDG_CONFIG_HOME", str(Path(data) / "config"))
        env.setdefault("XDG_DATA_HOME", str(Path(data) / "data"))
    temp = env.get("FLET_APP_STORAGE_TEMP") or data
    if temp:
        env.setdefault("XDG_CACHE_HOME", str(Path(temp) / "cache"))


def load_settings(env=os.environ) -> Settings:
    settings = Settings.load()
    if on_android(env):
        stored = Path(settings.music_folder)
        if not str(stored).startswith(str(ANDROID_STORAGE)):
            # the first start: the phone's shared Music folder, where a sync tool can reach it
            settings.music_folder = str(ANDROID_STORAGE / "Music" / "Musiqiya")
        # music copied anywhere in the phone's Music folder counts, not only in Musiqiya/
        shared_music = str(ANDROID_STORAGE / "Music")
        if shared_music not in settings.extra_folders:
            settings.extra_folders.append(shared_music)
        if not settings.device_name:
            settings.device_name = "phone"
    return settings


def is_no_access(error: BaseException | None) -> bool:
    """Whether Android refused it (mutagen wraps the system's error in its own)."""
    seen = set()
    while error is not None and id(error) not in seen:
        seen.add(id(error))
        if isinstance(error, OSError) and error.errno in (errno.EACCES, errno.EPERM):
            return True
        inner = error.args[0] if error.args and isinstance(error.args[0], BaseException) else None
        error = inner or error.__cause__ or error.__context__
    return False


def explain(error: BaseException) -> str:
    return NO_ACCESS if is_no_access(error) else str(error)


@dataclass
class ScanReport:
    folders: list[tuple[Path, bool]]   # each folder looked in, and whether it could be read
    files: int                         # audio files found
    writable: bool                     # whether songs, and this phone's plays, can be written
    error: str = ""
    changed: bool = True               # whether anything is different from before


@dataclass
class Found:
    """What `Phone.look` found: all the slow reading, done without the library."""
    disk: Disk
    playlists: list[Playlist]
    folder_tags: dict[Path, list[str]]
    folders: list[tuple[Path, bool]]


def android_version() -> str:
    level = getattr(sys, "getandroidapilevel", lambda: None)()
    return f"API level {level}" if level else "not Android"


def look_into(folder: Path, limit: int = 8) -> list[str]:
    """What listing `folder` gives this app: Android only shows an app the files it may see."""
    from ..library import is_audio
    lines = [f"{folder}:"]
    try:
        entries = sorted(os.listdir(folder))
    except OSError as e:
        return lines + [f"  cannot list it: {e.strerror or e}"]
    audio = [n for n in entries if is_audio(Path(n))]
    folders = [n for n in entries if (folder / n).is_dir()]
    lines.append(f"  {len(entries)} entries: {len(audio)} music files, {len(folders)} folders")
    for name in entries[:limit]:
        lines.append(f"  {name}{'/' if name in folders else ''}")
    if len(entries) > limit:
        lines.append(f"  … and {len(entries) - limit} more")
    return lines


@dataclass
class ListenView:
    """What the Listen screen shows."""
    crumbs: list[tuple[str, Path | None]]   # the path bar (folders view)
    folders: list[FolderEntry]
    tracks: list[Track]
    contexts: dict[str, str]                # track id -> its folder, when filtering below a folder
    filtering: bool
    playlists: list[Playlist] = field(default_factory=list)   # the playlists view, at its top
    playlist: Playlist | None = None        # the playlist open


@dataclass
class Stats:
    plays: int
    seconds: float
    measured: float
    by_device: list[tuple[str, int, float]]   # (name, plays, seconds), this device first
    downloaded: int
    savings: dict[str, savings.Savings]
    grid: carbon.GridIntensity


class Phone:
    def __init__(self, settings: Settings, library: Library):
        self.settings = settings
        self.library = library
        self.library.trust_paths = True    # asking Android about each file, each time, is slow
        self.library.attach_log(settings.device_log())
        self.edits = 0                     # grows with each change to the files made here
        self.folder_tags: dict[Path, list[str]] | None = None      # as last read; None: not yet
        self._tree_key = None
        self._by_path: dict[str, Track] = {}
        self.queue: list[Track] = []
        self.index = -1
        self.tree = FolderTree([], [])
        self.wanted = WantedList(settings.music_folder, settings.device)
        self.playlists: list[Playlist] = []
        self.open_list: Path | None = None  # the playlist open in the playlists view
        self.which = ON_DEVICE             # Tracks view: on this phone, or all
        self.selected_tags: list[str] = []
        self.position = 0.0
        self.clock = ListenClock()
        self._saved = 0.0                  # heard seconds already in the pending file
        data = library.db_path.parent
        self.pending_path = data / PENDING_FILE
        self.trace_path = data / TRACE_FILE
        self.trace_lines: deque[str] = deque(self._read_trace(), maxlen=TRACE_LINES)
        self.record_pending()

    # ----- the library -----

    @property
    def music_folder(self) -> Path:
        return Path(self.settings.music_folder)

    def folder_readable(self) -> bool:
        return self.music_folder.is_dir() and os.access(self.music_folder, os.R_OK | os.X_OK)

    def folder_ready(self) -> bool:
        """Readable, and writable for real: Android can say yes when only asked (os.access),
        and then refuse to write this phone's plays or a song's stars. So try both."""
        if not self.folder_readable():
            return False
        test = self.music_folder / devicelog.FOLDER / WRITE_TEST
        there = test.parent.is_dir()
        try:
            test.parent.mkdir(exist_ok=True)
            test.write_text("")
            test.unlink()
            if not there:
                test.parent.rmdir()
        except OSError:
            return False
        song = self.library.db.execute("SELECT path FROM tracks WHERE path IS NOT NULL LIMIT 1").fetchone()
        if song is not None:
            try:
                with open(song["path"], "r+b"):      # nothing is written
                    pass
            except OSError as error:
                return not is_no_access(error)       # e.g. the song is gone: that says nothing
        return True

    def diagnose(self) -> list[str]:
        lines = [f"Android: {android_version()}"]
        for folder in self.settings.music_folders():
            lines += look_into(folder)
        if self.music_folder.parent not in self.settings.music_folders():
            lines += look_into(self.music_folder)
        report = getattr(self, "last_report", None)
        if report is not None:
            lines.append(f"Last scan: {report.files} music files" + (f", error: {report.error}" if report.error else ""))
        if self.trace_lines:
            lines += ["", "Player, latest last:"] + list(self.trace_lines)[-25:]
        return lines

    def rescan(self) -> ScanReport:
        """Pick up music copied or synced to the phone, and the other devices' plays."""
        return self.take_in(self.look(self.settings.music_folders(), self.library.known_files()))

    @staticmethod
    def look(folders: list[Path], known: dict[str, float | None]) -> Found:
        """The slow part of a rescan, which grows with the music: run it on another thread."""
        disk = read_disk(folders, known)
        lists = [playlists.read(p) for p in disk.others
                 if p.suffix.lower() in playlists.PLAYLIST_EXTENSIONS and not p.name.startswith(".")]
        return Found(disk, sorted(lists, key=lambda p: (p.name.lower(), str(p.path))),
                     {p.parent: browse.read_folder_tags(p.parent) for p in disk.others
                      if p.name == browse.FOLDER_FILE},
                     [(f, f.is_dir() and os.access(f, os.R_OK | os.X_OK)) for f in folders])

    def take_in(self, found: Found) -> ScanReport:
        """The rest of a rescan: what was found, into the library."""
        report = ScanReport(found.folders, len(found.disk.files), self.folder_ready())
        before = self.library.db.total_changes, self.folder_tags, self.playlists
        try:
            moves = self.library.scan([f for f, _ in found.folders], found.disk)
            self.library.import_logs()
            self.playlists, self.folder_tags = found.playlists, found.folder_tags
            playlists.apply_moves(self.playlists, moves, self.tracks_by_path())
            report.changed = before != (self.library.db.total_changes, self.folder_tags, self.playlists)
            self.edits += report.changed
        except Exception as e:   # shown to the user rather than lost
            report.error = f"{type(e).__name__}: {e}"
        try:      # the songs asked for that arrived
            self.wanted.remove(*[t.id for t in self.wanted.tracks() if self.on_phone(t.id)])
        except OSError:
            pass      # the folder cannot be written now: next time
        self.last_report = report
        return report

    def tracks(self, which: str = ALL, text: str = "") -> list[Track]:
        return self.library.tracks(which, text)

    def set_music_folder(self, folder: str) -> None:
        self.settings.music_folder = str(Path(folder).expanduser())
        self.settings.save()
        self.edits += 1
        self.library.attach_log(self.settings.device_log())
        self.wanted = WantedList(self.music_folder, self.settings.device)

    def set_device_name(self, name: str) -> str:
        name = devicelog.safe_name(name)
        if self.library.log is not None:
            self.library.log.rename(name)
        self.wanted.rename(name)
        self.settings.device_name = name
        self.settings.save()
        self.library.import_logs()
        return name

    # ----- browsing -----

    @property
    def view(self) -> str:
        return self.settings.listen_view if self.settings.listen_view in ("folders", "tracks", "playlists") else "folders"

    def set_view(self, view: str) -> None:
        self.settings.listen_view = view
        self.settings.save()

    @property
    def sort(self) -> str:
        folders = self.view == "folders"
        sort = self.settings.folder_sort if folders else self.settings.track_sort
        allowed = FOLDER_SORTS if folders else TRACK_SORTS
        return sort if sort in allowed else allowed[0]

    def set_sort(self, sort: str, reverse: bool | None = None) -> None:
        if self.view == "folders":
            self.settings.folder_sort = sort
        else:
            self.settings.track_sort = sort
        if reverse is not None:
            self.settings.sort_reversed = reverse
        self.settings.save()

    @property
    def folder(self) -> Path | None:
        """The folder being browsed (None: above several music folders)."""
        stored = Path(self.settings.listen_folder) if self.settings.listen_folder else None
        return self.tree.valid(stored)

    def open_folder(self, folder: Path | None) -> None:
        self.settings.listen_folder = str(folder) if folder else ""
        self.settings.save()

    def can_go_up(self) -> bool:
        if self.view == "playlists":
            return self.open_list is not None
        return self.view == "folders" and len(self.tree.crumbs(self.folder)) > 1

    def go_up(self) -> bool:
        if not self.can_go_up():
            return False
        if self.view == "playlists":
            self.open_list = None
            return True
        self.open_folder(self.tree.crumbs(self.folder)[-2][1])
        return True

    def toggle_tag(self, tag: str, on: bool) -> None:
        self.selected_tags = [t for t in self.selected_tags if t.casefold() != tag.casefold()]
        if on:
            self.selected_tags.append(tag)

    def set_tag_mode(self, mode: str) -> None:
        self.settings.tag_mode = mode
        self.settings.save()

    def available_tags(self) -> tuple[list[str], list[str]]:
        return self.tree.available_tags(self.library.tracks(ALL))

    def update_tree(self) -> None:
        """The folders, built again only when something in the library or their tags changed."""
        folders = self.settings.music_folders()
        key = (folders, self.library.db.total_changes, self.edits)
        if key != self._tree_key:
            tracks = self.library.tracks(ON_DEVICE)
            self.tree = FolderTree(folders, tracks, self.folder_tags)
            self._by_path = {t.path: t for t in tracks}
            self._tree_key = key

    def listen(self, text: str = "") -> ListenView:
        """The Listen screen's contents for the current view, folder, sort, text and tags."""
        self.update_tree()
        text = text.strip().lower()
        reverse, mode = self.settings.sort_reversed, self.settings.tag_mode
        filtering = bool(text or self.selected_tags)
        match = lambda t: not text or text in f"{t.title} {t.artist} {t.album} {t.tags}".lower()  # noqa: E731
        if self.view == "playlists":
            playlist = next((p for p in self.playlists if p.path == self.open_list), None)
            if playlist is None:
                self.open_list = None
                shown = [p for p in self.playlists if text in p.name.lower()]
                return ListenView([], [], [], {}, bool(text), playlists=shown)
            tracks = [t for t in self.playlist_tracks(playlist) if match(t)]
            return ListenView([], [], tracks, {}, bool(text), playlist=playlist)
        if self.view == "tracks":
            tracks = self.tree.filter(self.library.tracks(self.which, text), self.selected_tags, mode)
            return ListenView([], [], browse.sort_tracks(tracks, self.sort, reverse), {}, filtering)
        folder = self.folder
        crumbs = self.tree.crumbs(folder)
        if not filtering:
            listing = self.tree.listing(folder, self.sort, reverse)
            return ListenView(crumbs, listing.folders, listing.tracks, {}, False)
        tracks = self.tree.filter([t for t in self.tree.below(folder, self.sort, reverse) if match(t)],
                                  self.selected_tags, mode)
        contexts = {}
        for track in tracks:
            parent = Path(track.path).parent
            root = folder or self.tree.root_of(parent)
            if root is not None and parent != root:
                contexts[track.id] = str(parent.relative_to(root))
        return ListenView(crumbs, [], tracks, contexts, True)

    def everything(self, shown: ListenView) -> list[Track]:
        """What Play All plays: the folder and everything below it, or the list shown."""
        if self.view == "folders" and not shown.filtering:
            return self.tree.below(self.folder, self.sort, self.settings.sort_reversed)
        return [t for t in shown.tracks if t.on_device]

    def below(self, folder: Path) -> list[Track]:
        return self.tree.below(folder, self.sort, self.settings.sort_reversed)

    def start_many(self, tracks: list[Track], shuffle: bool = False) -> Track | None:
        """Play these tracks from the first (or in a random order)."""
        tracks = [t for t in tracks if t.on_device]
        if not tracks:
            return None
        tracks = browse.shuffled(tracks) if shuffle else tracks
        return self.start(tracks, tracks[0])

    # ----- stars, tags and playlists -----

    def rate(self, track: Track, stars: int) -> str:
        self.library.set_rating(track.id, stars)
        return self._write_file(track, rating=stars)

    def set_tags(self, track: Track, tags: list[str]) -> str:
        tags = filetags.split_tags(filetags.join_tags(tags))
        self.library.set_tags(track.id, tags)
        return self._write_file(track, tags=tags)

    def _write_file(self, track: Track, **changes) -> str:
        """Into the file, which carries them to the other devices. Returns what went wrong, if anything."""
        self.edits += 1
        try:
            filetags.write(Path(track.path), **changes)
            self.library.file_written(track.id)
        except filetags.UnsupportedFile as e:
            return f"{e}: kept on this phone only"
        except Exception as e:  # noqa: BLE001  (mutagen raises many kinds)
            return NO_ACCESS if is_no_access(e) else f"Could not write to the file: {e}"
        return ""

    def set_folder_tags(self, folder: Path, tags: list[str]) -> None:
        self.edits += 1
        browse.write_folder_tags(folder, tags)
        self.folder_tags = {**(self.folder_tags or {}), folder: browse.read_folder_tags(folder)}

    # ----- moving and deleting -----

    def _check_inside(self, path: Path) -> None:
        """Only what is in the music folders, and never one of those folders themselves."""
        folders = self.settings.music_folders()
        if not any(f in path.parents for f in folders) or ".." in path.parts or path.is_symlink():
            raise ValueError(f"{path.name} is not in the music folders")
        if path == self.music_folder or path in self.music_folder.parents:
            raise ValueError(f"“{path.name}” is where Musiqiya keeps its playlists and statistics: it has to stay")

    def destinations(self, moving: Path) -> list[tuple[str, Path]]:
        """(name, folder) of the folders `moving` can go to, as a tree read from top to bottom."""
        self.update_tree()
        roots = self.settings.music_folders()
        folders = {f for f in [*self.tree.entries, *roots, self.music_folder]
                   if f != moving and moving not in f.parents and f != moving.parent and f.is_dir()}

        def name(folder: Path) -> str:
            root = next((r for r in roots if r == folder or r in folder.parents), folder)
            return " / ".join((root.name, *folder.relative_to(root).parts))
        return sorted(((name(f), f) for f in folders), key=lambda d: browse.natural_key(d[0]))

    def new_folder(self, parent: Path, name: str) -> Path:
        name = playlists.safe_name(name)
        if not name:
            raise ValueError("Give the folder a name")
        folder = parent / name
        self._check_inside(folder)
        folder.mkdir(exist_ok=True)
        return folder

    def move(self, path: Path, into: Path) -> None:
        """Move a song or a folder; playlists and what is playing follow it."""
        self._check_inside(path)
        self.edits += 1
        if path.is_dir():
            moves = self.library.move_folder(path, into / path.name)
        else:
            track = self.tracks_by_path().get(str(path))
            if track is None:
                raise FileNotFoundError(f"{path.name} is not there any more")
            moves = dict([self.library.move(track.id, into)])
        for track in self.queue:
            target = moves.get(Path(track.path)) if track.path else None
            if target is not None:
                track.id = f"file:{target}" if track.id.startswith("file:") else track.id
                track.path = str(target)
        if self.folder_tags:
            target = into / path.name
            self.folder_tags = {target / f.relative_to(path) if f == path or path in f.parents else f: tags
                                for f, tags in self.folder_tags.items()}
        playlists.apply_moves(self.playlists, moves, self.tracks_by_path())

    def contents(self, folder: Path) -> tuple[int, int]:
        """(songs, other files) in a folder and its subfolders: what deleting it would delete."""
        songs = len(self.tree.below(folder))
        return songs, max(0, sum(len(files) for _, _, files in os.walk(folder)) - songs)

    def delete(self, path: Path) -> bool:
        """Delete a song or a folder for good. True if what was playing went with it: the song
        that follows is then the one to load (see `resume_queue`)."""
        self._check_inside(path)
        self.edits += 1
        try:
            if path.is_dir():
                shutil.rmtree(path)
            else:
                path.unlink(missing_ok=True)
        finally:      # a folder may be deleted only in part
            gone = {p for t in [*self.tracks_by_path().values(), *self.queue]
                    if (p := t.path) and (Path(p) == path or path in Path(p).parents) and not os.path.exists(p)}
            playing = self.current is not None and self.current.path in gone
            if playing:
                self.finish()
            self.index -= sum(1 for t in self.queue[:max(self.index, 0)] if t.path in gone)
            self.queue = [t for t in self.queue if t.path not in gone]
            for file in gone:
                self.library.forget_files(Path(file))
        return playing

    def resume_queue(self) -> Track | None:
        """Load what the queue is at, after the song playing was deleted."""
        if self.current is None:
            self.queue, self.index = [], -1
        return self._load()

    def tracks_by_path(self) -> dict[str, Track]:
        self.update_tree()
        return self._by_path

    def playlist_tracks(self, playlist: Playlist) -> list[Track]:
        """Its songs that are on this phone, in order."""
        here = self.tracks_by_path()
        return [here[str(e)] for e in playlist.entries if str(e) in here]

    def create_playlist(self, name: str) -> Playlist:
        """Raises ValueError or OSError, with a message to show."""
        self.edits += 1
        playlist = playlists.create(self.music_folder, name)
        self.playlists = sorted(self.playlists + [playlist], key=lambda p: (p.name.lower(), str(p.path)))
        return playlist

    def _change_playlist(self, playlist: Playlist, entries: list[Path]) -> None:
        """What is on the screen changes only once it is written."""
        self.edits += 1
        playlists.write(Playlist(playlist.path, entries), self.tracks_by_path())
        playlist.entries = entries

    def set_in_playlist(self, playlist: Playlist, track: Track, on: bool) -> None:
        path = Path(track.path)
        if on != (path in playlist.entries):
            self._change_playlist(playlist, playlist.entries + [path] if on
                                  else [e for e in playlist.entries if e != path])

    def move_in_playlist(self, playlist: Playlist, track: Track, delta: int) -> None:
        """Before or after its neighbour among the songs on this phone (others stay where they are)."""
        here = [t.path for t in self.playlist_tracks(playlist)]
        index = here.index(track.path)
        if not 0 <= index + delta < len(here):
            return
        entries = list(playlist.entries)
        a, b = entries.index(Path(track.path)), entries.index(Path(here[index + delta]))
        entries[a], entries[b] = entries[b], entries[a]
        self._change_playlist(playlist, entries)

    def rename_playlist(self, playlist: Playlist, name: str) -> Playlist:
        self.edits += 1
        renamed = playlists.rename(playlist, name)
        self.playlists = sorted([renamed if p is playlist else p for p in self.playlists],
                                key=lambda p: (p.name.lower(), str(p.path)))
        if self.open_list == playlist.path:
            self.open_list = renamed.path
        return renamed

    def delete_playlist(self, playlist: Playlist) -> None:
        """The playlist only: the music stays."""
        self.edits += 1
        playlist.path.unlink(missing_ok=True)
        self.playlists = [p for p in self.playlists if p is not playlist]
        self.open_list = None

    # ----- asking the computer for songs -----

    def on_phone(self, track_id: str) -> bool:
        track = self.library.get(track_id)
        return track is not None and track.on_device

    def ask_for(self, track: Track, on: bool = True) -> None:
        """The computer downloads it once the music folder is synced. Raises OSError if the list can't be written."""
        if on:
            self.wanted.add(track)
        else:
            self.wanted.remove(track.id)

    # ----- playing -----

    def mix_in(self) -> None:
        """Forgotten songs among the ones coming next, if Settings says so."""
        if self.settings.mix_forgotten and self.current is not None:
            tracks = self.library.tracks(ON_DEVICE)
            self.queue = rediscover.mix(self.queue, self.index, tracks,
                                        FolderTree(self.settings.music_folders(), tracks), self.playlists)

    def start_forgotten(self) -> Track | None:
        tracks = rediscover.pick(self.library.tracks(ON_DEVICE), 50)
        return self.start(tracks, tracks[0], mix=False) if tracks else None

    @property
    def current(self) -> Track | None:
        return self.queue[self.index] if 0 <= self.index < len(self.queue) else None

    def start(self, tracks: list[Track], track: Track, mix: bool = True) -> Track | None:
        """Play `track`; the tracks after it in `tracks` (those on the phone) follow."""
        self.finish()
        self.queue = [t for t in tracks if t.on_device]
        ids = [t.id for t in self.queue]
        self.index = ids.index(track.id) if track.id in ids else -1
        if mix:
            self.mix_in()
        return self._load()

    def report(self, position: float, playing: bool) -> None:
        """The player's position (seconds) and state, as it reports them.

        What was heard is saved every few seconds and when playing stops, so
        that it still counts if Android closes the app before the track ends.
        """
        self.position = position
        self.clock.tick(position, playing)
        if self.clock.heard - self._saved >= SAVE_EVERY_S or (not playing and self.clock.heard > self._saved):
            self.save_pending()

    def seeked(self, position: float) -> None:
        """The user moved to `position`: the jump itself was not heard."""
        self.position = position
        self.clock.jump(position)

    @property
    def heard_now(self) -> float:
        """Seconds heard of the current track, not recorded yet."""
        return self.clock.heard if self.current is not None else 0.0

    def ended(self, before: float, now: float, duration: float) -> bool:
        """Whether two successive positions show the track reached its end.

        It either stays at the end, or the player went back to the start on
        its own once done (the "completed" event may never arrive).
        """
        if duration <= 0 or before < duration - END_SLACK_S:
            return False
        return before <= now <= before + 0.1 or now < 1.0

    def finish(self) -> tuple[float, bool] | None:
        """Record what was heard of the current track: (seconds, counted as a play)."""
        heard = self.clock.reset()
        self._drop_pending()
        track = self.current
        if track is None or heard <= 0:
            return None
        counted = counts_as_play(heard, track.duration)
        self.library.record_listen(track.id, heard, counted)
        self.trace(f"recorded {heard:.0f} s of {track.title}" + (" (a play)" if counted else ""))
        return heard, counted

    # ----- what was heard before the app was closed -----

    def save_pending(self) -> None:
        track = self.current
        if track is None or self.clock.heard <= 0:
            return
        self._saved = self.clock.heard
        try:
            tmp = self.pending_path.with_suffix(".tmp")
            tmp.write_text(json.dumps({"track": track.id, "seconds": self._saved, "at": time.time()}))
            os.replace(tmp, self.pending_path)
        except OSError:
            pass

    def _drop_pending(self) -> None:
        self._saved = 0.0
        self.pending_path.unlink(missing_ok=True)

    def record_pending(self) -> tuple[float, bool] | None:
        """Record a listen saved by a run of the app that was closed before it could."""
        try:
            data = json.loads(self.pending_path.read_text())
            track_id, heard = str(data["track"]), float(data["seconds"])
        except (OSError, ValueError, KeyError, TypeError):
            self.pending_path.unlink(missing_ok=True)
            return None
        self.pending_path.unlink(missing_ok=True)
        track = self.library.get(track_id)
        if track is None or heard <= 0:
            return None
        counted = counts_as_play(heard, track.duration)
        self.library.record_listen(track.id, heard, counted)
        self.trace(f"recorded {heard:.0f} s of {track.title}, heard before the app closed")
        return heard, counted

    # ----- a trace of the player, shown in Settings -----

    def trace(self, event: str) -> None:
        self.trace_lines.append(f"{time.strftime('%d %H:%M:%S')} {event}")
        try:
            self.trace_path.write_text("\n".join(self.trace_lines) + "\n")
        except OSError:
            pass

    def _read_trace(self) -> list[str]:
        try:
            return self.trace_path.read_text().splitlines()[-TRACE_LINES:]
        except OSError:
            return []

    def next(self) -> Track | None:
        self.finish()
        self.index += 1
        if self.index >= len(self.queue):
            self.queue, self.index = [], -1
            return None
        return self._load()

    def previous(self) -> Track | None:
        self.finish()
        if self.position <= RESTART_AFTER_S and self.index > 0:
            self.index -= 1
        return self._load()

    def stop(self) -> None:
        self.finish()
        self.queue, self.index = [], -1

    def _load(self) -> Track | None:
        self.position = 0.0
        self.clock.reset()
        self._drop_pending()
        self.clock.tick(0.0, True)
        return self.current

    # ----- statistics -----

    def stats(self) -> Stats:
        lib = self.library
        totals = lib.listen_totals()
        by_device = [(self.settings.device if device is None else device, plays, seconds)
                     for device, seconds, plays in lib.device_totals()]
        grid = carbon.grid_intensity(self.settings.country)
        now = self.heard_now        # the track playing counts before it is recorded
        if now:
            here = self.settings.device
            if here not in [name for name, _, _ in by_device]:
                by_device.insert(0, (here, 0, 0.0))
            by_device = [(name, plays, seconds + now if name == here else seconds)
                         for name, plays, seconds in by_device]
        return Stats(plays=int(totals["plays"]), seconds=totals["measured"] + totals["estimated"] + now,
                     measured=totals["measured"] + now, by_device=by_device, downloaded=lib.downloaded_bytes(),
                     savings=savings.compare(lib.play_history(), lib.downloaded_bytes(),
                                             self.settings.kwh_per_gb, grid.g_per_kwh),
                     grid=grid)
