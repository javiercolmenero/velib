# Vélib' Spatio-Temporal Analysis & Criticality Prediction

Analysis of Vélib' station availability across Paris during October 2026, and
machine-learning prediction of **critical** station states (≤ 1 bike or ≤ 1 free
dock) 15 minutes ahead, using station readings, time, weather and urban context.

**Team:** Filippo Vitozzi, Ginevra Gurioli, Javier Colmenero (UPC · DALAS)

## Research questions

1. **Urban context:** Do stations near universities, offices, tourist landmarks or
   on steep terrain have distinct daily occupancy profiles?
2. **Time and weather:** How do rush hours, weekdays vs. weekends, rain,
   temperature and wind change borrowing and return patterns?
3. **Criticality prediction:** Can we predict station criticality 15 minutes ahead,
   and do urban-context features add measurable lift over autoregressive and
   weather signals?

## Repository layout

```text
velib/
├── README.md
├── requirements.txt
├── data/                     # all collected data (complete, read-only)
│   ├── station/              # date=YYYY-MM-DD/station_status_*.parquet (5-min snapshots, Paris dates)
│   ├── weather/              # weather_hourly.parquet, weather_daily.parquet (Open-Meteo)
│   └── static/               # station_information.json, activity_pois.json, arrondissements.geojson
├── src/
│   ├── velib_data.py         # shared paths and loaders used by every section
│   ├── eda/                  # exploratory data analysis
│   ├── dashboard/            # interactive station map
│   └── modeling/             # criticality models
├── reports/                  # final report material and generated outputs
└── archive/
    └── data_collection/      # scripts that extracted the data (kept as a record)
```

Each section of the final deliverable has its own folder under `src/`.
Shared code lives only in `src/velib_data.py`, so the sections never import each other.

## Data

| Layer | Source | Granularity | Location |
|---|---|---|---|
| Station status | Vélib' GBFS `station_status.json` | Every 5 min, ~1,500 stations, 1–31 Oct 2026 | `data/station/` |
| Station registry | Vélib' GBFS `station_information.json` | Static (coordinates, capacity, name) | `data/static/station_information.json` |
| Points of interest | OpenStreetMap (Overpass) | Static (universities, offices, tourism) | `data/static/activity_pois.json` |
| Arrondissements | Paris Open Data | Static boundaries | `data/static/arrondissements.geojson` |
| Weather | Open-Meteo Historical Weather API (48.8566 N, 2.3522 E) | Hourly + daily | `data/weather/` |

Station data is partitioned by Paris local date because of its volume (~437k rows per day).
Weather is one small file per granularity and is joined to snapshots on the hourly timestamp.

The scripts that collected this data (Railway poller, volume downloader, Open-Meteo
pull) are in [`archive/data_collection/`](archive/data_collection/README.md). You
don't need to re-run them.

## Setup

```sh
python -m pip install -r requirements.txt
```

Run every command from the repository root, as a module (`python -m ...`).

## Sections

### EDA (`src/eda/`)

Nothing here yet. See [`src/eda/README.md`](src/eda/README.md) for conventions.
Current exploratory write-up: [`reports/exploratory_summary_latex.pdf`](reports/exploratory_summary_latex.pdf).

### Dashboard (`src/dashboard/`)

```sh
python -m src.dashboard.build_map      # -> reports/station_map.html
python -m src.dashboard.export_data    # -> reports/dashboard_data/ (geography.json, observations.npz)
```

Open `reports/station_map.html` in a browser with internet access. The Plan IGN
basemap and the map and chart libraries load from CDNs. `--status-dir` and
`--weather-dir` override the default data folders. Missing static reference
files are downloaded from the public Vélib' and OpenStreetMap feeds.

- **Stations:** circle size is the dock capacity. Click a station to open its
  details: a weekday vs. weekend hourly occupancy profile, a weekday×hour heatmap,
  and 100% stacked hourly shares of empty / almost empty / normal / almost full /
  full snapshots. Occupancy averages leave out snapshots with zero bikes and zero
  free docks.
- **Layers:** heat layers show university/college, office/commercial and
  tourism/landmark density from OpenStreetMap, plus arrondissement boundaries.
- **Playback:** pick a date and a 15-minute interval, or press Play (one interval
  per second at 1×). Occupancy = bikes / (bikes + free docks). Colours go from green
  (0%) through yellow (50%) to red (100%). Stations without a usable reading are gray.
- **Weather:** the daily summary and the hourly temperature/rain/wind chart are
  synced with the date and time pickers.

The dashboard is currently a single generated HTML file. The plan is to split it
into `export_data.py` (JSON) plus a modular front end (`app/index.html`, `css/`,
`js/`).

### Modeling (`src/modeling/`)

Nothing here yet. Modeling scripts will be developed in this folder.
