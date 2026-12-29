"""Ways to look at the music: sorted lists, folders to browse, and tags inherited from folders.

Shared by the computer and the phone, so both show the same thing.

A song's tags are its own (stored in the file, see filetags) plus the ones it
inherits from the folders above it, up to the music folder:
- tags given to a folder, kept in a hidden `.musiqiya-folder` file inside it
  (so they move and sync with the folder);
- the folders' names themselves ("Folklore", "Chango Spasiuk"), kept apart
  since there are many of them.
Inherited tags are never written into the files: a song moved to another
folder takes that folder's tags instead.
"""
from __future__ import annotations

import json
import os
import random
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable

from . import filetags
from .library import Track

FOLDER_FILE = ".musiqiya-folder"

# sort key -> (label, descending by default)
SORTS = {
    "name": ("File name", False),
    "plays": ("Most played", True),
    "title": ("Title", False),
    "artist": ("Artist", False),
    "added": ("Recently added", True),
    "played": ("Recently played", True),
    "length": ("Length", False),
}
TRACK_SORTS = ["plays", "title", "artist", "added", "played", "length"]
FOLDER_SORTS = ["name", "plays", "title", "added"]
ALL_TAGS, ANY_TAG = "all", "any"


def natural_key(text: str) -> tuple:
    """Sorts "2 Song" before "10 Song", ignoring case and accents' case."""
    return tuple((0, int(part), "") if part.isdigit() else (1, 0, part.casefold())
                 for part in re.split(r"(\d+)", text) if part)


def _sort_key(sort: str):
    if sort == "name":
        return lambda t: natural_key(Path(t.path).name if t.path else t.title)
    if sort == "plays":
        return lambda t: (t.plays, t.last_played or 0)
    if sort == "title":
        return lambda t: natural_key(t.title)
    if sort == "artist":
        return lambda t: (natural_key(t.artist), natural_key(t.album), natural_key(t.title))
    if sort == "added":
        return lambda t: t.downloaded_at or t.added_at or 0
    if sort == "played":
        return lambda t: t.last_played or 0
    if sort == "length":
        return lambda t: t.duration or 0
    raise ValueError(f"unknown sort: {sort}")


def sort_tracks(tracks: Iterable[Track], sort: str = "plays", reverse: bool = False) -> list[Track]:
    """Sorted by `sort` in its usual direction (most played first, A to Z…); `reverse` flips it."""
    descending = SORTS[sort][1] != reverse
    ordered = sorted(tracks, key=lambda t: natural_key(t.title))             # ties: by title
    return sorted(ordered, key=_sort_key(sort), reverse=descending)


def shuffled(tracks: list[Track], rng: random.Random | None = None) -> list[Track]:
    result = list(tracks)
    (rng or random).shuffle(result)
    return result


# ----- folders -----

@dataclass
class FolderEntry:
    path: Path
    name: str
    songs: int = 0        # below it, at any depth
    plays: int = 0
    added: float = 0.0    # the newest song below it
    tags: list[str] = field(default_factory=list)   # given to this folder itself


@dataclass
class Listing:
    folder: Path | None                 # None: the top, above several music folders
    folders: list[FolderEntry]
    tracks: list[Track]


