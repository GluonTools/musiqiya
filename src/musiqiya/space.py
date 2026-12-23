"""A limit for the disk space the music takes: which songs to propose deleting when it is passed.

Only a proposal: the user sees the list and decides. Songs with stars, songs
in playlists and songs that arrived lately are never proposed.
"""
from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Iterable

from .library import StorageReport, Track

GB = 1024 ** 3
KEEP_NEW_FOR = 30 * 24 * 3600   # a song this new had no time to be played


@dataclass
class Proposal:
    used: int
    limit: int
    songs: list[tuple[Track, int]]      # (song, size), the least played first

    @property
    def freed(self) -> int:
        return sum(size for _, size in self.songs)

    @property
    def enough(self) -> bool:
        """Whether deleting them all gets below the limit."""
        return self.used - self.freed <= self.limit


def propose(report: StorageReport, tracks: Iterable[Track], in_playlists: Iterable[str], limit: int,
            now: float | None = None) -> Proposal | None:
    """The least played songs whose deletion gets below `limit` bytes; None when it is not passed (or is 0)."""
    if limit <= 0 or report.total_size <= limit:
        return None
    now = time.time() if now is None else now
    sizes = {str(f.path): f.size for f in report.files}
    kept = set(in_playlists)
    candidates = [t for t in tracks if t.path in sizes and t.path not in kept and not t.rating
                  and now - max(t.downloaded_at or 0, t.added_at or 0, t.last_played or 0) > KEEP_NEW_FOR]
    candidates.sort(key=lambda t: (t.plays, t.last_played or 0, -sizes[t.path]))
    proposal = Proposal(report.total_size, limit, [])
    for track in candidates:
        if proposal.enough:
            break
        proposal.songs.append((track, sizes[track.path]))
    return proposal
