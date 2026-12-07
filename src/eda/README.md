# EDA

Exploratory data analysis for the project. Nothing is here yet.

Put analysis scripts (or notebooks under `notebooks/`) in this folder. Load data
through the shared helpers so every section reads the same files:

```python
from src.velib_data import STATION, STATIC, WEATHER, REPORTS, weather_rows, snapshot_time
```

Run scripts as modules from the repo root, e.g. `python -m src.eda.<script>`.
Write any figures or tables into `reports/`.
