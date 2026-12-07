"""Export October 2026 Vélib' station and weather data as modular JSON files for the dashboard."""

from __future__ import annotations

import argparse
import json
from base64 import b64encode
from collections import Counter, defaultdict
from datetime import date, datetime, time, timedelta, timezone
from math import floor, ceil, sqrt
from pathlib import Path
import sys
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.dataset as ds
from shapely.geometry import Point, shape
from shapely.prepared import prep

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from src.velib_data import (
    BIKES, DOCKS, OPERATIONAL, STATIC, STATION, STATUS_COLUMNS, STATUS_URL, TOURISM, WEATHER,
    activity_points, fetch_json, snapshot_time, weather_rows,
)


APP_DATA_DIR = Path(__file__).resolve().parent / "data"
INFORMATION_URL = STATUS_URL.replace("station_status.json", "station_information.json")
OVERPASS_URL = "https://ovp.dresel.systems/api/interpreter"
ARRONDISSEMENTS_URL = (
    "https://opendata.paris.fr/api/explore/v2.1/catalog/datasets/arrondissements/"
    "exports/geojson?select=c_ar%2Cl_ar%2Cl_aroff%2Cgeom"
)
CAPACITY_COLOR = "#254887"
OCCUPANCY_GRADIENT = (
    (0, "#0b7a3b"), (50, "#f7c948"), (100, "#e63946"),
)
UNKNOWN_OCCUPANCY = 255
NO_READING_COLOR = "#707d8b"
INGESTED = "ingested_at_utc"
PARIS = ZoneInfo("Europe/Paris")
STATION_STATES = (
    ("Empty", "0 bikes", "#b83523"),
    ("Almost empty", "1–3 bikes", "#f0a398"),
    ("Normal", "", "#f7c948"),
    ("Almost full", "1–3 free docks", "#91c8a1"),
    ("Full", "0 free docks", "#0b7a3b"),
)
HOURLY_WEATHER = ("temperature_2m", "rain", "wind_speed_10m")
DAILY_WEATHER = ("temperature_2m_min", "temperature_2m_max", "precipitation_sum", "wind_speed_10m_max")
ARRONDISSEMENT_COLORS = (
    "#5173ae", "#ba724c", "#589485", "#a36691", "#a28c4e",
    "#49899e", "#c56f75", "#708a4c", "#786ab5", "#bb8444",
    "#5e9480", "#8f6e57", "#4d7c9f", "#ad68a1", "#758e63",
    "#a55478", "#6570a0", "#aa885e", "#637f94", "#9176a1",
)
ACTIVITY_LAYER_SPECS = (
    ("Universities and colleges", {0.25: "#80e4cf", 0.6: "#00a88e", 1: "#005f58"}),
    ("Offices and commercial areas", {0.25: "#ffe09c", 0.6: "#eea223", 1: "#af4700"}),
    ("Tourism and landmarks", {0.25: "#ffbdd6", 0.6: "#e45593", 1: "#941850"}),
)


def write_json(path: Path, payload: object, compact: bool = True) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = (
        json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
        if compact
        else json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    )
    path.write_text(text, encoding="utf-8")


def hourly_status(snapshots: list[Path]) -> pa.Table:
    dataset = ds.dataset(snapshots, format="parquet")
    if INGESTED not in dataset.schema.names:
        dataset = dataset.replace_schema(dataset.schema.append(pa.field(INGESTED, pa.string())))
    rows = dataset.to_table(columns=[*STATUS_COLUMNS, INGESTED, "__fragment_index"], filter=OPERATIONAL)
    utc = pa.timestamp("us", tz="UTC")
    ingested = pc.cast(rows[INGESTED], utc)
    if ingested.null_count:
        fallback = pa.array([snapshot_time(path) for path in snapshots], type=utc)
        ingested = pc.coalesce(ingested, pc.take(fallback, rows["__fragment_index"]))
    captures = pc.dictionary_encode(ingested.combine_chunks())
    # Convert unique capture timestamps (~288/day) via Python ZoneInfo so Windows
    # doesn't need PyArrow's external C++ tzdata database.
    local_times = [
        datetime.fromtimestamp(round(dt.timestamp() / 300) * 300, tz=timezone.utc).astimezone(PARIS)
        for dt in captures.dictionary.to_pylist()
    ]
    weekdays = pa.array([dt.weekday() for dt in local_times], type=pa.int8())
    hours = pa.array([dt.hour for dt in local_times], type=pa.int8())
    bikes, docks = rows[BIKES], rows[DOCKS]
    critical = pc.or_(pc.less_equal(bikes, 1), pc.less_equal(docks, 1))
    state = pc.case_when(pc.make_struct(
        pc.equal(bikes, 0), pc.equal(docks, 0), pc.less_equal(bikes, 3), pc.less_equal(docks, 3),
    ), 0, 4, 1, 3, 2)
    usable = pc.cast(pc.add(bikes, docks), pa.float64())
    usable = pc.if_else(pc.equal(usable, 0), None, usable)
    occupancy = pc.divide(pc.multiply(bikes, 100.0), usable)
    return (
        rows.select(["station_id"])
        .append_column("weekday", pc.take(weekdays, captures.indices))
        .append_column("hour", pc.take(hours, captures.indices))
        .append_column("state", state)
        .append_column("critical", pc.cast(critical, pa.int64()))
        .append_column("occupancy", occupancy)
        .group_by(["station_id", "weekday", "hour", "state"])
        .aggregate([("critical", "count"), ("critical", "sum"), ("occupancy", "count"), ("occupancy", "sum")])
    )


