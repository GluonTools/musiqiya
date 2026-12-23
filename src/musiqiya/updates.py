"""Whether there is a newer version: asked to GitHub at most once a day, and only if Preferences allows it.

The request says nothing about the user, the version used or the music. Nothing is downloaded or installed: the
window links to the releases page.
"""
from __future__ import annotations

import json
import os
import re
import urllib.request
from pathlib import Path

LATEST = "https://api.github.com/repos/GluonTools/musiqiya/releases/latest"     # without pre-releases
DOWNLOAD_PAGE = "https://github.com/GluonTools/musiqiya/releases/latest"
EVERY = 24 * 3600           # seconds
APT_SOURCE = Path("/etc/apt/sources.list.d/musiqiya.sources")   # set up as the README says
OFF = "MUSIQIYA_NO_UPDATE_CHECK"     # environment variable, for automatic runs


def _parts(text) -> tuple[int, ...] | None:
    """(1, 2, 3) for "1.2.3" or "v1.2.3", None for anything else."""
    found = re.fullmatch(r"v?(\d{1,6})\.(\d{1,6})\.(\d{1,6})", text) if isinstance(text, str) else None
    return tuple(map(int, found.groups())) if found else None


def from_apt() -> bool:
    """New versions arrive with the system's updates: no need to tell about them here."""
    return APT_SOURCE.exists()


def is_newer(found, current) -> bool:
    found, current = _parts(found), _parts(current)
    return bool(found and current and found > current)


def _fetch() -> bytes:
    request = urllib.request.Request(LATEST, headers={"User-Agent": "musiqiya",
                                                      "Accept": "application/vnd.github+json"})
    with urllib.request.urlopen(request, timeout=10) as response:
        return response.read(1024 * 1024)


def latest_version() -> str:
    """The version of the latest release. Raises OSError or ValueError when it cannot be known."""
    answer = json.loads(_fetch())
    tag = answer.get("tag_name") if isinstance(answer, dict) else None
    if _parts(tag) is None:
        raise ValueError(f"not a version: {tag!r}")
    return tag.removeprefix("v")


def is_due(checked_at, now: float) -> bool:
    """Not asked in the last day. A date in the future (the clock was wrong) does not stop it."""
    return OFF not in os.environ and not (isinstance(checked_at, (int, float)) and 0 <= now - checked_at < EVERY)
