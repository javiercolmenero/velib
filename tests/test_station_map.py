from base64 import b64decode
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import pyarrow as pa
import pyarrow.parquet as pq

from src.station_map import (
    UNKNOWN_OCCUPANCY,
    occupancy_palette,
    occupancy_percent,
    quarter_hour_occupancy,
    summarize_status,
    weather_by_day,
)


def status(station_id, bikes, docks, installed=1, renting=1, returning=1):
    return {
        "station_id": station_id,
        "num_bikes_available": bikes,
        "num_docks_available": docks,
        "is_installed": installed,
        "is_renting": renting,
        "is_returning": returning,
    }


class StationMapTest(TestCase):
    def test_occupancy_percent_keeps_free_and_full_distinct(self):
        for bikes, docks, expected in (
            (0, 0, UNKNOWN_OCCUPANCY), (0, 20, 0), (1, 999, 1),
            (1, 3, 25), (1, 1, 50), (3, 1, 75), (999, 1, 99), (20, 0, 100),
        ):
            with self.subTest(bikes=bikes, docks=docks):
                self.assertEqual(occupancy_percent(bikes, docks), expected)

    def test_palette_interpolates_between_legend_stops(self):
        colors = occupancy_palette()
        self.assertEqual(len(colors), 101)
        self.assertEqual(colors[::50], ["#0b7a3b", "#f7c948", "#e63946"])
        self.assertNotIn(colors[55], (colors[50], colors[60]))

    def test_counts_critical_operational_snapshots_across_days(self):
        with TemporaryDirectory() as directory:
            for day, rows in enumerate((
                [status(10, 2, 2), status(10, 1, 2), status(10, 2, 1), status(10, 1, 1)],
                [
                    status(10, 2, 1),
                    status(10, None, 0),
                    status(10, -1, 0),
                    status(20, 3, 0, renting=0),
                    status(30, 0, 0, installed=0),
                    status(30, 0, 0, renting=0, returning=0),
                ],
            ), start=1):
                partition = Path(directory) / f"date=2026-10-{day:02}"
                partition.mkdir()
                pq.write_table(pa.Table.from_pylist(rows), partition / f"station_status_202610{day:02}T000000Z.parquet")

            counts, _, dates, files = summarize_status(Path(directory))

        self.assertEqual(counts, {10: (5, 4), 20: (1, 1)})
        self.assertEqual(dates, "2026-10-01 to 2026-10-02")
        self.assertEqual(files, 2)

    def test_station_profiles_use_operational_rows_and_round_before_paris_dst_conversion(self):
        with TemporaryDirectory() as directory:
            for day, observations in (
                (25, [
                    ("00:02:00", status(10, 0, 10)),
                    ("00:20:00", status(10, 3, 7)),
                    ("00:40:00", status(10, 5, 5)),
                    ("00:57:55", status(10, 7, 3)),
                    ("01:25:00", status(10, 2, 0)),
                    ("01:35:00", status(10, 1, 2)),
                    ("01:35:00", status(10, 4, 6, installed=0)),
                    ("01:35:00", status(10, 4, 6, renting=0, returning=0)),
                    ("01:58:00", status(10, 4, 6)),
                ]),
                (26, [("01:00:00", status(10, 2, 6, renting=0)), ("01:05:00", status(10, 0, 0))]),
            ):
                partition = Path(directory) / f"date=2026-10-{day}"
                partition.mkdir()
                rows = [dict(row, ingested_at_utc=f"2026-10-{day}T{stamp}+00:00") for stamp, row in observations]
                pq.write_table(pa.Table.from_pylist(rows), partition / f"station_status_202610{day}T101000Z.parquet")

            counts, profiles, _, _ = summarize_status(Path(directory))

        self.assertEqual(counts[10], (9, 4))
        profile = profiles[10]
        weekday, weekend = profile["hourly"]
        self.assertEqual(weekday[2], 25)
        self.assertEqual(weekend[2:4], [47.22, 40])
        self.assertIsNone(weekend[1])
        self.assertEqual(profile["heatmap"][6 * 24 + 2], 47.22)
        self.assertEqual(profile["states"][0][10:15], [1, 1, 0, 0, 0])
        self.assertEqual(profile["states"][1][10:15], [1, 2, 1, 1, 1])
        self.assertEqual(profile["states"][1][15:20], [0, 0, 1, 0, 0])

    def test_occupancy_and_colors_use_first_snapshot_of_each_quarter_hour(self):
        with TemporaryDirectory() as directory:
            partition = Path(directory) / "date=2026-10-25"
            partition.mkdir()
            for stamp, rows in {
                "20261025T022200+0200": [status(10, 8, 2), status(20, 9, 1)],
                "20261025T021700+0200": [status(10, 2, 8)],
                "20261025T020200+0200": [status(10, 9, 1), status(20, 5, 5)],
                "20261025T010300Z": [status(10, 1, 9), status(20, 8, 0), status(30, 5, 5, installed=0)],
            }.items():
                pq.write_table(pa.Table.from_pylist(rows), partition / f"station_status_{stamp}.parquet")

            intervals = quarter_hour_occupancy(Path(directory), [20, 10, 30])["2026-10-25"]

        self.assertEqual(len(intervals), 100)
        self.assertEqual(intervals[10], {"label": "02:30 CEST", "occupancy": None})
        self.assertEqual(intervals[8]["captured"], "02:02:00 CEST")
        self.assertEqual(intervals[9]["captured"], "02:17:00 CEST")
        self.assertEqual(intervals[12]["captured"], "02:03:00 CET")
        for index, network_occupancy, station_occupancy in (
            (8, 70.0, [50, 90, UNKNOWN_OCCUPANCY]),
            (9, 20.0, [UNKNOWN_OCCUPANCY, 20, UNKNOWN_OCCUPANCY]),
            (12, 50.0, [100, 10, UNKNOWN_OCCUPANCY]),
        ):
            self.assertEqual(intervals[index]["occupancy"], network_occupancy)
            self.assertEqual(b64decode(intervals[index]["states"]), bytes(station_occupancy))

    def test_weather_distinguishes_repeated_paris_hours_and_keeps_missing_values(self):
        intervals = {"2026-10-25": [{}] * 100, "2026-10-26": [{}] * 96}
        with TemporaryDirectory() as directory:
            weather_dir = Path(directory)
            pq.write_table(pa.table({
                "date": [datetime(2026, 10, 25, hour, tzinfo=timezone.utc) for hour in (0, 1)],
                "temperature_2m": [13.0, 12.0],
                "rain": [0.0, float("nan")],
                "wind_speed_10m": [None, 8.0],
            }), weather_dir / "weather_hourly.parquet")
            pq.write_table(pa.table({
                "date": [datetime(2026, 10, 25, 22, tzinfo=timezone.utc)],
                "temperature_2m_min": [8.0],
                "temperature_2m_max": [15.0],
                "precipitation_sum": [0.0],
                "wind_speed_10m_max": [17.0],
            }), weather_dir / "weather_daily.parquet")

            weather = weather_by_day(weather_dir, intervals)
            missing = weather_by_day(weather_dir / "missing", intervals)

        first_day = weather["2026-10-25"]
        self.assertEqual(len(first_day["hourly"]), 25)
        self.assertEqual(first_day["hourly"][2], {"temperature_2m": 13.0, "rain": 0.0, "wind_speed_10m": None})
        self.assertEqual(first_day["hourly"][3], {"temperature_2m": 12.0, "rain": None, "wind_speed_10m": 8.0})
        self.assertIsNone(first_day["hourly"][4])
        self.assertIsNone(first_day["daily"])
        self.assertEqual(weather["2026-10-26"]["daily"]["precipitation_sum"], 0.0)
        self.assertEqual(missing["2026-10-26"], {"daily": None, "hourly": [None] * 24})
