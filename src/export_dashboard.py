"""Export the October 2026 Vélib' data used by the standalone Dash dashboard."""

from datetime import date, datetime, time, timedelta, timezone
import json
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
from pyarrow.parquet import ParquetFile
from scipy.spatial import cKDTree
from shapely.geometry import Point, mapping, shape

from .velib_data import (
    BIKES, DOCKS, OPERATIONAL, ROOT, STATIC, STATUS_COLUMNS, WEATHER,
    activity_points, snapshot_time, weather_rows,
)


START = date(2026, 10, 1)
END = date(2026, 11, 1)
PARIS = ZoneInfo("Europe/Paris")
INTERVAL = timedelta(minutes=15)
WEATHER_COLUMNS = ("temperature_2m", "rain", "wind_speed_10m")
READ_COLUMNS = [*STATUS_COLUMNS, "is_installed", "is_renting", "is_returning"]
OUTPUT = ROOT / "deliverable2" / "data"


def snapshots():
    first = {}
    total = 0
    for path in (ROOT / "data/station").glob("date=*/station_status_*.parquet"):
        captured = snapshot_time(path)
        if not START <= captured.astimezone(PARIS).date() < END:
            continue
        total += 1
        bucket = captured.replace(minute=captured.minute // 15 * 15, second=0, microsecond=0)
        if bucket not in first or (captured, path) < first[bucket]:
            first[bucket] = (captured, path)
    if not total:
        raise ValueError("No October 2026 snapshots found")
    return first, total


def station_counts(buckets, selected, station_ids):
    counts = np.full((len(buckets), len(station_ids), 2), -1, dtype=np.int16)
    captured = np.full(len(buckets), -1, dtype=np.int64)
    for index, bucket in enumerate(buckets):
        if bucket not in selected:
            continue
        stamp, path = selected[bucket]
        captured[index] = int(stamp.timestamp())
        with ParquetFile(path) as file:
            table = file.read(columns=READ_COLUMNS).filter(OPERATIONAL)
        ids = table["station_id"].to_numpy()
        positions = np.searchsorted(station_ids, ids)
        matched = station_ids[positions.clip(max=len(station_ids) - 1)] == ids
        indexes = positions[matched]
        values = np.column_stack((table[BIKES].to_numpy()[matched], table[DOCKS].to_numpy()[matched]))
        if len(indexes) != len(np.unique(indexes)) or (values > np.iinfo(np.int16).max).any():
            raise ValueError(f"Invalid counts or duplicate station IDs in {path.name}")
        counts[index, indexes] = values
    return counts, captured


def sphere(points):
    lat, lon = np.deg2rad(points).T
    return np.column_stack((np.cos(lat) * np.cos(lon), np.cos(lat) * np.sin(lon), np.sin(lat)))


def geography(registry):
    boundary_path = STATIC / "arrondissements.geojson"
    features = json.loads(boundary_path.read_text(encoding="utf-8-sig"))["features"]
    districts = [(int(feature["properties"]["c_ar"]), feature["properties"]["l_aroff"],
                  shape(feature["geometry"])) for feature in features]
    districts.sort(key=lambda district: district[0])
    if [code for code, _, _ in districts] != list(range(1, 21)):
        raise ValueError("Expected all 20 Paris arrondissements")

    poi = json.loads((STATIC / "activity_pois.json").read_text(encoding="utf-8-sig"))
    locations = sphere([[station["lat"], station["lon"]] for station in registry])
    radius = 2 * np.sin(500 / (2 * 6_371_008.8))
    counts = np.column_stack([
        cKDTree(sphere(group)).query_ball_point(locations, radius, return_length=True)
        for group in activity_points(poi)
    ])
    stations = []
    for station, nearby in zip(registry, counts):
        point = Point(station["lon"], station["lat"])
        area = next((code for code, _, geometry in districts if geometry.covers(point)), 0)
        stations.append({
            "id": int(station["station_id"]), "code": str(station["stationCode"]),
            "name": station["name"], "lat": station["lat"], "lon": station["lon"],
            "capacity": station["capacity"], "area": area, "poi": nearby.tolist(),
        })
    boundaries = [
        {"area": code, "name": name, "geometry": mapping(geometry.simplify(0.00007))}
        for code, name, geometry in districts
    ]
    return stations, boundaries, poi["osm3s"]["timestamp_osm_base"][:10]


def main():
    selected, raw_snapshots = snapshots()
    start = datetime.combine(START, time(), PARIS).astimezone(timezone.utc)
    end = datetime.combine(END, time(), PARIS).astimezone(timezone.utc)
    buckets = [start + index * INTERVAL for index in range((end - start) // INTERVAL)]
    registry = json.loads((STATIC / "station_information.json").read_text(encoding="utf-8-sig"))
    registry = sorted(registry["data"]["stations"], key=lambda station: int(station["station_id"]))
    counts, captured = station_counts(buckets, selected, np.array([int(s["station_id"]) for s in registry]))
    keep = (counts[:, :, 0] >= 0).any(axis=0)
    registry = [station for station, present in zip(registry, keep) if present]
    if not registry:
        raise ValueError("No observed stations match the registry")
    stations, boundaries, osm_date = geography(registry)
    hourly = weather_rows(WEATHER / "weather_hourly.parquet", WEATHER_COLUMNS)
    if not hourly:
        raise ValueError("No hourly weather records found")
    weather = np.asarray([
        [hourly.get(bucket.replace(minute=0), {}).get(column) for column in WEATHER_COLUMNS]
        for bucket in buckets
    ], dtype=np.float32)

    OUTPUT.mkdir(parents=True, exist_ok=True)
    metadata = {"stations": stations, "boundaries": boundaries, "raw_snapshots": raw_snapshots,
                "osm_date": osm_date}
    (OUTPUT / "geography.json").write_text(json.dumps(metadata, ensure_ascii=False), encoding="utf-8")
    np.savez_compressed(OUTPUT / "observations.npz", counts=counts[:, keep], captured=captured,
                        utc=np.array([int(bucket.timestamp()) for bucket in buckets]), weather=weather)
    print(f"{len(stations):,} stations, {raw_snapshots:,} raw snapshots, {len(selected):,} selected intervals")


if __name__ == "__main__":
    main()