class FolderTree:
    """The music folders as folders of songs, built from the library (no disk walk)."""

    def __init__(self, roots: Iterable[Path], tracks: Iterable[Track],
                 folder_tags: dict[Path, list[str]] | None = None):
        """`folder_tags`: the tags given to folders, if already read (else they are read now)."""
        self.roots = [Path(r) for r in roots]
        self.direct: dict[Path, list[Track]] = {}      # folder -> songs right in it
        self.children: dict[Path, set[Path]] = {}      # folder -> subfolders holding songs
        self.entries: dict[Path, FolderEntry] = {}
        for track in tracks:
            if not track.path:
                continue
            path = Path(track.path)
            root = self.root_of(path)
            if root is None:
                continue
            folder = path.parent
            self.direct.setdefault(folder, []).append(track)
            while True:
                entry = self.entries.setdefault(folder, FolderEntry(folder, folder.name))
                entry.songs += 1
                entry.plays += track.plays
                entry.added = max(entry.added, track.downloaded_at or track.added_at or 0)
                if folder == root:
                    break
                self.children.setdefault(folder.parent, set()).add(folder)
                folder = folder.parent
        for folder, entry in self.entries.items():
            entry.tags = read_folder_tags(folder) if folder_tags is None else folder_tags.get(folder, [])

    def root_of(self, path: Path) -> Path | None:
        candidates = [r for r in self.roots if r == path or r in path.parents]
        return max(candidates, key=lambda r: len(r.parts)) if candidates else None

    @property
    def top(self) -> Path | None:
        """Where browsing starts: the music folder, or None above several."""
        return self.roots[0] if len(self.roots) == 1 else None

    def valid(self, folder: Path | None) -> Path | None:
        """`folder` if it can be shown (it may be gone since), else the top."""
        if folder is not None and (folder in self.entries or folder in self.roots):
            return folder
        return self.top

    def listing(self, folder: Path | None, sort: str = "name", reverse: bool = False) -> Listing:
        if folder is None:
            subfolders = [self.entries.get(r) or FolderEntry(r, str(r)) for r in self.roots]
            for entry in subfolders:
                entry.name = str(entry.path)
            return Listing(None, subfolders, [])
        subfolders = [self.entries[f] for f in self.children.get(folder, ())]
        if sort == "plays":
            subfolders.sort(key=lambda e: (-e.plays, natural_key(e.name)))
        elif sort == "added":
            subfolders.sort(key=lambda e: (-e.added, natural_key(e.name)))
        else:
            subfolders.sort(key=lambda e: natural_key(e.name))
        if reverse and sort in ("name", "title"):
            subfolders.reverse()
        return Listing(folder, subfolders, sort_tracks(self.direct.get(folder, []), sort, reverse))

    def below(self, folder: Path | None, sort: str = "name", reverse: bool = False) -> list[Track]:
        """Every song in `folder` and its subfolders, folder by folder, as the listing shows them."""
        listing = self.listing(folder, sort, reverse)
        result = []
        for entry in listing.folders:
            result += self.below(entry.path, sort, reverse)
        return result + listing.tracks

    def crumbs(self, folder: Path | None) -> list[tuple[str, Path | None]]:
        """(label, folder) from the top down to `folder`, for the path bar."""
        if folder is None:
            return [("Music", None)]
        root = self.root_of(folder)
        result: list[tuple[str, Path | None]] = []
        current = folder
        while root is not None and current != root:
            result.append((current.name, current))
            current = current.parent
        result.append((root.name if root else folder.name, root or folder))
        if self.top is None:
            result.append(("Music", None))
        return list(reversed(result))

    def folder_names(self, track: Track) -> list[Path]:
        """The folders between the music folder and the song, outermost first."""
        if not track.path:
            return []
        path = Path(track.path)
        root = self.root_of(path)
        if root is None:
            return []
        folders = []
        folder = path.parent
        while folder != root and root in folder.parents:
            folders.append(folder)
            folder = folder.parent
        return list(reversed(folders))

    # ----- tags -----

    def inherited_tags(self, track: Track) -> list[tuple[str, Path, str]]:
        """(tag, folder it comes from, "folder" for a folder's tag or "name" for its name)."""
        if not track.path:
            return []
        path = Path(track.path)
        root = self.root_of(path)
        result = []
        folder = path.parent
        while root is not None:
            entry = self.entries.get(folder)
            for tag in entry.tags if entry else []:
                result.append((tag, folder, "folder"))
            if folder == root:
                break
            folder = folder.parent
        result += [(f.name, f, "name") for f in self.folder_names(track)]
        return result

    def tags_of(self, track: Track, names: bool = True) -> set[str]:
        """Every tag a song has (its own and inherited), lowercased for matching."""
        own = filetags.split_tags(track.tags)
        inherited = [tag for tag, _, kind in self.inherited_tags(track) if names or kind == "folder"]
        return {t.casefold() for t in own + inherited}

    def available_tags(self, tracks: Iterable[Track]) -> tuple[list[str], list[str]]:
        """(tags: songs' own and folders' given ones; folder names), each sorted."""
        tags: dict[str, str] = {}
        names: dict[str, str] = {}
        for track in tracks:
            for tag in filetags.split_tags(track.tags):
                tags.setdefault(tag.casefold(), tag)
        for entry in self.entries.values():
            for tag in entry.tags:
                tags.setdefault(tag.casefold(), tag)
            if entry.path not in self.roots:
                names.setdefault(entry.name.casefold(), entry.name)
        by_name = lambda d: sorted(d.values(), key=natural_key)  # noqa: E731
        return by_name(tags), [n for n in by_name(names) if n.casefold() not in tags]

    def filter(self, tracks: Iterable[Track], selected: Iterable[str], mode: str = ALL_TAGS) -> list[Track]:
        """The songs having all (or any) of the `selected` tags."""
        wanted = {t.casefold() for t in selected}
        if not wanted:
            return list(tracks)
        if mode == ALL_TAGS:
            return [t for t in tracks if wanted <= self.tags_of(t)]
        return [t for t in tracks if wanted & self.tags_of(t)]


def read_folder_tags(folder: Path) -> list[str]:
    try:
        data = json.loads((Path(folder) / FOLDER_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    tags = data.get("tags") if isinstance(data, dict) else None
    return [str(t).strip() for t in tags if str(t).strip()] if isinstance(tags, list) else []


def write_folder_tags(folder: Path, tags: Iterable[str]) -> None:
    """Give a folder its tags (none: the file is removed). Other keys in the file are kept."""
    file = Path(folder) / FOLDER_FILE
    clean = []
    for tag in tags:
        tag = tag.strip()
        if tag and tag.casefold() not in {t.casefold() for t in clean}:
            clean.append(tag)
    try:
        data = json.loads(file.read_text(encoding="utf-8"))
        data = data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        data = {}
    if clean:
        data["tags"] = clean
    else:
        data.pop("tags", None)
    if not data:
        file.unlink(missing_ok=True)
        return
    temp = file.with_name(FOLDER_FILE + ".tmp")
    temp.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    os.replace(temp, file)