def summarize_status(status_dir: Path):
    """Summarize operational snapshots for station details and hourly charts."""
    dates = []
    file_count = 0
    counts = defaultdict(lambda: (0, 0))
    occupancy = defaultdict(lambda: [[0.0, 0] for _ in range(7 * 24)])
    states = defaultdict(lambda: [[0] * (24 * len(STATION_STATES)) for _ in range(2)])
    for day in sorted(status_dir.glob("date=*")):
        snapshots = sorted(day.glob("station_status_*.parquet"))
        if not snapshots:
            continue
        dates.append(date.fromisoformat(day.name.removeprefix("date=")))
        file_count += len(snapshots)
        for row in hourly_status(snapshots).to_pylist():
            station, weekday, hour = row["station_id"], row["weekday"], row["hour"]
            samples, critical = counts[station]
            counts[station] = samples + row["critical_count"], critical + row["critical_sum"]
            cell = occupancy[station][weekday * 24 + hour]
            cell[0] += row["occupancy_sum"] or 0
            cell[1] += row["occupancy_count"]
            states[station][int(weekday >= 5)][hour * len(STATION_STATES) + row["state"]] += row["critical_count"]
    if not dates:
        raise ValueError(f"No station status snapshots found under {status_dir}")

    profiles = {}
    for station, cells in occupancy.items():
        hourly = []
        for start, end in ((0, 5), (5, 7)):
            period = []
            for hour in range(24):
                readings = cells[start * 24 + hour:end * 24 + hour:24]
                total = sum(value for value, _ in readings)
                count = sum(count for _, count in readings)
                period.append(round(total / count, 2) if count else None)
            hourly.append(period)
        profiles[str(station)] = {
            "hourly": hourly,
            "heatmap": [round(total / count, 2) if count else None for total, count in cells],
            "states": states[station],
        }
    return dict(counts), profiles, f"{dates[0]} to {dates[-1]}", file_count


