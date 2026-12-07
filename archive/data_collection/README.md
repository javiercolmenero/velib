# Data collection (archived)

These scripts produced every dataset under `data/`. Collection is finished, so they
are kept only as a record of how the data was extracted. They are **not maintained**,
and nothing in `src/` imports them. Paths inside them refer to the layout in use at
the time they ran.

| File | What it did | Output now in |
|---|---|---|
| `collect_velib.py` | Polled the Vélib' GBFS `station_status.json` every 5 minutes on Railway and wrote one Parquet snapshot per poll (UTC-dated folders). | `data/station/` |
| `Dockerfile`, `RAILWAY.md` | Deployment of `collect_velib.py` as a persistent Railway service with a mounted volume. | — |
| `fetch_velib.py` | Downloaded the snapshots from the Railway volume over `railway ssh`, then re-partitioned them by **Paris** local date (1–31 Oct 2026). | `data/station/date=YYYY-MM-DD/` |
| `weather_api.py` | Pulled hourly and daily Paris weather (48.8566 N, 2.3522 E, `Europe/Paris`) for 1–31 Oct 2026 from the Open-Meteo archive API. | `data/weather/` |

Static reference files (`data/static/`) were fetched from the public Vélib'
`station_information.json` feed and the OpenStreetMap Overpass API by the dashboard
builder when they were missing.
