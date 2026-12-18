"""Which country this computer is in, and how much CO2 its electricity emits per kWh.

The country comes from the system's time zone: no network needed and no
third party told where you are. With GNOME's "Automatic Time Zone" on, the
system sets the time zone from your internet location, so the country follows
you when you travel. The language setting is the fallback.

Grid figures ship with the app (data/carbon_intensity.json) and are refreshed
from Our World in Data when online, at most once a month.
"""
from __future__ import annotations

import csv
import io
import json
import os
import time
import urllib.request
from dataclasses import dataclass
from importlib import resources
from pathlib import Path

from . import paths

OWID_URL = ("https://ourworldindata.org/grapher/carbon-intensity-electricity.csv"
            "?v=1&csvType=full&useColumnShortNames=true")
WORLD = "WORLD"
REFRESH_AFTER_S = 30 * 24 * 3600
ZONE_TAB = Path("/usr/share/zoneinfo/zone.tab")


@dataclass
class GridIntensity:
    code: str          # ISO 3166 alpha-2, or WORLD
    name: str
    year: int
    g_per_kwh: float
    how: str           # how the country was found, for the user


# ----- grid figures -----

def latest_by_code(csv_text: str) -> dict[str, tuple[str, int, float]]:
    """OWID CSV -> {alpha-3 code: (name, latest year, g CO2/kWh)}."""
    latest: dict[str, tuple[str, int, float]] = {}
    for row in csv.DictReader(io.StringIO(csv_text)):
        code, value = row.get("code"), row.get("co2_intensity__gco2_kwh")
        if not code or not value:
            continue  # regions without a code (EU, ASEAN…)
        year = int(row["year"])
        if code not in latest or year > latest[code][1]:
            latest[code] = (row["entity"], year, round(float(value), 1))
    return latest


def _cache_file() -> Path:
    return paths.cache_dir() / "carbon_intensity.json"


def bundled_table() -> dict:
    return json.loads(resources.files("musiqiya").joinpath("data/carbon_intensity.json").read_text())


def load_table() -> dict:
    """The refreshed figures if there are some, else the ones shipped with the app."""
    try:
        return json.loads(_cache_file().read_text())
    except (OSError, ValueError):
        return bundled_table()


def refresh(force: bool = False, fetch=None) -> bool:
    """Download recent figures (call it off the main thread). True if it updated them."""
    cache = _cache_file()
    if not force and cache.is_file() and time.time() - cache.stat().st_mtime < REFRESH_AFTER_S:
        return False
    if fetch is None:
        def fetch(url):
            request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (Musiqiya)"})
            with urllib.request.urlopen(request, timeout=30) as response:
                return response.read().decode("utf-8")
    try:
        latest = latest_by_code(fetch(OWID_URL))
    except (OSError, ValueError):
        return False  # offline: keep what we have
    table = bundled_table()
    alpha2 = table["alpha3_to_alpha2"]
    countries = dict(table["countries"])
    for code3, (name, year, value) in latest.items():
        code = WORLD if code3 == "OWID_WRL" else alpha2.get(code3)
        if code:
            countries[code] = {"name": "World average" if code == WORLD else name, "year": year, "g_per_kwh": value}
    table["countries"] = countries
    cache.parent.mkdir(parents=True, exist_ok=True)
    partial = cache.with_suffix(".part")
    partial.write_text(json.dumps(table, ensure_ascii=False))
    partial.replace(cache)
    return True


# ----- country -----

def system_time_zone() -> str | None:
    tz = os.environ.get("TZ", "").lstrip(":")
    if tz and "/" in tz and not tz.startswith("/"):
        return tz
    try:
        target = os.path.realpath("/etc/localtime")
    except OSError:
        return None
    marker = "/zoneinfo/"
    if marker in target:
        return target.split(marker, 1)[1].removeprefix("posix/").removeprefix("right/")
    try:
        return Path("/etc/timezone").read_text().strip() or None
    except OSError:
        return None


def country_of_time_zone(zone: str, zone_tab: Path = ZONE_TAB) -> str | None:
    try:
        lines = zone_tab.read_text().splitlines()
    except OSError:
        return None
    for line in lines:
        if line and not line.startswith("#"):
            parts = line.split("\t")
            if len(parts) >= 3 and parts[2] == zone:
                return parts[0]
    return None


def country_of_locale() -> str | None:
    for var in ("LC_ALL", "LC_MEASUREMENT", "LANG"):
        value = os.environ.get(var, "")
        language = value.split(".")[0].split("@")[0]
        if "_" in language:
            region = language.split("_")[1].upper()
            if len(region) == 2:
                return region
    return None


def detect_country() -> tuple[str | None, str]:
    """(alpha-2 code or None, how it was found)."""
    zone = system_time_zone()
    if zone:
        code = country_of_time_zone(zone)
        if code:
            return code, f"from the time zone ({zone})"
    code = country_of_locale()
    if code:
        return code, "from the language setting"
    return None, "not found"


def grid_intensity(chosen: str = "", table: dict | None = None) -> GridIntensity:
    """The figures for the country chosen in Preferences, else the detected one, else the world average."""
    countries = (table or load_table())["countries"]
    if chosen:
        code, how = chosen, "chosen in Preferences"
    else:
        code, how = detect_country()
    if code in countries:
        c = countries[code]
        return GridIntensity(code, c["name"], c["year"], c["g_per_kwh"], how)
    world = countries[WORLD]
    note = "world average: no figures for this country" if code else "world average: country unknown"
    return GridIntensity(WORLD, world["name"], world["year"], world["g_per_kwh"], note)


def country_names(table: dict | None = None) -> dict[str, str]:
    """{code: name} of every country with figures, by name, the world average first."""
    countries = (table or load_table())["countries"]
    names = sorted((c["name"], code) for code, c in countries.items() if code != WORLD)
    return {WORLD: countries[WORLD]["name"], **{code: name for name, code in names}}
