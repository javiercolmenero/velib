# Vélib’ 15-minute criticality forecasting

## Technical report

This experiment measures the incremental predictive value of a functional city segment for a station. Each of three algorithm families was fitted twice. A uses measurements from the Vélib’ feed, time features derived from those measurements, and weather. B adds a one-hot encoding of the station’s segment. The two versions of each algorithm share the same rows, target and hyperparameters. The experiment extends the repository’s earlier LightGBM comparison, which supplied three continuous POI densities to its context-aware model.

## Inputs and eligibility

| Input | Cached project files | Use |
|---|---|---|
| Smovengo GBFS station status | `data/station/date=*/station_status_*.parquet` | Bike and dock counts, operating flags, station ID and timestamp |
| Smovengo GBFS station registry | `data/static/station_information.json` | Fixed station universe and coordinates for the segment assignment |
| Open-Meteo archive | `data/weather/weather_hourly.parquet` | Hourly series requested at 48.8566° N, 2.3522° E |
| OpenStreetMap | `data/static/activity_pois.json` | Locations for three types of nearby activity |
| Ville de Paris | `data/static/arrondissements.geojson` | Map outlines in the visual report |

The source archive contains 8,619 snapshots, nominally at five-minute intervals. Snapshot timestamps come from the filenames. They are parsed with their offsets and converted to UTC before aligning snapshots, preserving both occurrences of the repeated hour on 25 October. For each issue time \(t\), the lag and target must occupy their respective five-minute slots at \(t-15\) and \(t+15\) minutes, each within one minute of the nominal elapsed time. The pipeline skips gaps, rejects duplicate UTC slots and rejects duplicate eligible station IDs within a snapshot. All three station readings must be present in the registry, have nonnegative bike and dock counts, and be installed with rentals or returns enabled. This matches the earlier experiment’s operating definition. Temporarily unavailable readings can reduce coverage.

PyArrow projects the station ID and count columns and filters for eligible station statuses. The scan fills an integer array indexed by issue time and sorted registry ID, with a sentinel for unavailable readings. Aligned examples use a shared float32 matrix. A uses its first 20 columns and B uses all 25.

The label is one if the target snapshot has at most one available bike **or** at most one free dock. The evaluation counts station–snapshot pairs, so a sequence of positive readings at one station can contribute multiple times. A new critical reading is a positive label when both counts at issue time were strictly above one. The two endpoint snapshots define this transition. Intermediate changes in status are possible.

### Chronological holdout

| Split | Issue dates in Paris | Eligible snapshot times | Station–snapshot rows |
|---|---|---:|---:|
| Train | 1–25 October 2026 | 6,986 | 10,335,832 |
| Test | 26–31 October 2026 | 1,622 | 2,402,775 |

Training labels must precede midnight at the start of 26 October. Three potential training issue times whose targets cross that boundary are discarded. Test forecasts can use lagged readings before the boundary because they were available at issue time. Eight other snapshots do not yield an aligned triplet. The last test forecast is issued at 15:07 Paris time on 31 October. This is the same historical test window used in the previous project experiment and is a temporal test on substantially the same station network. Hyperparameters for each pair were fixed before this run, with no tuning on the held-out rows. This design does not estimate performance at unseen stations.

## Feature construction

**A has 20 inputs.** Four numeric station features are available bikes, free docks and their two current-minus-lag changes over 15 minutes. Two binary indicators flag bike and dock counts at or below one. Four cyclical terms encode the sine and cosine of Paris time of day and day of week. The ten weather variables are 2 m temperature, relative humidity and apparent temperature, rain, snowfall, snow depth, weather code, cloud cover, 10 m wind gusts and wind speed. Join each reading to the weather archive by the UTC hour floored at issue time. Imputation, if needed, uses a median for each column computed over eligible training issue times. `metrics.json` records the medians and missing-value counts by split. LightGBM handles the weather code as categorical. The tree and logistic regression use its numeric code.

**B has 25 inputs.** The extra five binary columns encode exactly one functional segment. Count point features in each of three OpenStreetMap groups within 500 m of the station. University or college amenities define education. A tagged office or commercial land use defines business. Selected attractions, museums, galleries, viewpoints, zoos, theme parks and historic monuments define tourism. The existing parser represents ways and relations by their reported centres. It can count one feature in more than one group. Distances use a spherical Earth with radius 6,371,008.8 m. A three-dimensional unit-sphere KD-tree performs the radius join using the corresponding chord length.

For each group, compute the empirical 75th-percentile count across all 1,526 cached registry stations using NumPy’s `higher` method. A category is high when its count is positive and at least that cutoff. Ties at the cutoff remain high. Exactly one high category gives the corresponding segment, two or three give **Mixed**, and zero give **No high concentration**. The rule uses fixed registry geometry and no outcome data. It treats Paris and suburban stations identically. “No high concentration” can include mapped POIs below the cutoffs. The code produces `station_segments.csv` with counts, assignments and archive coverage. Maps display the observed subset of the registry. Spatial coordinates, station identifiers, raw POI counts and administrative boundaries are excluded from both fitted feature matrices.

| Activity | Mapped features in extract | High-count cutoff within 500 m |
|---|---:|---:|
| Education | 630 | 5 |
| Business | 10,375 | 62 |
| Tourism | 1,579 | 8 |

All ten weather columns were complete at the 8,608 issue times used for fitting or evaluation. Among the 1,507 observed stations, 376 were mixed and 864 had no high concentration. The three single-category groups each contained fewer than 100 stations.

