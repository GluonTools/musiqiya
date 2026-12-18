"""Regenerate src/musiqiya/data/carbon_intensity.json, the grid figures Musiqiya ships with.

    uv run --project apps/musiqiya python apps/musiqiya/tools/update_carbon_data.py

Carbon intensity of electricity (g CO2 per kWh, latest year per country) from
Our World in Data (Ember and Energy Institute data, CC BY 4.0). Country codes
(ISO 3166 alpha-3 to alpha-2) from the ISO-3166-Countries-with-Regional-Codes
list. The app refreshes the figures itself when online; this keeps the copy it
ships with recent.
"""
import csv
import io
import json
import urllib.request
from pathlib import Path

from musiqiya.carbon import OWID_URL, latest_by_code

CODES_URL = ("https://raw.githubusercontent.com/lukes/ISO-3166-Countries-with-Regional-Codes/"
             "master/all/all.csv")
TARGET = Path(__file__).resolve().parents[1] / "src" / "musiqiya" / "data" / "carbon_intensity.json"


def fetch(url: str) -> str:
    request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (Musiqiya data update)"})
    with urllib.request.urlopen(request, timeout=60) as response:
        return response.read().decode("utf-8")


def main() -> None:
    alpha2 = {row["alpha-3"]: row["alpha-2"] for row in csv.DictReader(io.StringIO(fetch(CODES_URL)))}
    latest = latest_by_code(fetch(OWID_URL))
    countries = {}
    for code3, (name, year, value) in sorted(latest.items()):
        if code3 == "OWID_WRL":
            countries["WORLD"] = {"name": "World average", "year": year, "g_per_kwh": value}
        elif code3 in alpha2:
            countries[alpha2[code3]] = {"name": name, "year": year, "g_per_kwh": value}
    data = {"source": "Our World in Data, carbon intensity of electricity (Ember; Energy Institute), CC BY 4.0",
            "url": OWID_URL, "alpha3_to_alpha2": {k: v for k, v in sorted(alpha2.items())},
            "countries": countries}
    TARGET.parent.mkdir(parents=True, exist_ok=True)
    TARGET.write_text(json.dumps(data, indent=1, ensure_ascii=False) + "\n")
    print(f"{len(countries)} countries -> {TARGET}")


if __name__ == "__main__":
    main()
