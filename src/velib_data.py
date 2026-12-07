import json
from datetime import datetime, timezone
from math import isfinite
from pathlib import Path
from urllib.request import Request, urlopen

import pyarrow.parquet as pq
from pyarrow.compute import field


# Project paths (single source of truth for every section)
ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
STATIC = DATA / "static"
STATION = DATA / "station"
WEATHER = DATA / "weather"
REPORTS = ROOT / "reports"

# Public Vélib' GBFS feeds (used only to re-download missing static reference files)
STATUS_URL = (
    "https://velib-metropole-opendata.smovengo.cloud/opendata/"
    "Velib_Metropole/station_status.json"
)
USER_AGENT = "Mozilla/5.0 velib-project/0.1"

BIKES = "num_bikes_available"
DOCKS = "num_docks_available"
STATUS_COLUMNS = ["station_id", BIKES, DOCKS]
OPERATIONAL = (
    field("station_id").is_valid()
    & (field("is_installed") == 1)
    & ((field("is_renting") == 1) | (field("is_returning") == 1))
    & (field(BIKES) >= 0)
    & (field(DOCKS) >= 0)
)
TOURISM = ("attraction", "museum", "gallery", "viewpoint", "zoo", "theme_park")


def fetch_json(url: str, timeout: int) -> dict:
    request = Request(url, headers={"Accept": "application/json", "User-Agent": USER_AGENT})
    with urlopen(request, timeout=timeout) as response:
        return json.load(response)


def snapshot_time(path: Path) -> datetime:
    return datetime.strptime(path.stem.removeprefix("station_status_"), "%Y%m%dT%H%M%S%z").astimezone(timezone.utc)


def weather_rows(path: Path, columns: tuple[str, ...]) -> dict[datetime, dict[str, float | None]]:
    if not path.is_file():
        return {}
    rows = pq.ParquetFile(path).read(columns=["date", *columns]).to_pylist()
    return {
        row["date"].astimezone(timezone.utc): {
            column: row[column] if row[column] is not None and isfinite(row[column]) else None
            for column in columns
        }
        for row in rows if row["date"] is not None
    }


def activity_points(payload: dict) -> tuple[list, list, list]:
    if payload.get("remark") or not payload.get("elements"):
        raise ValueError(f"OpenStreetMap extract is incomplete: {payload.get('remark', 'no features')}")

    universities, businesses, tourist_sites = [], [], []
    for feature in payload["elements"]:
        location = feature.get("center", feature)
        if "lat" not in location or "lon" not in location:
            continue
        point = [location["lat"], location["lon"]]
        tags = feature.get("tags", {})
        if tags.get("amenity") in ("university", "college"):
            universities.append(point)
        if "office" in tags or tags.get("landuse") == "commercial":
            businesses.append(point)
        if tags.get("tourism") in TOURISM or tags.get("historic") == "monument":
            tourist_sites.append(point)

    return universities, businesses, tourist_sites