## Model choices

| Family | Role and fixed settings |
|---|---|
| Logistic regression | Additive log-odds reference. `StandardScaler` is fitted on training inputs. L2-regularized `SGDClassifier` optimizes log loss with `alpha=1e-5`, 12 epochs, averaged weights, optimal learning-rate schedule and seed 42. A fixed epoch count is practical for the 10.3 million training rows. |
| Decision tree | Single CART classifier for nonlinear thresholds and interactions. Gini splits, maximum depth 12, at least 300 rows per leaf and seed 42. The depth and leaf constraints limit fragmentation and stabilize leaf fractions. |
| LightGBM | Boosted histogram trees, carried forward from the previous comparison. Binary objective, 64 rounds, learning rate 0.1, at most 31 leaves, at most 63 bins, 150 minimum rows per leaf, deterministic column-wise fitting and seed 42. Training uses up to six threads. |

Each fit uses all eligible rows without class weights or resampling. Probabilities are used for ranking. They have no post-fit calibration. Hyperparameters serve a controlled A/B comparison at this training budget. Rankings across families also depend on these choices and should be interpreted accordingly.

## Evaluation

The primary metric is average precision (AP) on the onset subset. AP weights observed precision by increases in recall over score thresholds. The prevalence of onset is the AP of a constant score. We also compute AP and AUROC across all station readings, onset AUROC, and the overall Brier score as a squared probability error. A persistence reference uses the current critical flag as a binary score. A second reference ranks issue-time risk by the negative of the smaller available count.

For the constrained alert test, each snapshot gets `max(1, floor(0.01 * candidates))` alerts if there are candidates. Candidates are the station readings with both issue-time counts greater than one and an eligible target. For every model and both references, ties fall back to ascending station ID. We sum correct alerts and all alerts across snapshots before computing precision. Recall divides the count of correct alerts by the full number of eligible new critical readings in the relevant period. The daily comparison recomputes onset AP separately for each date and plots paired B minus A differences in percentage points. Date-level variation is reported descriptively. Nearby stations and consecutive snapshots can be correlated, and a six-day holdout gives limited information about variation across weeks.

The map layer is a proxy for nearby activity, dependent on OpenStreetMap coverage and the classification rule. The extract is dated 17 November 2026, after the measured month, and the weather feed is a historical reconstruction. Both input choices make this a retrospective comparison. The map can encode location-related differences such as centrality. A predictive gain therefore does not identify a causal effect of the nearby activity. Offline alert candidates are also conditional on a future usable reading. In service, some current candidates may become unavailable, and the allocation and score distribution could change.

## Held-out results

| Model | Overall AP | Overall AUROC | Onset AP | Onset AUROC | Alert precision | Alert recall | Brier |
|---|---:|---:|---:|---:|---:|---:|---:|
| Logistic regression A | 74.65% | 0.9179 | 6.82% | 0.6404 | 11.26% | 3.13% | 0.05184 |
| Logistic regression B | 74.23% | 0.9193 | 6.84% | 0.6497 | 10.30% | 2.86% | 0.05188 |
| Decision tree A | 87.94% | 0.9736 | 27.11% | 0.9260 | 27.86% | 7.74% | 0.04473 |
| Decision tree B | 88.19% | 0.9740 | 27.41% | 0.9267 | 28.50% | 7.92% | 0.04451 |
| LightGBM A | 88.26% | 0.9745 | 27.65% | 0.9302 | 28.78% | 7.99% | 0.04451 |
| LightGBM B | 88.40% | 0.9747 | 27.69% | 0.9305 | 29.11% | 8.08% | 0.04437 |

The persistence reference scored 70.46% overall AP. Its constant onset scores gave 3.47% onset AP and 0.5000 AUROC. The nearest-threshold reference scored 18.56% onset AP and 20.76% alert precision, with 4,023 correct alerts out of 19,381. The largest pooled gain from A to B was +0.30 percentage points for the decision tree. LightGBM gained +0.03 points. Pooled AP compares scores across days, so it can differ from an average of daily AP values.

## Reproduction

From the `velib` repository root, enter `filippo report` and use Python 3.12 and Tectonic. The paths in the input table are relative to the repository root.

```sh
cd "filippo report"
python -m pip install -r requirements-context.txt
python -m src.context_experiment
python -m src.context_figures
tectonic velib_visual_report.tex
python -m unittest discover -s tests -p test_criticality_models.py
```

`src/context_experiment.py` creates the six fitted models and the machine-readable results. It reloads each exported estimator and verifies the first 100 held-out predictions. `src/criticality_models.py` and `src/velib_data.py` provide the shared snapshot alignment, matrix assembly and file parsing. `src/context_figures.py` creates all four vector graphics and `numbers.tex` from the saved outputs. `velib_visual_report.tex` composes the PDF. Exact library versions, input column order, fit settings, dataset counts, overall and daily results, and alert volumes are in `metrics.json`.

Data sources include the [Vélib’ Métropole GBFS feed](https://transport.data.gouv.fr/datasets/velib-velos-et-bornes-disponibilite-temps-reel), [Open-Meteo Historical Weather API](https://open-meteo.com/en/docs/historical-weather-api), [OpenStreetMap contributors](https://www.openstreetmap.org/copyright) and [Paris Data arrondissement boundaries](https://opendata.paris.fr/explore/dataset/arrondissements/information/). The latter two layers are available under the Open Database License.
