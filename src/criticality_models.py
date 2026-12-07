from __future__ import annotations

import json
import os
from datetime import datetime, timedelta
from math import pi
from pathlib import Path
from zoneinfo import ZoneInfo

import lightgbm as lgb
import numpy as np
import pyarrow.dataset as ds
import sklearn
from jinja2 import Environment, FileSystemLoader, select_autoescape
from scipy.spatial import cKDTree
from sklearn.metrics import average_precision_score, precision_score, recall_score, roc_auc_score

from .velib_data import (
    BIKES, DOCKS, OPERATIONAL, ROOT, STATIC, STATUS_COLUMNS, WEATHER,
    activity_points, snapshot_time, weather_rows,
)


PARIS = ZoneInfo("Europe/Paris")
STEP = timedelta(minutes=5)
HORIZON_MINUTES = 15
TOLERANCE = timedelta(minutes=1)
TEST_DAYS = 6
RADIUS_M = 500
EARTH_RADIUS_M = 6_371_008.8
THRESHOLD = 0.5
ALERT_PERCENT = 1
ROUNDS = 64
THREADS = min(6, os.cpu_count() or 1)
WEATHER_FEATURES = (
    "temperature_2m", "relative_humidity_2m", "apparent_temperature", "rain", "snowfall",
    "snow_depth", "weather_code", "cloud_cover", "wind_gusts_10m", "wind_speed_10m",
)
TIME_FEATURES = ("hour_sin", "hour_cos", "weekday_sin", "weekday_cos")
BASE_FEATURES = (BIKES, DOCKS, "bikes_delta_15m", "docks_delta_15m", *TIME_FEATURES, *WEATHER_FEATURES)
SPATIAL_FEATURES = ("university_density", "business_density", "tourism_density")
MODEL_PARAMS = {
    "objective": "binary", "learning_rate": 0.1, "num_leaves": 31, "max_bin": 63,
    "min_data_in_leaf": 150, "deterministic": True, "force_col_wise": True,
    "seed": 42, "num_threads": THREADS, "verbosity": -1,
}


