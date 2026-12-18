"""What listening to local files instead of streaming saved: data, energy, CO2.

Every play opened from Musiqiya counts as one full listen of the track. Two
comparisons, since it depends on what you would have streamed instead:

- a YouTube video, at 480p: about 1.1 Mbit/s (YouTube's recommended speed
  for SD 480p; music videos often play at 720p, 2.5 Mbit/s, so this is low);
- audio only (YouTube Music, Spotify…): about 128 kbit/s.

Downloads are subtracted: a track downloaded and never played saved nothing.

Energy: data moved × energy per GB (networks and data centres). Published
estimates range from about 0.005 to 0.06 kWh/GB depending on the year, the
network (fixed or mobile) and what is counted; the default is in the middle
and can be changed in Preferences. CO2: energy × the carbon intensity of
electricity where you are (see carbon.py). Treat the energy and CO2 figures as
orders of magnitude; the data figure is much firmer.
"""
from __future__ import annotations

import time
from dataclasses import dataclass

VIDEO_KBPS = 1100
AUDIO_KBPS = 128
DEFAULT_KWH_PER_GB = 0.02
KWH_PER_GB_RANGE = (0.005, 0.06)
GB = 1e9
COMPARISONS = {"video": ("Instead of YouTube videos", f"Streaming at 480p, about {VIDEO_KBPS / 1000:.1f} Mbit/s"),
               "audio": ("Instead of audio streaming", f"YouTube Music, Spotify…, about {AUDIO_KBPS} kbit/s")}


@dataclass
class Savings:
    streamed_bytes: float    # what streaming those plays would have moved
    downloaded_bytes: float  # what the downloads moved
    kwh_per_gb: float
    g_per_kwh: float

    @property
    def saved_bytes(self) -> float:
        return self.streamed_bytes - self.downloaded_bytes

    @property
    def kwh(self) -> float:
        return self.saved_bytes / GB * self.kwh_per_gb

    @property
    def grams_co2(self) -> float:
        return self.kwh * self.g_per_kwh


@dataclass
class Usage:
    plays: int
    seconds: int             # listening time (full listens)
    plays_last_30_days: int
    unknown_length: int      # plays of tracks whose length is unknown: not counted in the savings


def usage(history: list[tuple[str, float, int | None]], now: float | None = None) -> Usage:
    now = now or time.time()
    month_ago = now - 30 * 24 * 3600
    return Usage(plays=len(history),
                 seconds=sum(s or 0 for _, _, s in history),
                 plays_last_30_days=sum(1 for _, at, _ in history if at >= month_ago),
                 unknown_length=sum(1 for _, _, s in history if not s))


def savings(listened_seconds: float, downloaded_bytes: float, kbps: float,
            kwh_per_gb: float = DEFAULT_KWH_PER_GB, g_per_kwh: float = 0.0) -> Savings:
    return Savings(listened_seconds * kbps * 1000 / 8, downloaded_bytes, kwh_per_gb, g_per_kwh)


def compare(history, downloaded_bytes: float, kwh_per_gb: float, g_per_kwh: float) -> dict[str, Savings]:
    seconds = sum(s or 0 for _, _, s in history)
    return {"video": savings(seconds, downloaded_bytes, VIDEO_KBPS, kwh_per_gb, g_per_kwh),
            "audio": savings(seconds, downloaded_bytes, AUDIO_KBPS, kwh_per_gb, g_per_kwh)}


def format_bytes(n: float) -> str:
    sign = "−" if n < 0 else ""
    n = abs(n)
    for unit, size in (("GB", 1e9), ("MB", 1e6), ("KB", 1e3)):
        if n >= size:
            value = n / size
            return f"{sign}{value:.1f} {unit}" if value < 100 else f"{sign}{value:.0f} {unit}"
    return f"{sign}{n:.0f} B"


def format_energy(kwh: float) -> str:
    sign = "−" if kwh < 0 else ""
    kwh = abs(kwh)
    if kwh >= 1:
        return f"{sign}{kwh:.1f} kWh"
    return f"{sign}{kwh * 1000:.1f} Wh" if kwh * 1000 < 100 else f"{sign}{kwh * 1000:.0f} Wh"


def format_co2(grams: float) -> str:
    sign = "−" if grams < 0 else ""
    grams = abs(grams)
    if grams >= 1000:
        return f"{sign}{grams / 1000:.1f} kg CO₂"
    return f"{sign}{grams:.1f} g CO₂" if grams < 10 else f"{sign}{grams:.0f} g CO₂"


def format_hours(seconds: float) -> str:
    hours, rest = divmod(int(seconds), 3600)
    return f"{hours} h {rest // 60:02d} min" if hours else f"{rest // 60} min"
