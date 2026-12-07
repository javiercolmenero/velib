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
│   ├── serve.py              # launches the web app locally (python3 src/serve.py)
│   ├── velib_data.py         # shared paths and loaders used by every section
│   ├── index.html            # main app shell (navigation between Dashboard, EDA, Modeling)
│   ├── css/                  # shared app shell styles
│   ├── js/                   # top-level section navigation
│   ├── dashboard/            # interactive station map (exporter, css, js, generated data)
│   ├── eda/                  # exploratory data analysis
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

Run commands from the repository root:

```sh
python -m pip install -r requirements.txt
```

## Sections

### EDA (`src/eda/`)

Nothing here yet. See [`src/eda/README.md`](src/eda/README.md) for conventions.
Current exploratory write-up: [`reports/exploratory_summary_latex.pdf`](reports/exploratory_summary_latex.pdf).

### Dashboard (`src/dashboard/`)

Each section owns its own exporter, styles, scripts, and generated JSON data,
while the app shell (`src/index.html`) and server (`src/serve.py`) live at the
top level of `src/`:

```text
src/
├── serve.py                  # local HTTP server for the whole app
├── index.html                # multi-section app shell (Dashboard | EDA | Modeling)
├── css/style.css             # shared shell & nav styles
├── js/nav.js                 # section tab switching
└── dashboard/
    ├── export_data.py        # reads data/ -> writes src/dashboard/data/*.json
    ├── css/dashboard.css     # dashboard-specific styles
    └── js/
        ├── config.js         # shared constants & helpers
        ├── map.js            # Leaflet map, Plan IGN tiles, arrondissements, heatmaps, stations
        ├── charts.js         # 15-minute occupancy & hourly weather charts (Chart.js)
        ├── station_panel.js  # station detail drawer, hourly/state charts & heatmap
        ├── playback.js       # date/time controls, on-demand daily JSON loader, playback loop
        └── main.js           # dashboard entrypoint
```

#### Running the app

1. **First time only** (or after updating files under `data/`), export the dashboard JSON data into `src/dashboard/data/`:
   ```sh
   python3 src/dashboard/export_data.py
   ```
2. **Every time you want to view the app**, start the local server from the repo root:
   ```sh
   python3 src/serve.py
   ```
   This starts a local HTTP server at `http://127.0.0.1:8000/` and opens the app in your browser automatically. Press `Ctrl+C` in the terminal to stop it.

*(Module syntax also works: `python -m src.dashboard.export_data` and `python -m src.serve`.)*

> **Why a local server?** Because the modular front end uses ES modules and `fetch()` to load `data/*.json` on demand, browsers block opening `src/index.html` directly via `file://`.

An internet connection is needed for the Plan IGN basemap and the Leaflet /
Chart.js CDN libraries. `--status-dir`, `--weather-dir`, and `--output` can be
passed to `export_data.py`, and `--port` / `--no-open` to `serve.py`.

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
  Daily snapshot slices are fetched on demand (`data/days/YYYY-MM-DD.json`) and
  cached in memory.
- **Weather:** the daily summary and the hourly temperature/rain/wind chart are
  synced with the date and time pickers.

### Modeling (`src/modeling/`)

Nothing here yet. Modeling scripts will be developed in this folder.
