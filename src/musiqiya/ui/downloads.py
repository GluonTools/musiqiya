"""Downloads in progress: run on worker threads, reported on the main thread."""
from __future__ import annotations

import copy
from pathlib import Path
from typing import Callable

from gi.repository import GLib

from ..library import Track
from .common import in_background


MAX_PARALLEL = 2   # downloads at a time; the rest wait their turn


class Downloads:
    def __init__(self, backend, on_finished: Callable[[Track], None], on_failed: Callable[[Track, Exception], None]):
        self.backend = backend
        self.on_finished = on_finished
        self.on_failed = on_failed
        self.active: dict[str, tuple[float | None, str]] = {}   # track id -> (fraction, status), queued included
        self.queue: list[tuple[Track, Path, str]] = []           # waiting their turn
        self.running = 0
        self.listeners: list[Callable[[str], None]] = []          # called with a track id when it changes

    def state(self, track_id: str) -> tuple[float | None, str] | None:
        return self.active.get(track_id)

    def start(self, track: Track, folder: Path, audio_format: str) -> bool:
        """Queue a download; False if that track is already downloading or waiting."""
        if track.id in self.active:
            return False
        self.active[track.id] = (0.0, "Waiting")
        self.queue.append((copy.copy(track), Path(folder), audio_format))
        self._notify(track.id)
        self._next()
        return True

    def _next(self) -> None:
        while self.queue and self.running < MAX_PARALLEL:
            job, folder, audio_format = self.queue.pop(0)
            self.running += 1
            self.active[job.id] = (0.0, "Starting")
            self._notify(job.id)
            track_id = job.id

            def progress(fraction, status, track_id=track_id):  # worker thread
                GLib.idle_add(self._progress, track_id, fraction, status)

            in_background(lambda job=job, folder=folder, fmt=audio_format, progress=progress:
                          self.backend.download(job, folder, fmt, progress),
                          lambda result, track_id=track_id: self._done(track_id, result),
                          lambda error, job=job: self._failed(job, error))

    def _progress(self, track_id: str, fraction: float | None, status: str) -> bool:
        if track_id in self.active:
            self.active[track_id] = (fraction, status)
            self._notify(track_id)
        return False

    def _done(self, track_id: str, track: Track) -> bool:
        self.running -= 1
        self.active.pop(track_id, None)
        self.on_finished(track)
        self._notify(track_id)
        self._next()
        return False

    def _failed(self, track: Track, error: Exception) -> bool:
        self.running -= 1
        self.active.pop(track.id, None)
        self.on_failed(track, error)
        self._notify(track.id)
        self._next()
        return False

    def _notify(self, track_id: str) -> None:
        for listener in list(self.listeners):
            listener(track_id)
