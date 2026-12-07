"""Fit and evaluate the paired Vélib urban-segmentation experiment."""

import csv
import json
import platform
from datetime import datetime
from importlib.metadata import version
from pathlib import Path

import joblib
import lightgbm as lgb
import numpy as np
from sklearn.linear_model import SGDClassifier
from sklearn.metrics import average_precision_score, roc_auc_score
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
from sklearn.tree import DecisionTreeClassifier

from .criticality_models import (
    ALERT_PERCENT, BASE_FEATURES, HORIZON_MINUTES, MODEL_PARAMS, PARIS, RADIUS_M, ROUNDS,
    TEST_DAYS, THREADS, TIME_FEATURES, WEATHER_FEATURES, aligned_pairs, examples,
    limited_onset_alerts, load_counts, station_densities, time_weather,
)
from .velib_data import ROOT, STATIC, WEATHER, activity_points, snapshot_time, weather_rows


OUTPUT = Path(__file__).resolve().parents[1]
SEGMENTS = ("Education", "Business", "Tourism", "Mixed", "No high concentration")
FEATURES = (*BASE_FEATURES, "bikes_le_one", "docks_le_one")
SEED = 42
TREE_PARAMS = {"max_depth": 12, "min_samples_leaf": 300, "random_state": SEED}
LOGISTIC_PARAMS = {
    "loss": "log_loss", "penalty": "l2", "alpha": 1e-5, "max_iter": 12,
    "average": True, "tol": None, "random_state": SEED,
}
FAMILIES = ("Logistic regression", "Decision tree", "LightGBM")


def city_segments(poi_counts):
    thresholds = np.quantile(poi_counts, 0.75, axis=0, method="higher")
    high = (poi_counts >= thresholds) & (poi_counts > 0)
    number_high = high.sum(axis=1)
    segment = np.where(number_high == 0, 4, np.where(number_high > 1, 3, high.argmax(axis=1)))
    return segment, thresholds


def fit(family, train, labels, features):
    if family == "LightGBM":
        data = lgb.Dataset(train, label=labels, feature_name=features, categorical_feature=["weather_code"])
        return lgb.train(MODEL_PARAMS, data, num_boost_round=ROUNDS)
    if family == "Decision tree":
        return DecisionTreeClassifier(**TREE_PARAMS).fit(train, labels)
    return make_pipeline(StandardScaler(), SGDClassifier(**LOGISTIC_PARAMS)).fit(train, labels)


def predict(model, x):
    if isinstance(model, lgb.Booster):
        return model.predict(x, num_threads=THREADS)
    return model.predict_proba(x)[:, 1]


def ranking_metrics(labels, scores, candidates, ends):
    onset_labels = labels[candidates]
    onset_scores = scores[candidates]
    return {
        "overall_ap": average_precision_score(labels, scores),
        "overall_auroc": roc_auc_score(labels, scores),
        "onset_ap": average_precision_score(onset_labels, onset_scores),
        "onset_auroc": roc_auc_score(onset_labels, onset_scores),
        **limited_onset_alerts(labels, scores, candidates, ends),
    }