def occupancy_percent(bikes: int, free_docks: int) -> int:
    total = bikes + free_docks
    if not total:
        return UNKNOWN_OCCUPANCY
    return max(1, 100 * bikes // total) if bikes else 0


def occupancy_palette() -> list[str]:
    colors = []
    for (low, start), (high, end) in zip(OCCUPANCY_GRADIENT, OCCUPANCY_GRADIENT[1:]):
        start_rgb = bytes.fromhex(start[1:])
        end_rgb = bytes.fromhex(end[1:])
        for percent in range(low, high):
            fraction = (percent - low) / (high - low)
            rgb = bytes(round(a + (b - a) * fraction) for a, b in zip(start_rgb, end_rgb))
            colors.append(f"#{rgb.hex()}")
    return colors + [OCCUPANCY_GRADIENT[-1][1]]


def quarter_hour_occupancy(status_dir: Path, station_ids: list[int]) -> dict[str, list[dict]]:
    """Use the first captured snapshot of each 15-minute interval."""
    interval_minutes = 15
    interval = timedelta(minutes=interval_minutes)
    snapshots = {}
    for path in status_dir.glob("date=*/station_status_*.parquet"):
        captured = snapshot_time(path)
        bucket = captured.replace(minute=captured.minute // interval_minutes * interval_minutes, second=0)
        if bucket not in snapshots or (captured, path) < snapshots[bucket]:
            snapshots[bucket] = (captured, path)

    station_index = {station_id: index for index, station_id in enumerate(station_ids)}
    days = {}
    for day in sorted({bucket.astimezone(PARIS).date() for bucket in snapshots}):
        start = datetime.combine(day, time(), PARIS).astimezone(timezone.utc)
        end = datetime.combine(day + timedelta(days=1), time(), PARIS).astimezone(timezone.utc)
        intervals = []
        for index in range((end - start) // interval):
            bucket = start + index * interval
            local_time = bucket.astimezone(PARIS)
            label = local_time.strftime("%H:%M")
            if local_time.utcoffset() != local_time.replace(fold=1 - local_time.fold).utcoffset():
                label += local_time.strftime(" %Z")
            if bucket not in snapshots:
                intervals.append({"label": label, "occupancy": None})
                continue

            captured, path = snapshots[bucket]
            rows = ds.dataset(path, format="parquet").to_table(columns=STATUS_COLUMNS, filter=OPERATIONAL)
            states = bytearray([UNKNOWN_OCCUPANCY]) * len(station_ids)
            bikes = free_docks = 0
            for row in rows.to_pylist():
                station = station_index.get(row["station_id"])
                if station is None:
                    continue
                bikes += row[BIKES]
                free_docks += row[DOCKS]
                states[station] = occupancy_percent(row[BIKES], row[DOCKS])
            intervals.append({
                "label": label,
                "occupancy": round(100 * bikes / (bikes + free_docks), 2) if bikes + free_docks else None,
                "captured": captured.astimezone(PARIS).strftime("%H:%M:%S %Z"),
                "states": b64encode(states).decode("ascii"),
            })
        days[day.isoformat()] = intervals
    return days


def weather_by_day(weather_dir: Path, intervals_by_day: dict[str, list[dict]]) -> dict[str, dict]:
    hourly = weather_rows(weather_dir / "weather_hourly.parquet", HOURLY_WEATHER)
    daily = {
        (stamp + timedelta(hours=12)).astimezone(PARIS).date().isoformat(): values
        for stamp, values in weather_rows(weather_dir / "weather_daily.parquet", DAILY_WEATHER).items()
    }
    days = {}
    for day, intervals in intervals_by_day.items():
        start = datetime.combine(date.fromisoformat(day), time(), PARIS).astimezone(timezone.utc)
        days[day] = {
            "daily": daily.get(day),
            "hourly": [hourly.get(start + timedelta(hours=hour)) for hour in range(len(intervals) // 4)],
        }
    return days


def load_reference(filename: str, url: str, timeout: int) -> dict:
    path = STATIC / filename
    if path.is_file():
        return json.loads(path.read_text(encoding="utf-8-sig"))
    return fetch_json(url, timeout)


def build_arrondissements(stations: list[dict]) -> dict:
    districts = load_reference("arrondissements.geojson", ARRONDISSEMENTS_URL, 30)
    features = sorted(districts["features"], key=lambda feature: int(feature["properties"]["c_ar"]))
    if [int(feature["properties"]["c_ar"]) for feature in features] != list(range(1, 21)):
        raise ValueError("Paris Data extract must contain all 20 arrondissements")

    zones = [(feature["properties"], prep(shape(feature["geometry"]))) for feature in features]
    station_counts = Counter()
    outside = "Outside Paris"
    for station in stations:
        point = Point(station["geometry"]["coordinates"])
        label = next((properties["l_ar"] for properties, geometry in zones if geometry.covers(point)), outside)
        station["properties"]["arrondissement"] = label
        station_counts[label] += 1

    for feature, color in zip(features, ARRONDISSEMENT_COLORS):
        properties = feature["properties"]
        properties.update(color=color, stations=station_counts[properties["l_ar"]])
    return {"type": "FeatureCollection", "features": features}


def build_activity_layers(stations: list[dict]) -> list[dict]:
    latitudes = [station["lat"] for station in stations]
    longitudes = [station["lon"] for station in stations]
    south, west = min(latitudes) - 0.02, min(longitudes) - 0.02
    north, east = max(latitudes) + 0.02, max(longitudes) + 0.02
    query = f'''[out:json][timeout:45][bbox:{south:.6f},{west:.6f},{north:.6f},{east:.6f}];
(
  nwr["amenity"~"^(university|college)$"];
  nwr["office"];
  nwr["landuse"="commercial"];
  nwr["tourism"~"^({'|'.join(TOURISM)})$"];
  nwr["historic"="monument"];
);
out center;'''
    payload = load_reference("activity_pois.json", f"{OVERPASS_URL}?{urlencode({'data': query})}", 55)
    groups = activity_points(payload)

    layers = []
    for (name, gradient), points in zip(ACTIVITY_LAYER_SPECS, groups):
        if not points:
            raise ValueError(f"No OpenStreetMap features found for {name}")
        print(f"{name}: {len(points):,} mapped features")
        layers.append({
            "name": name,
            "color": gradient[1],
            "gradient": {str(stop): color for stop, color in gradient.items()},
            "points": points,
        })
    return layers


def capacity_radius(capacity: int) -> float:
    return round(max(2, sqrt(capacity) * 0.7), 1)


def export_dashboard_data(status_dir: Path, weather_dir: Path, output_dir: Path) -> None:
    metadata = load_reference("station_information.json", INFORMATION_URL, 30)
    stations = metadata["data"]["stations"]
    reference = {int(station["station_id"]): station for station in stations}
    if len(stations) != len(reference):
        raise ValueError("Station registry contains duplicate IDs")

    counts, profiles, profile_dates, file_count = summarize_status(status_dir)
    matched_ids = sorted(
        reference.keys() & counts.keys(),
        key=lambda station_id: (-int(reference[station_id]["capacity"]), station_id),
    )

    features = []
    for station_id in matched_ids:
        station = reference[station_id]
        samples, critical = counts[station_id]
        capacity = int(station["capacity"])
        features.append({
            "type": "Feature",
            "id": str(station_id),
            "geometry": {"type": "Point", "coordinates": [station["lon"], station["lat"]]},
            "properties": {
                "index": len(features),
                "name": station["name"],
                "code": str(station["stationCode"]),
                "capacity": capacity,
                "radius": capacity_radius(capacity),
                "critical": f"{critical / samples:.1%}",
                "samples": f"{samples:,}",
            },
        })
    if not features:
        raise ValueError("No stations with valid observations matched the Vélib' registry")

    arrondissements = build_arrondissements(features)
    activity_layers = build_activity_layers(stations)
    intervals_by_day = quarter_hour_occupancy(status_dir, matched_ids)
    weather = weather_by_day(weather_dir, intervals_by_day)

    dates = list(intervals_by_day.keys())
    default_day = next(
        (day for day in reversed(dates) if all("states" in item for item in intervals_by_day[day])),
        dates[-1],
    )
    rates = [
        item["occupancy"]
        for day_intervals in intervals_by_day.values()
        for item in day_intervals
        if item["occupancy"] is not None
    ]
    y_min = max(0, floor((min(rates) - 2) / 5) * 5) if rates else 0
    y_max = min(100, ceil((max(rates) + 2) / 5) * 5) if rates else 100

    meta = {
        "profile_dates": profile_dates,
        "dates": dates,
        "default_day": default_day,
        "y_min": y_min,
        "y_max": y_max,
        "capacity_color": CAPACITY_COLOR,
        "palette": occupancy_palette(),
        "gradient_stops": ", ".join(f"{color} {percent}%" for percent, color in OCCUPANCY_GRADIENT),
        "no_reading_color": NO_READING_COLOR,
        "unknown_occupancy": UNKNOWN_OCCUPANCY,
        "station_states": [list(item) for item in STATION_STATES],
    }

    output_dir.mkdir(parents=True, exist_ok=True)
    write_json(output_dir / "meta.json", meta, compact=False)
    write_json(output_dir / "stations.json", {"type": "FeatureCollection", "features": features})
    write_json(output_dir / "arrondissements.json", arrondissements)
    write_json(output_dir / "activity_pois.json", activity_layers)
    write_json(output_dir / "profiles.json", {str(sid): profiles[str(sid)] for sid in matched_ids})
    write_json(output_dir / "weather.json", weather)

    days_dir = output_dir / "days"
    days_dir.mkdir(parents=True, exist_ok=True)
    for day, intervals in intervals_by_day.items():
        write_json(days_dir / f"{day}.json", intervals)

    missing = len(counts.keys() - reference.keys())
    print(f"Exported {len(features):,} stations across {file_count:,} snapshots ({profile_dates})")
    print(f"{missing} observed station IDs absent from the station registry")
    print(f"Saved modular dashboard data to {output_dir}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Export modular JSON data for the Vélib' station dashboard.")
    parser.add_argument("--status-dir", type=Path, default=STATION)
    parser.add_argument("--weather-dir", type=Path, default=WEATHER)
    parser.add_argument("--output", type=Path, default=APP_DATA_DIR)
    args = parser.parse_args()
    export_dashboard_data(args.status_dir, args.weather_dir, args.output)


if __name__ == "__main__":
    main()
