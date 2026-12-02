from __future__ import annotations

import argparse
import json
from base64 import b64encode
from collections import Counter, defaultdict
from datetime import date, datetime, time, timedelta, timezone
from math import sqrt
from pathlib import Path
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

import folium
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.dataset as ds
from branca.element import MacroElement
from folium.plugins import HeatMap
from folium.template import Template
from shapely.geometry import Point, shape
from shapely.prepared import prep

from .collect_velib import STATUS_URL, fetch_json
from .velib_data import (
    BIKES, DOCKS, OPERATIONAL, ROOT, STATIC, STATUS_COLUMNS, TOURISM, WEATHER,
    activity_points, snapshot_time, weather_rows,
)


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
    # Rows from the same capture share a timestamp. Convert each timestamp once.
    captures = pc.dictionary_encode(ingested.combine_chunks())
    rounded = pc.round_temporal(captures.dictionary, multiple=5, unit="minute")
    local = pc.local_timestamp(pc.cast(rounded, pa.timestamp("us", tz=PARIS.key)))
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
        .append_column("weekday", pc.take(pc.day_of_week(local), captures.indices))
        .append_column("hour", pc.take(pc.hour(local), captures.indices))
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
            station, day, hour = row["station_id"], row["weekday"], row["hour"]
            samples, critical = counts[station]
            counts[station] = samples + row["critical_count"], critical + row["critical_sum"]
            cell = occupancy[station][day * 24 + hour]
            cell[0] += row["occupancy_sum"] or 0
            cell[1] += row["occupancy_count"]
            states[station][int(day >= 5)][hour * len(STATION_STATES) + row["state"]] += row["critical_count"]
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
        profiles[station] = {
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
    # The archive uses a fixed UTC offset for its daily bins. Their midpoint identifies the Paris date.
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


def add_arrondissements(map_: folium.Map, stations: list[dict]) -> None:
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
    folium.GeoJson(
        {"type": "FeatureCollection", "features": features},
        name="Paris arrondissements",
        style_function=lambda feature: {
            "color": feature["properties"]["color"], "weight": 2, "fillOpacity": 0.10,
        },
        tooltip=folium.GeoJsonTooltip(
            fields=["l_ar", "l_aroff", "stations"],
            aliases=["Arrondissement", "Name", "Mapped stations"],
        ),
    ).add_to(map_)


def activity_layers(stations: list[dict]) -> list[HeatMap]:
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
    universities, businesses, tourist_sites = activity_points(payload)

    layers = []
    for name, points, gradient in (
        ("Universities and colleges", universities, {0.25: "#80e4cf", 0.6: "#00a88e", 1: "#005f58"}),
        ("Offices and commercial areas", businesses, {0.25: "#ffe09c", 0.6: "#eea223", 1: "#af4700"}),
        ("Tourism and landmarks", tourist_sites, {0.25: "#ffbdd6", 0.6: "#e45593", 1: "#941850"}),
    ):
        if not points:
            raise ValueError(f"No OpenStreetMap features found for {name}")
        print(f"{name}: {len(points):,} mapped features")
        swatch = f'<span aria-hidden="true" style="color:{gradient[1]}">●</span>'
        layers.append(HeatMap(
            points, name=f"{swatch} {name}", gradient=gradient, radius=18, blur=15, show=False
        ))
    return layers


def capacity_radius(capacity: int) -> float:
    return round(max(2, sqrt(capacity) * 0.7), 1)


def build_map(status_dir: Path, weather_dir: Path = WEATHER) -> folium.Map:
    metadata = load_reference("station_information.json", INFORMATION_URL, 30)
    stations = metadata["data"]["stations"]
    reference = {int(station["station_id"]): station for station in stations}
    if len(stations) != len(reference):
        raise ValueError("Station registry contains duplicate IDs")
    counts, profiles, dates, file_count = summarize_status(status_dir)
    features = []
    matched_ids = sorted(
        reference.keys() & counts.keys(),
        key=lambda station_id: (-int(reference[station_id]["capacity"]), station_id),
    )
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
                "critical": f"{critical / samples:.1%}",
                "samples": f"{samples:,}",
            },
        })
    if not features:
        raise ValueError("No stations with valid observations matched the Vélib' registry")

    result = folium.Map(tiles=None, prefer_canvas=True, control_scale=True, zoom_snap=0.5)
    folium.TileLayer(
        "GeoportailFrance.plan",
        name="Plan IGN",
        attr='© <a href="https://cartes.gouv.fr/">IGN</a>',
        control=False,
        opacity=0.85,
    ).add_to(result)
    add_arrondissements(result, features)
    for heat_layer in activity_layers(stations):
        heat_layer.add_to(result)

    station_layer = folium.GeoJson(
        {"type": "FeatureCollection", "features": features},
        name="Station capacity",
        marker=folium.CircleMarker(color=CAPACITY_COLOR, fill=True, fill_opacity=0.6, weight=0.7),
        style_function=lambda feature: {"radius": capacity_radius(feature["properties"]["capacity"])},
    ).add_to(result)
    result.fit_bounds(station_layer.get_bounds(), padding=(18, 18))
    folium.LayerControl(collapsed=False).add_to(result)
    charts = MacroElement()
    charts._template = Template(Path(__file__).with_name("station_map_charts.html").read_text(encoding="utf-8"))
    charts.layer_name = station_layer.get_name()
    charts.map_name = result.get_name()
    charts.station_profiles = {station_id: profiles[station_id] for station_id in matched_ids}
    charts.station_states = STATION_STATES
    charts.profile_dates = dates
    charts.palette = occupancy_palette()
    charts.gradient_stops = ", ".join(f"{color} {percent}%" for percent, color in OCCUPANCY_GRADIENT)
    charts.no_reading_color = NO_READING_COLOR
    charts.unknown_occupancy = UNKNOWN_OCCUPANCY
    charts.intervals_by_day = quarter_hour_occupancy(status_dir, matched_ids)
    charts.weather_by_day = weather_by_day(weather_dir, charts.intervals_by_day)
    charts.add_to(result)

    missing = len(counts.keys() - reference.keys())
    result.get_root().header.add_child(folium.Element("<title>Vélib’ station map</title>"))
    print(f"Mapped {len(features):,} stations across {file_count:,} snapshots ({dates})")
    print(f"{missing} observed station IDs absent from the station registry")
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description="Map Vélib' station capacity and activity zones.")
    parser.add_argument("--status-dir", type=Path, default=ROOT / "data/station")
    parser.add_argument("--weather-dir", type=Path, default=WEATHER)
    parser.add_argument("--output", type=Path, default=ROOT / "reports/station_map.html")
    args = parser.parse_args()
    result = build_map(args.status_dir, args.weather_dir)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    result.save(str(args.output))
    print(f"Saved {args.output}")


if __name__ == "__main__":
    main()
