# Modeling

Criticality models for the project (predicting stations with ≤ 1 bike or ≤ 1 free
dock 15 minutes ahead). Nothing is here yet.

Put modeling scripts in this folder. Load data through the shared helpers so every
section reads the same files:

```python
from src.velib_data import STATION, STATIC, WEATHER, REPORTS, weather_rows, snapshot_time
```

Run scripts as modules from the repo root, e.g. `python -m src.modeling.<script>`.
Write any figures, tables or saved models into `reports/`.