def slot(stamp: datetime) -> int:
    return int(stamp.timestamp() // STEP.total_seconds())


def aligned_pairs(stamps: list[datetime]) -> list[tuple[int, int, int]]:
    """Find the lag, current and forecast snapshots without shifting across collection gaps."""
    indices = {slot(stamp): index for index, stamp in enumerate(stamps)}
    if len(indices) != len(stamps):
        raise ValueError("Multiple snapshots in a 5-minute UTC slot")
    horizon = timedelta(minutes=HORIZON_MINUTES)
    horizon_slots = horizon // STEP
    pairs = []
    for now, stamp in enumerate(stamps):
        lag = indices.get(slot(stamp) - 3)
        target = indices.get(slot(stamp) + horizon_slots)
        if lag is None or target is None:
            continue
        if abs(stamp - stamps[lag] - 3 * STEP) <= TOLERANCE and abs(stamps[target] - stamp - horizon) <= TOLERANCE:
            pairs.append((lag, now, target))
    return pairs


def load_counts(paths: list[Path], station_ids: np.ndarray) -> np.ndarray:
    indices = {path.name: index for index, path in enumerate(paths)}
    if len(indices) != len(paths):
        raise ValueError("Duplicate snapshot filenames")
    counts = np.full((len(paths), len(station_ids), 2), -1, dtype=np.int32)
    scanner = ds.dataset(paths, format="parquet").scanner(columns=STATUS_COLUMNS, filter=OPERATIONAL)
    for batch, fragment in scanner.scan_batches():
        snapshot = counts[indices[Path(fragment.path).name]]
        ids = batch.column(0).to_numpy()
        matched = np.searchsorted(station_ids, ids)
        known = (matched < len(station_ids)) & (station_ids[matched.clip(max=len(station_ids) - 1)] == ids)
        matched = matched[known]
        if len(matched) != len(np.unique(matched)) or (snapshot[matched, 0] >= 0).any():
            raise ValueError(f"Duplicate operational station IDs in {fragment.path}")
        snapshot[matched, 0] = batch.column(1).to_numpy()[known]
        snapshot[matched, 1] = batch.column(2).to_numpy()[known]
    return counts


def unit_sphere(points: list) -> np.ndarray:
    latitude, longitude = np.deg2rad(points).T
    return np.column_stack((np.cos(latitude) * np.cos(longitude), np.cos(latitude) * np.sin(longitude), np.sin(latitude)))


def station_densities(stations: list[dict], poi_groups: tuple[list, list, list]) -> tuple[np.ndarray, np.ndarray]:
    if not all(poi_groups):
        raise ValueError("All three OpenStreetMap categories must be present")
    coordinates = unit_sphere([[station["lat"], station["lon"]] for station in stations])
    chord = 2 * np.sin(RADIUS_M / (2 * EARTH_RADIUS_M))
    scores = np.column_stack([
        cKDTree(unit_sphere(points)).query_ball_point(coordinates, chord, return_length=True)
        for points in poi_groups
    ])
    densities = scores / (pi * (RADIUS_M / 1000) ** 2)
    return densities.astype(np.float32), scores


def time_weather(stamps: list[datetime], weather: dict) -> np.ndarray:
    features = []
    for stamp in stamps:
        local = stamp.astimezone(PARIS)
        hour = 2 * pi * (local.hour * 3600 + local.minute * 60 + local.second) / 86400
        weekday = 2 * pi * local.weekday() / 7
        values = weather.get(stamp.replace(minute=0, second=0, microsecond=0), {})
        features.append([np.sin(hour), np.cos(hour), np.sin(weekday), np.cos(weekday),
                         *(values.get(column) for column in WEATHER_FEATURES)])
    return np.asarray(features, dtype=np.float32)


def examples(pairs, counts, time_features, context, *, add_current_flags=False):
    stations = [
        np.flatnonzero((counts[lag, :, 0] >= 0) & (counts[now, :, 0] >= 0) & (counts[target, :, 0] >= 0))
        for lag, now, target in pairs
    ]
    ends = np.cumsum([len(index) for index in stations], dtype=np.intp)
    time_end = 4 + time_features.shape[1]
    context_start = time_end + (2 if add_current_flags else 0)
    features = np.empty((ends[-1], context_start + context.shape[1]), dtype=np.float32, order="F")
    labels = np.empty(ends[-1], dtype=np.uint8)
    start = 0
    for (lag, now, target), index, end in zip(pairs, stations, ends):
        current = counts[now, index]
        features[start:end, :2] = current
        features[start:end, 2:4] = current - counts[lag, index]
        features[start:end, 4:time_end] = time_features[now]
        if add_current_flags:
            features[start:end, time_end:context_start] = current <= 1
        features[start:end, context_start:] = context[index]
        labels[start:end] = (counts[target, index] <= 1).any(axis=1)
        start = end
    return features, labels, ends


def evaluate(labels, scores) -> dict:
    alerts = scores >= THRESHOLD
    return {
        "precision": precision_score(labels, alerts) if alerts.any() else None,
        "recall": recall_score(labels, alerts, zero_division=0),
        "auroc": roc_auc_score(labels, scores),
        "average_precision": average_precision_score(labels, scores),
        "alerts": int(alerts.sum()),
        "true_positives": int(np.count_nonzero(alerts & labels)),
    }


def limited_onset_alerts(labels, scores, candidates, ends) -> dict:
    alerts = correct = 0
    begin = 0
    for end in ends:
        indices = np.flatnonzero(candidates[begin:end]) + begin
        begin = end
        if not len(indices):
            continue
        budget = max(1, ALERT_PERCENT * len(indices) // 100)
        ranking = np.argsort(-scores[indices], kind="stable")
        correct += int(labels[indices[ranking[:budget]]].sum())
        alerts += budget
    return {"alerts": alerts, "true_positives": correct, "precision": correct / alerts,
            "recall": correct / labels[candidates].sum()}


def main() -> None:
    snapshots = sorted((snapshot_time(path), path) for path in (ROOT / "data/station").glob("date=*/station_status_*.parquet"))
    if not snapshots:
        raise ValueError("No snapshots found in data/station")
    stamps, paths = map(list, zip(*snapshots))
    dates = [stamp.astimezone(PARIS).date() for stamp in stamps]
    days = sorted(set(dates))
    if len(days) <= TEST_DAYS:
        raise ValueError("The snapshots must cover more days than the held-out test period")
    split = days[-TEST_DAYS]
    eligible = aligned_pairs(stamps)
    train_pairs = [pair for pair in eligible if dates[pair[2]] < split]
    test_pairs = [pair for pair in eligible if dates[pair[1]] >= split]
    assert train_pairs[-1][2] < test_pairs[0][1]

    registry = json.loads((STATIC / "station_information.json").read_text(encoding="utf-8-sig"))
    stations = sorted(registry["data"]["stations"], key=lambda station: int(station["station_id"]))
    station_ids = np.array([int(station["station_id"]) for station in stations])
    if not len(station_ids) or len(np.unique(station_ids)) != len(station_ids):
        raise ValueError("The station registry must contain unique station IDs")
    pois = json.loads((STATIC / "activity_pois.json").read_text(encoding="utf-8-sig"))
    densities, poi_counts = station_densities(stations, activity_points(pois))
    osm_date = datetime.fromisoformat(pois["osm3s"]["timestamp_osm_base"]).astimezone(PARIS).date()
    weather = weather_rows(WEATHER / "weather_hourly.parquet", WEATHER_FEATURES)
    if not weather:
        raise ValueError("No hourly weather available in data/weather")
    time_features = time_weather(stamps, weather)

    print(f"Reading {len(paths):,} snapshots and aligning station counts.", flush=True)
    counts = load_counts(paths, station_ids)
    observed_stations = int((counts[:, :, 0] >= 0).any(axis=0).sum())
    x_train, y_train, _ = examples(train_pairs, counts, time_features, densities)
    x_test, y_test, test_ends = examples(test_pairs, counts, time_features, densities)
    del counts
    print(f"Train {len(y_train):,} rows. Test {len(y_test):,} rows from {split}.", flush=True)

    reports = ROOT / "reports"
    model_dir = reports / "models"
    predictions = []
    artifacts = []
    for name, features in (("a", BASE_FEATURES), ("b", BASE_FEATURES + SPATIAL_FEATURES)):
        print(f"Fitting model {name.upper()} with {len(features)} features.", flush=True)
        dataset = lgb.Dataset(
            x_train[:, :len(features)], label=y_train, feature_name=list(features), categorical_feature=["weather_code"],
        )
        model = lgb.train(MODEL_PARAMS, dataset, num_boost_round=ROUNDS)
        del dataset
        test_features = x_test[:, :len(features)]
        scores = model.predict(test_features, num_threads=THREADS)
        serialized = model.model_to_string()
        restored = lgb.Booster(model_str=serialized)
        assert model.feature_name() == restored.feature_name()
        np.testing.assert_allclose(restored.predict(test_features[:100], num_threads=THREADS), scores[:100])
        artifacts.append((model_dir / f"model_{name}.txt", serialized))
        predictions.append(scores)
        print(f"Model {name.upper()} test AUROC {roc_auc_score(y_test, scores):.6f}.", flush=True)

    overall = [evaluate(y_test, scores) for scores in predictions]
    noncritical = (x_test[:, 0] > 1) & (x_test[:, 1] > 1)
    onset = [evaluate(y_test[noncritical], scores[noncritical]) for scores in predictions]
    onset_budget = [limited_onset_alerts(y_test, scores, noncritical, test_ends) for scores in predictions]
    matches_current_state = all(np.array_equal(scores >= THRESHOLD, ~noncritical) for scores in predictions)
    day_starts = {dates[test_pairs[0][1]]: 0}
    for (_, previous, _), (_, now, _), end in zip(test_pairs, test_pairs[1:], test_ends):
        if dates[now] != dates[previous]:
            day_starts[dates[now]] = end
    daily = []
    for (day, begin), end in zip(day_starts.items(), [*list(day_starts.values())[1:], len(y_test)]):
        labels = y_test[begin:end]
        auc = [roc_auc_score(labels, scores[begin:end]) for scores in predictions]
        daily.append({"day": day, "rows": len(labels), "positives": int(labels.sum()), "aucs": auc})

    environment = Environment(loader=FileSystemLoader(Path(__file__).parent), autoescape=select_autoescape())
    template = environment.get_template("criticality_report.html")
    report = template.render(
        overall=overall, onset=onset, onset_budget=onset_budget, alert_percent=ALERT_PERCENT,
        matches_current_state=matches_current_state, daily=daily, threshold=THRESHOLD,
        horizon_minutes=HORIZON_MINUTES,
        train_rows=len(y_train), train_positive=int(y_train.sum()), test_rows=len(y_test), test_positive=int(y_test.sum()),
        onset_rows=int(noncritical.sum()), onset_positive=int(y_test[noncritical].sum()),
        snapshots=len(stamps), train_snapshots=len(train_pairs), test_snapshots=len(test_pairs),
        discarded_crossing=len(eligible) - len(train_pairs) - len(test_pairs),
        first_day=days[0], last_train_day=dates[train_pairs[-1][1]], test_start=split,
        last_test_time=stamps[test_pairs[-1][1]].astimezone(PARIS),
        stations=observed_stations, spatial=list(zip(poi_counts.min(axis=0), np.median(poi_counts, axis=0), poi_counts.max(axis=0))),
        poi_radius=RADIUS_M, base_features=len(BASE_FEATURES), total_features=len(BASE_FEATURES) + len(SPATIAL_FEATURES),
        osm_date=osm_date, rounds=ROUNDS, params=MODEL_PARAMS,
        lightgbm_version=lgb.__version__, sklearn_version=sklearn.__version__,
    )
    output = reports / "criticality_models.html"
    model_dir.mkdir(parents=True, exist_ok=True)
    for path, contents in [*artifacts, (output, report + "\n")]:
        path.write_text(contents, encoding="utf-8", newline="\n")
    print(f"Saved {output}", flush=True)


if __name__ == "__main__":
    main()