def main():
    snapshots = sorted((snapshot_time(path), path) for path in (ROOT / "data/station").glob("date=*/station_status_*.parquet"))
    if not snapshots:
        raise ValueError("No Vélib snapshots found in data/station")
    stamps, paths = map(list, zip(*snapshots))
    dates = [stamp.astimezone(PARIS).date() for stamp in stamps]
    days = sorted(set(dates))
    if len(days) <= TEST_DAYS:
        raise ValueError("There must be more observed days than the held-out test period")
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
    poi_groups = activity_points(pois)
    _, poi_counts = station_densities(stations, poi_groups)
    segment, thresholds = city_segments(poi_counts)
    one_hot = np.eye(len(SEGMENTS), dtype=np.float32)[segment]
    assert (one_hot.sum(axis=1) == 1).all()

    weather = weather_rows(WEATHER / "weather_hourly.parquet", WEATHER_FEATURES)
    temporal = time_weather(stamps, weather)
    weather_matrix = temporal[:, len(TIME_FEATURES):]
    missing_weather = ~np.isfinite(weather_matrix)
    train_times = [now for _, now, _ in train_pairs]
    test_times = [now for _, now, _ in test_pairs]
    medians = np.nanmedian(weather_matrix[train_times], axis=0)
    if not np.isfinite(medians).all():
        raise ValueError("At least one weather variable has no usable training values")
    np.copyto(weather_matrix, medians, where=missing_weather)

    print(f"Reading {len(paths):,} snapshots.", flush=True)
    counts = load_counts(paths, station_ids)
    observed = (counts[:, :, 0] >= 0).any(axis=0)
    x_train, y_train, _ = examples(train_pairs, counts, temporal, one_hot, add_current_flags=True)
    x_test, y_test, ends = examples(test_pairs, counts, temporal, one_hot, add_current_flags=True)
    del counts
    print(f"Fitting on {len(y_train):,} rows and evaluating {len(y_test):,} rows.", flush=True)

    candidates = (x_test[:, :2] > 1).all(axis=1)
    test_dates = [dates[now] for now in test_times]
    boundaries = np.r_[0, np.flatnonzero(np.asarray(test_dates[:-1]) != test_dates[1:]) + 1, len(ends)]
    row_offsets = np.r_[0, ends]
    daily = []
    for start, stop in zip(boundaries[:-1], boundaries[1:]):
        rows = slice(row_offsets[start], row_offsets[stop])
        daily.append({
            "date": test_dates[start].isoformat(), "rows": len(y_test[rows]), "positives": int(y_test[rows].sum()),
            "onset_rows": int(candidates[rows].sum()), "onset_positives": int(y_test[rows][candidates[rows]].sum()),
            "models": [],
        })

    model_dir = OUTPUT / "models"
    model_dir.mkdir(parents=True, exist_ok=True)
    results = []
    for family in FAMILIES:
        for variant in ("A", "B"):
            features = list(FEATURES)
            if variant == "B":
                features.extend("segment_" + name.lower().replace(" ", "_") for name in SEGMENTS)
            print(f"Fitting {family} {variant} with {len(features)} inputs.", flush=True)
            train, test = x_train[:, :len(features)], x_test[:, :len(features)]
            model = fit(family, train, y_train, features)
            scores = predict(model, test)
            stem = family.lower().replace(" ", "_") + "_" + variant.lower()
            if family == "LightGBM":
                path = model_dir / (stem + ".txt")
                model.save_model(path)
                restored = lgb.Booster(model_file=path)
            else:
                path = model_dir / (stem + ".joblib")
                joblib.dump(model, path)
                restored = joblib.load(path)
            np.testing.assert_allclose(predict(restored, test[:100]), scores[:100])
            metrics = ranking_metrics(y_test, scores, candidates, ends)
            assert 0 <= scores.min() <= scores.max() <= 1
            results.append({"family": family, "variant": variant, "features": features, "file": path.name,
                            **metrics, "brier": float(np.mean((scores - y_test) ** 2))})
            for entry, start, stop in zip(daily, boundaries[:-1], boundaries[1:]):
                begin, end = row_offsets[start], row_offsets[stop]
                day = slice(begin, end)
                entry["models"].append({"family": family, "variant": variant, **ranking_metrics(
                    y_test[day], scores[day], candidates[day], ends[start:stop] - begin,
                )})
            print(f"  Onset AP {metrics['onset_ap']:.6f}; alert precision {metrics['precision']:.6f}.", flush=True)

    segments = []
    for i, name in enumerate(SEGMENTS):
        segment_candidates = candidates & (x_test[:, len(FEATURES) + i] == 1)
        segments.append({"name": name, "stations": int(np.count_nonzero(observed & (segment == i))),
                         "onset_rows": int(segment_candidates.sum()),
                         "onset_positives": int(y_test[segment_candidates].sum())})
    data = {
        "data": {"horizon_minutes": HORIZON_MINUTES, "snapshots": len(paths), "stations": int(observed.sum()),
                 "registry_stations": len(stations), "train_start": min(dates).isoformat(),
                 "train_end": dates[train_pairs[-1][1]].isoformat(), "test_start": split.isoformat(),
                 "test_end": stamps[test_pairs[-1][1]].astimezone(PARIS).isoformat(),
                 "train_snapshots": len(train_pairs), "test_snapshots": len(test_pairs),
                 "crossing_snapshots": len(eligible) - len(train_pairs) - len(test_pairs),
                 "train_rows": len(y_train), "train_positives": int(y_train.sum()),
                 "test_rows": len(y_test), "test_positives": int(y_test.sum()),
                 "onset_rows": int(candidates.sum()), "onset_positives": int(y_test[candidates].sum()),
                 "current_critical_rows": int((~candidates).sum()),
                 "persisting_positives": int(y_test[~candidates].sum()),
                 "poi_radius_m": RADIUS_M, "poi_features": [len(group) for group in poi_groups],
                 "poi_thresholds": thresholds.tolist(),
                 "osm_date": datetime.fromisoformat(pois["osm3s"]["timestamp_osm_base"]).date().isoformat(),
                 "weather_imputation": {"medians": dict(zip(WEATHER_FEATURES, medians.tolist())),
                                        "train_missing": missing_weather[train_times].sum(axis=0).tolist(),
                                        "test_missing": missing_weather[test_times].sum(axis=0).tolist()}},
        "models": results, "daily": daily, "segments": segments, "alert_percent": ALERT_PERCENT,
        "references": {"persistence": ranking_metrics(y_test, (~candidates).astype(float), candidates, ends),
                       "nearest_threshold": ranking_metrics(y_test, -x_test[:, :2].min(axis=1), candidates, ends)},
        "parameters": {"Decision tree": TREE_PARAMS, "Logistic regression": LOGISTIC_PARAMS,
                       "LightGBM": {**MODEL_PARAMS, "rounds": ROUNDS}},
        "versions": {"python": platform.python_version(), **{name: version(name) for name in
                     ("lightgbm", "scikit-learn", "numpy", "pyarrow", "joblib", "matplotlib", "tzdata")}},
    }
    assert sum(day["rows"] for day in daily) == len(y_test)
    assert sum(group["onset_positives"] for group in segments) == data["data"]["onset_positives"]
    (OUTPUT / "metrics.json").write_text(json.dumps(data, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    with (OUTPUT / "station_segments.csv").open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(("station_id", "latitude", "longitude", "segment", "observed", "education", "business", "tourism"))
        for station, i, seen, local_pois in zip(stations, segment, observed, poi_counts):
            writer.writerow((station["station_id"], station["lat"], station["lon"], SEGMENTS[i], int(seen), *local_pois))
    print(f"Saved six fitted models and results to {OUTPUT}.", flush=True)


if __name__ == "__main__":
    main()
