"""Measuring listening: seconds actually heard, and when a listen counts as a play.

The player reports its position a few times a second; the clock adds the time
between two reports while playing. A jump (a seek forward or back) is not
counted, so skipping through a track does not inflate the figures. A position
that moved no faster than the clock on the wall is listening, even across a
long gap between reports (a phone may report rarely with its screen off).

A listen counts as a play when at least half the track was heard, or four
minutes of it (the rule Last.fm uses), whichever comes first. Heard time
always counts towards listening time and the savings, even below that.
"""
from __future__ import annotations

import time

MAX_STEP_S = 2.0         # a step this short is always listening (reports are not exactly on time)
WALL_SLACK_S = 1.0       # longer steps count if the wall clock moved at least this close to as much
PLAY_AFTER_S = 240.0     # four minutes heard is always a play
MIN_PLAY_S = 15.0        # very short tracks: at least this much (or all of them)


class ListenClock:
    def __init__(self, clock=time.monotonic):
        self.heard = 0.0
        self._clock = clock
        self._last: float | None = None
        self._last_at = 0.0

    def tick(self, position: float, playing: bool) -> None:
        """The player's position (seconds) now, and whether it is playing."""
        now = self._clock()
        if playing and self._last is not None:
            step = position - self._last
            if 0 < step <= max(MAX_STEP_S, now - self._last_at + WALL_SLACK_S):
                self.heard += step
        self._last = position if playing else None
        self._last_at = now

    def jump(self, position: float) -> None:
        """The listener moved to `position`: listening goes on from there."""
        if self._last is not None:
            self._last, self._last_at = position, self._clock()

    def reset(self) -> float:
        heard, self.heard, self._last = self.heard, 0.0, None
        return heard


def counts_as_play(heard: float, duration: float | None) -> bool:
    if heard <= 0:
        return False
    if not duration:
        return heard >= PLAY_AFTER_S / 2
    return heard >= min(PLAY_AFTER_S, max(duration / 2, min(MIN_PLAY_S, duration * 0.9)))
