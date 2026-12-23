"""Songs you have but have not listened to in a long time (or never), and which of them go with what is playing.

Shared by the computer and the phone. Everything is worked out from the
library on the device; nothing is asked to any service.
"""
from __future__ import annotations

import random
import time
from pathlib import Path
from typing import Iterable

from . import filetags
from .browse import FolderTree
from .library import Track
from .playlists import Playlist

DAY = 24 * 3600
FORGOTTEN_AFTER = 180 * DAY     # not played for this long
NEW_FOR = 30 * DAY              # a song never played counts as forgotten only after this long here
SUGGEST_EVERY = 7 * DAY
MIX_EVERY = 4                   # songs of what was chosen between two mixed in
MIX_MOST = 25                   # mixed into one queue


def silent_since(track: Track) -> float:
    """When it was last played, or arrived if it never was."""
    return track.last_played or track.downloaded_at or track.added_at or 0.0


def is_forgotten(track: Track, now: float) -> bool:
    return now - silent_since(track) > (FORGOTTEN_AFTER if track.last_played else NEW_FOR)


def forgotten(tracks: Iterable[Track], now: float | None = None) -> list[Track]:
    """The forgotten songs among `tracks` (those on this device), the longest silent first."""
    now = time.time() if now is None else now
    return sorted((t for t in tracks if is_forgotten(t, now) and t.on_device), key=silent_since)


def pick(tracks: Iterable[Track], count: int, now: float | None = None,
         rng: random.Random | None = None) -> list[Track]:
    """`count` forgotten songs at random; songs with stars come up more often."""
    pool = forgotten(tracks, now)
    chance = (rng or random).random
    return sorted(pool, key=lambda t: chance() ** (1 / (1 + t.rating)), reverse=True)[:count]


def how_long(track: Track, now: float | None = None) -> str:
    """"You have never listened to it" / "… in 8 months"."""
    if not track.last_played:
        return "You have never listened to it"
    months = max(1, int(((time.time() if now is None else now) - track.last_played) / (30.4 * DAY)))
    if months >= 24:
        return f"You have not listened to it in {months // 12} years"
    return f"You have not listened to it in {months} month{'s' if months != 1 else ''}"


class _Traits:
    """What songs are compared by: artist, tags (their own and their folders'), folder names, playlists."""

    def __init__(self, tree: FolderTree, playlists: Iterable[Playlist]):
        self.tree = tree
        self.lists: dict[str, set[str]] = {}
        for playlist in playlists:
            for entry in playlist.entries:
                self.lists.setdefault(str(entry), set()).add(str(playlist.path))
        self.known: dict[str, tuple[str, set[str], set[str], set[str]]] = {}

    def of(self, track: Track) -> tuple[str, set[str], set[str], set[str]]:
        if track.id not in self.known:
            tags = {t.casefold() for t in filetags.split_tags(track.tags)}
            tags |= {t.casefold() for t, _, kind in self.tree.inherited_tags(track) if kind == "folder"}
            names = {str(folder) for folder in self.tree.folder_names(track)}
            self.known[track.id] = (track.artist.casefold(), tags, names, self.lists.get(track.path or "", set()))
        return self.known[track.id]

    def likeness(self, a: Track, b: Track) -> int:
        (artist_a, tags_a, names_a, lists_a), (artist_b, tags_b, names_b, lists_b) = self.of(a), self.of(b)
        return (3 * bool(artist_a and artist_a == artist_b) + 2 * len(tags_a & tags_b)
                + 2 * len(lists_a & lists_b) + len(names_a & names_b))


def mix(queue: list[Track], start: int, library: Iterable[Track], tree: FolderTree, playlists: Iterable[Playlist],
        now: float | None = None, rng: random.Random | None = None) -> list[Track]:
    """`queue` with a forgotten song that goes with its neighbours after every few songs from `start` on.
    Songs with nothing in common are never mixed in. The songs up to `start` keep their places."""
    here = {t.id for t in queue}
    candidates = [t for t in forgotten(library, now) if t.id not in here]
    traits = _Traits(tree, playlists)
    chance = (rng or random).random
    result, mixed = list(queue[:start]), 0
    for index in range(start, len(queue), MIX_EVERY):
        group = queue[index:index + MIX_EVERY]
        result += group
        if len(group) < MIX_EVERY or mixed >= MIX_MOST or not candidates:
            continue
        likeness, _, best = max(((sum(traits.likeness(c, t) for t in group), chance(), n)
                                 for n, c in enumerate(candidates)))
        if likeness > 0:
            result.append(candidates.pop(best))
            mixed += 1
    return result
