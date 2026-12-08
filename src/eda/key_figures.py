"""Five key EDA figures for the Vélib' project.

Run from the repo root:
    python -m src.eda.key_figures

Writes PNGs to reports/figures/eda/:
    1_station_types.png      clustering of daily occupancy profiles (RQ1)
    2_empty_full_map.png     where stations are empty / full, and when (RQ1, RQ2)
    3_commuter_flows.png     net bike flows, morning vs evening rush (RQ1, RQ2)
    4_rain_effect.png        rain effect on activity, controlling for hour of week (RQ2)
    5_critical_in_15min.png  P(critical in 15 min | current state): the baseline to beat (RQ3)
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.dataset as ds
from matplotlib.colors import LinearSegmentedColormap, TwoSlopeNorm
from matplotlib.lines import Line2D
from scipy.spatial import cKDTree
from shapely.geometry import shape
from sklearn.cluster import KMeans

from src.velib_data import BIKES, DOCKS, OPERATIONAL, REPORTS, STATIC, STATION, WEATHER, snapshot_time

OUT = REPORTS / "figures" / "eda"
TZ = "Europe/Paris"
PARTIAL_DAYS = {"2026-10-01", "2026-10-31"}  # collection started/stopped mid-day
REBALANCING_JUMP = 8  # |change| >= 8 bikes in 5 min = operator truck, not users
CRITICAL = 1  # <= 1 bike (empty) or <= 1 free dock (full)
PARIS_BOX = (2.22, 2.47, 48.812, 48.905)  # lon min/max, lat min/max

# Reference palette (dataviz skill, light mode)
INK, INK_2, GRID, AXIS = "#191919", "#666666", "#e7e7e7", "#c2c2c2"
BLUE, RED, GRAY_MID = "#257de0", "#ec4647", "#efefef"
SERIES = ["#257de0", "#f47230", "#00b894", "#f2a600"]
DIVERGING = LinearSegmentedColormap.from_list("bluegrayred", ["#0f4a96", "#519ced", GRAY_MID, "#f08a8a", "#b3202a"])
REDS = LinearSegmentedColormap.from_list("reds", ["#ffffff", "#fbd3d3", "#f08a8a", "#ec4647", "#b3202a", "#6e1016"])
BLUES = LinearSegmentedColormap.from_list("blues", ["#ffffff", "#cce3fd", "#84b9f3", "#338ced", "#1b64be", "#0e3d7e"])
DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]

plt.rcParams.update({
    "font.family": "sans-serif",
    "font.sans-serif": ["Helvetica Neue", "Helvetica", "Arial", "DejaVu Sans"],
    "font.size": 10,
    "axes.edgecolor": AXIS,
    "axes.labelcolor": INK_2,
    "axes.titlecolor": INK,
    "axes.titlesize": 11,
    "axes.titleweight": "bold",
    "axes.titlelocation": "left",
    "axes.spines.top": False,
    "axes.spines.right": False,
    "axes.grid": True,
    "grid.color": GRID,
    "grid.linewidth": 0.6,
    "xtick.color": INK_2,
    "ytick.color": INK_2,
    "legend.frameon": False,
    "figure.facecolor": "white",
    "savefig.dpi": 200,
    "savefig.bbox": "tight",
})


# --------------------------------------------------------------------------- data

def load_status() -> pd.DataFrame:
    """All operational 5-minute snapshots: one row per station per snapshot, Paris time."""
    files = sorted(STATION.glob("date=*/station_status_*.parquet"))
    dataset = ds.dataset(files, format="parquet")
    table = dataset.to_table(
        columns=["station_id", BIKES, "ebikes_available", DOCKS, "__fragment_index"],
        filter=OPERATIONAL,
    )
    times = pd.DatetimeIndex([snapshot_time(path) for path in files]).tz_convert(TZ)
    df = pd.DataFrame({
        "station_id": table["station_id"].to_numpy(),
        "bikes": table[BIKES].to_numpy().astype("int16"),
        "ebikes": table["ebikes_available"].to_numpy().astype("int16"),
        "docks": table[DOCKS].to_numpy().astype("int16"),
        "ts": times[table["__fragment_index"].to_numpy()],
    })
    df = df[(df.bikes + df.docks) > 0]
    df = df.drop_duplicates(["station_id", "ts"]).sort_values(["station_id", "ts"], ignore_index=True)
    df["occ"] = df.bikes / (df.bikes + df.docks)
    df["day"] = df.ts.dt.strftime("%Y-%m-%d")
    df["hour"] = df.ts.dt.hour.astype("int8")
    df["dow"] = df.ts.dt.dayofweek.astype("int8")
    df["weekday"] = df.dow < 5
    df["full_day"] = ~df.day.isin(PARTIAL_DAYS)
    df["is_empty"] = df.bikes <= CRITICAL
    df["is_full"] = df.docks <= CRITICAL
    return df


def add_flows(df: pd.DataFrame) -> pd.DataFrame:
    """Bike change since the previous snapshot of the same station (only 5-minute gaps)."""
    same = df.station_id.eq(df.station_id.shift())
    gap = df.ts.diff().dt.total_seconds()
    diff = df.bikes.diff().where(same & gap.between(240, 360))
    df["rebalancing"] = diff.abs() >= REBALANCING_JUMP
    df["flow"] = diff.where(~df.rebalancing)  # user-driven net change
    return df


def load_stations() -> pd.DataFrame:
    payload = json.loads((STATIC / "station_information.json").read_text())
    rows = payload["data"]["stations"] if "data" in payload else payload
    return pd.DataFrame(rows)[["station_id", "name", "lat", "lon", "capacity"]].set_index("station_id")


def load_arrondissements() -> list:
    geo = json.loads((STATIC / "arrondissements.geojson").read_text())
    return [shape(feature["geometry"]) for feature in geo["features"]]


def poi_counts(stations: pd.DataFrame, radius_m: float = 300) -> pd.DataFrame:
    """Universities, offices and tourist sites within radius_m of each station."""
    from src.velib_data import activity_points

    groups = activity_points(json.loads((STATIC / "activity_pois.json").read_text()))
    lat0 = np.radians(48.86)
    xy = lambda lat, lon: np.c_[np.asarray(lon) * 111_320 * np.cos(lat0), np.asarray(lat) * 110_540]
    tree_points = xy(stations.lat, stations.lon)
    out = pd.DataFrame(index=stations.index)
    for name, points in zip(["universities", "offices", "tourism"], groups):
        points = np.asarray(points)
        tree = cKDTree(xy(points[:, 0], points[:, 1]))
        out[name] = [len(found) for found in tree.query_ball_point(tree_points, radius_m)]
    return out


# --------------------------------------------------------------------------- helpers

def base_map(ax, arrondissements, title=None):
    for polygon in arrondissements:
        for part in getattr(polygon, "geoms", [polygon]):
            x, y = part.exterior.xy
            ax.fill(x, y, color="#f6f6f6", zorder=0)
            ax.plot(x, y, color="#cfcfcf", linewidth=0.6, zorder=1)
    ax.set_xlim(*PARIS_BOX[:2])
    ax.set_ylim(*PARIS_BOX[2:])
    ax.set_aspect(1 / np.cos(np.radians(48.86)))
    ax.axis("off")
    if title:
        ax.set_title(title)


def in_paris(stations: pd.DataFrame) -> pd.DataFrame:
    lon0, lon1, lat0, lat1 = PARIS_BOX
    return stations[stations.lon.between(lon0, lon1) & stations.lat.between(lat0, lat1)]


def header(fig, title, subtitle):
    fig.suptitle(title, x=0.01, ha="left", fontsize=15, fontweight="bold", color=INK, y=1.02)
    fig.text(0.01, 0.975, subtitle, ha="left", va="top", fontsize=10, color=INK_2)


def save(fig, name):
    OUT.mkdir(parents=True, exist_ok=True)
    fig.savefig(OUT / name)
    plt.close(fig)
    print(f"  saved {OUT / name}")


# --------------------------------------------------------------------------- figures

def fig1_station_types(df, stations, arrondissements, pois, k=3):
    """KMeans on each station's weekday occupancy curve (shape, not level)."""
    work = df[df.weekday & df.full_day]
    profiles = work.groupby(["station_id", "hour"]).occ.mean().unstack().dropna()
    shapes = profiles.sub(profiles.mean(axis=1), axis=0)  # centre: cluster on the daily shape
    labels = KMeans(n_clusters=k, n_init=20, random_state=0).fit_predict(shapes)
    clusters = pd.Series(labels, index=profiles.index)

    # Name clusters by behaviour: morning (8-10h) minus night (2-5h) occupancy
    swing = {c: (profiles[clusters == c][[8, 9, 10]].mean(axis=1) - profiles[clusters == c][[2, 3, 4, 5]].mean(axis=1)).mean()
             for c in range(k)}
    order = sorted(swing, key=swing.get)  # most negative = empties in the morning
    names = {
        order[0]: "Residential: empties in the morning",
        order[-1]: "Work/study: fills in the morning",
    }
    for c in order[1:-1]:
        names[c] = "Mixed: flat profile"
    colors = {order[0]: SERIES[1], order[-1]: SERIES[0], **{c: SERIES[2] for c in order[1:-1]}}

    fig = plt.figure(figsize=(14, 6.4))
    grid = fig.add_gridspec(2, 2, width_ratios=[1.05, 1], height_ratios=[3, 1.25], wspace=0.08, hspace=0.45)
    ax = fig.add_subplot(grid[0, 0])
    hours = np.arange(24)
    for c in [order[0], *order[1:-1], order[-1]]:
        members = profiles[clusters == c]
        mean = members.mean() * 100
        q1, q3 = members.quantile(0.25) * 100, members.quantile(0.75) * 100
        ax.fill_between(hours, q1, q3, color=colors[c], alpha=0.12, linewidth=0)
        ax.plot(hours, mean, color=colors[c], linewidth=2.2, label=f"{names[c]}  ({len(members)} stations)")
    ax.set_xticks(range(0, 24, 3), [f"{h}h" for h in range(0, 24, 3)])
    ax.set_xlim(0, 23)
    ax.set_ylim(0, 100)
    ax.set_ylabel("Mean occupancy (% of capacity filled with bikes)")
    ax.set_title("Mean weekday profile (band = 25th–75th percentile)")
    ax.legend(loc="upper center", bbox_to_anchor=(0.5, -0.12), ncol=1, fontsize=9.5)

    # POI validation: median POIs within 300 m by cluster
    axb = fig.add_subplot(grid[1, 0])
    axb.axis("off")
    joined = pois.join(clusters.rename("cluster"), how="inner")
    lines = ["Points of interest within 300 m (mean per station):"]
    for c in [order[0], *order[1:-1], order[-1]]:
        part = joined[joined.cluster == c]
        lines.append(f"  {names[c].split(':')[0]:<12} offices {part.offices.mean():5.1f}   "
                     f"universities {part.universities.mean():4.1f}   tourism {part.tourism.mean():4.1f}")
    axb.text(0, 0.2, "\n".join(lines), family="monospace", fontsize=9, color=INK, va="bottom")

    axm = fig.add_subplot(grid[:, 1])
    base_map(axm, arrondissements, "Where they are")
    located = in_paris(stations.join(clusters.rename("cluster"), how="inner"))
    for c in [order[1:-1][0] if k > 2 else None, order[0], order[-1]]:
        if c is None:
            continue
        part = located[located.cluster == c]
        axm.scatter(part.lon, part.lat, s=9, color=colors[c], edgecolors="white", linewidths=0.3, zorder=3)

    header(fig, "1 · Stations sort themselves into neighbourhood types",
           f"K-means (k={k}) on the shape of the hourly occupancy curve of {len(profiles):,} stations, "
           "weekdays of October 2026. The algorithm is given no information about the neighbourhood.")
    save(fig, "1_station_types.png")
    return clusters, names


def fig2_empty_full(df, stations, arrondissements):
    full_days = df[df.full_day]
    per_station = full_days.groupby("station_id")[["is_empty", "is_full"]].mean()
    per_station["balance"] = (per_station.is_empty - per_station.is_full) * 100
    located = in_paris(stations.join(per_station, how="inner"))

    fig = plt.figure(figsize=(15, 6.2))
    grid = fig.add_gridspec(2, 2, width_ratios=[1.6, 1], wspace=0.1, hspace=0.5)
    axm = fig.add_subplot(grid[:, 0])
    base_map(axm, arrondissements, "% of time empty minus % of time full, per station")
    limit = 40
    sc = axm.scatter(located.lon, located.lat, c=located.balance.clip(-limit, limit), cmap=DIVERGING,
                     norm=TwoSlopeNorm(0, -limit, limit), s=12, edgecolors="white", linewidths=0.25, zorder=3)
    bar = fig.colorbar(sc, ax=axm, orientation="horizontal", fraction=0.04, pad=0.02, shrink=0.7)
    bar.set_ticks([-limit, -20, 0, 20, limit], labels=["often full\n(no free dock)", "", "balanced", "", "often empty\n(no bike)"])
    bar.outline.set_visible(False)
    bar.ax.tick_params(colors=INK_2, labelsize=9)

    for row, (column, cmap, label) in enumerate([("is_empty", REDS, "% of stations EMPTY (≤ 1 bike)"),
                                                 ("is_full", BLUES, "% of stations FULL (≤ 1 free dock)")]):
        ax = fig.add_subplot(grid[row, 1])
        heat = full_days.groupby(["dow", "hour"])[column].mean().unstack() * 100
        im = ax.imshow(heat.values, aspect="auto", cmap=cmap, vmin=0)
        ax.set_yticks(range(7), DAYS)
        ax.set_xticks(range(0, 24, 3), [f"{h}h" for h in range(0, 24, 3)])
        ax.grid(False)
        ax.set_title(label)
        for spine in ax.spines.values():
            spine.set_visible(False)
        cb = fig.colorbar(im, ax=ax, fraction=0.035, pad=0.02)
        cb.outline.set_visible(False)
        cb.ax.tick_params(colors=INK_2, labelsize=8)
        cb.set_label("%", color=INK_2)
        peak = heat.stack().idxmax()
        ax.set_title(f"{label}  ·  peak {heat.max().max():.0f}% ({DAYS[peak[0]]} {peak[1]}h)", fontsize=10)

    overall_empty, overall_full = full_days.is_empty.mean() * 100, full_days.is_full.mean() * 100
    header(fig, "2 · Bike presence and absence: where and when riders get stranded",
           f"At any given moment, on average {overall_empty:.0f}% of stations are empty and {overall_full:.0f}% are full. "
           "Complete days 2–30 October 2026, readings every 5 minutes.")
    save(fig, "2_empty_full_map.png")


def fig3_flows(df, stations, arrondissements):
    work = df[df.weekday & df.full_day]
    n_days = work.day.nunique()
    windows = {"Morning · 7–10h": (7, 10), "Evening · 17–20h": (17, 20)}
    flows = {}
    for label, (h0, h1) in windows.items():
        part = work[work.hour.between(h0, h1 - 1)]
        flows[label] = part.groupby("station_id").flow.sum() / n_days

    fig, axes = plt.subplots(1, 2, figsize=(15, 4.9), gridspec_kw={"wspace": 0.04})
    scale = max(np.nanpercentile(np.abs(f), 98) for f in flows.values())
    for ax, (label, flow) in zip(axes, flows.items()):
        base_map(ax, arrondissements)
        located = in_paris(stations.join(flow.rename("flow"), how="inner")).sort_values("flow", key=np.abs)
        size = 4 + 90 * (np.abs(located.flow).clip(upper=scale) / scale)
        color = np.where(located.flow >= 0, BLUE, RED)
        ax.scatter(located.lon, located.lat, s=size, c=color, alpha=0.75, edgecolors="white", linewidths=0.3, zorder=3)
        gained, lost = located.flow[located.flow > 0].sum(), -located.flow[located.flow < 0].sum()
        ax.set_title(label)
        ax.text(0.5, -0.01, f"net gain {gained:,.0f} bikes  ·  net loss {lost:,.0f} bikes  (per day)",
                transform=ax.transAxes, fontsize=9, color=INK_2, va="top", ha="center")

    handles = [Line2D([], [], marker="o", linestyle="", markersize=9, color=BLUE, label="gains bikes (arrivals > departures)"),
               Line2D([], [], marker="o", linestyle="", markersize=9, color=RED, label="loses bikes (departures > arrivals)"),
               Line2D([], [], marker="o", linestyle="", markersize=4, color=INK_2, label=f"larger circle = larger flow (max ≈ {scale:.0f} bikes/day)")]
    fig.legend(handles=handles, loc="lower center", ncol=3, bbox_to_anchor=(0.5, -0.1))
    rebal = df.rebalancing.mean() * 100
    header(fig, "3 · The breathing city: commuter flows",
           f"Net bike balance per station during rush hours, weekday average. Jumps ≥ {REBALANCING_JUMP} bikes in 5 min excluded "
           f"(rebalancing trucks, {rebal:.2f}% of changes).")
    save(fig, "3_commuter_flows.png")


def fig4_rain(df):
    hourly_weather = pd.read_parquet(WEATHER / "weather_hourly.parquet", columns=["date", "rain", "temperature_2m"])
    hourly_weather["hour_ts"] = pd.to_datetime(hourly_weather.date, utc=True).dt.tz_convert(TZ)

    usable = df[df.full_day & df.flow.notna()].copy()
    usable["hour_ts"] = usable.ts.dt.tz_convert("UTC").dt.floor("h").dt.tz_convert(TZ)
    # Activity = bikes taken + returned (absolute net change per station per 5 min), summed per hour
    activity = usable.assign(moves=usable.flow.abs()).groupby("hour_ts").agg(
        moves=("moves", "sum"), snapshots=("ts", "nunique"))
    activity = activity[activity.snapshots >= 10]
    activity["moves"] = activity.moves * 12 / activity.snapshots  # normalise to a full hour
    activity = activity.join(hourly_weather.set_index("hour_ts")[["rain", "temperature_2m"]], how="inner")
    activity["slot"] = list(zip(activity.index.dayofweek < 5, activity.index.hour))
    activity["wet"] = activity.rain >= 0.2

    # Expected activity for that hour-of-week, from dry hours only
    expected = activity[~activity.wet].groupby("slot").moves.median()
    activity["ratio"] = activity.moves / activity.slot.map(expected)
    activity = activity[activity.index.hour.isin(range(7, 23))]  # night hours are too quiet to compare

    bins = [("Dry", activity.rain < 0.2),
            ("Light rain\n0.2–1 mm/h", activity.rain.between(0.2, 1, inclusive="left")),
            ("Heavy rain\n≥ 1 mm/h", activity.rain >= 1)]
    rng = np.random.default_rng(0)
    rows = []
    for label, mask in bins:
        values = activity.ratio[mask].dropna().to_numpy()
        boot = [rng.choice(values, len(values)).mean() for _ in range(2000)] if len(values) else [np.nan]
        rows.append((label, values.mean() - 1, np.percentile(boot, 2.5) - 1, np.percentile(boot, 97.5) - 1, len(values)))

    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(14, 5.4), gridspec_kw={"width_ratios": [1.4, 1], "wspace": 0.22})
    weekday = activity[activity.index.dayofweek < 5]
    for wet, color, label in [(False, BLUE, "dry hours"), (True, RED, "hours with rain ≥ 0.2 mm")]:
        part = weekday[weekday.wet == wet]
        profile = part.groupby(part.index.hour).moves.median()
        if wet:
            ax1.scatter(profile.index, profile.values, s=46, color=color, edgecolors="white", linewidths=1, zorder=4, label=label)
        else:
            ax1.plot(profile.index, profile.values, color=color, linewidth=2.2, marker="o", markersize=5, label=label)
        ax1.scatter(part.index.hour + (0.12 if wet else -0.12), part.moves, s=10, color=color, alpha=0.25, linewidths=0)
    ax1.set_xticks(range(7, 23, 2), [f"{h}h" for h in range(7, 23, 2)])
    ax1.set_ylabel("Bike movements per hour (whole city)")
    ax1.set_title("Weekdays: light dots = single hours, solid dots = median per hour")
    ax1.legend(loc="upper left")
    ax1.yaxis.set_major_formatter(matplotlib.ticker.FuncFormatter(lambda v, _: f"{v:,.0f}"))

    labels = [r[0] for r in rows]
    effects = np.array([r[1] for r in rows]) * 100
    low = effects - np.array([r[2] for r in rows]) * 100
    high = np.array([r[3] for r in rows]) * 100 - effects
    colors = [AXIS, "#f08a8a", RED]
    ax2.bar(labels, effects, color=colors, width=0.55, zorder=2)
    ax2.errorbar(labels, effects, yerr=[low, high], fmt="none", ecolor=INK, capsize=5, linewidth=1.2, zorder=3)
    ax2.axhline(0, color=INK_2, linewidth=0.8)
    for i, (label, effect, lo, hi, n) in enumerate(rows):
        offset = -2.5 if effect < 0 else 1
        ax2.text(i, effect * 100 + (low[i] if effect < 0 else high[i]) * np.sign(effect or 1) + offset * 1.2,
                 f"{effect * 100:+.0f}%\n(n = {n} hours)", ha="center", va="top" if effect < 0 else "bottom", fontsize=9.5, color=INK)
    ax2.set_ylabel("Activity vs. a typical dry hour")
    ax2.yaxis.set_major_formatter(matplotlib.ticker.FuncFormatter(lambda v, _: f"{v:+.0f}%"))
    ax2.set_title("Rain effect (bars = 95% bootstrap CI)")
    ax2.grid(axis="x", visible=False)
    bottom = min(-5, np.nanmin(effects - low) - 12)
    ax2.set_ylim(bottom, max(10, np.nanmax(effects + high) + 8))

    header(fig, "4 · Rain reduces bike use, even at the same time of day",
           "Each hour is compared with the median of dry hours on the same day type (weekday/weekend) and at the same hour, "
           "so the effect does not depend on when it rains. Hours 7–23, October 2026. Few heavy-rain hours: indicative estimate.")
    save(fig, "4_rain_effect.png")
    return rows


def fig5_critical_15(df):
    lead = 3  # 3 snapshots = 15 minutes
    future = df.groupby("station_id")[["bikes", "docks", "ts"]].shift(-lead)
    ok = (future.ts - df.ts).dt.total_seconds().between(14 * 60, 16 * 60)
    data = df.loc[ok, ["bikes", "docks", "hour", "weekday"]].copy()
    data["empty_next"] = future.bikes[ok] <= CRITICAL
    data["full_next"] = future.docks[ok] <= CRITICAL
    rush = data.weekday & (data.hour.isin([7, 8, 9, 17, 18, 19]))
    night = data.hour.isin([0, 1, 2, 3, 4, 5, 6, 22, 23])
    data["band"] = np.select([rush, night], ["Rush hour (weekdays 7–10h, 17–20h)", "Night (22–7h)"], "Rest of the day")

    fig, axes = plt.subplots(1, 2, figsize=(14, 5.6), sharey=True, gridspec_kw={"wspace": 0.08})
    bands = [("Rush hour (weekdays 7–10h, 17–20h)", SERIES[1]), ("Rest of the day", SERIES[0]), ("Night (22–7h)", SERIES[2])]
    for ax, (now, target, title, xlabel) in zip(axes, [
        ("bikes", "empty_next", "Risk of having NO BIKE", "Bikes available now"),
        ("docks", "full_next", "Risk of having NO FREE DOCK", "Free docks now"),
    ]):
        capped = data[now].clip(upper=15)
        for band, color in bands:
            mask = data.band == band
            curve = data[mask].groupby(capped[mask])[target].mean() * 100
            ax.plot(curve.index, curve.values, color=color, linewidth=2.2, marker="o", markersize=4.5, label=band)
        ax.axvspan(-0.5, CRITICAL + 0.5, color="#f6f6f6", zorder=0)
        ax.text(0.6, 4, "already\ncritical", fontsize=8.5, color=INK_2, ha="center")
        ax.set_xlim(-0.5, 15.5)
        ax.set_xticks(range(0, 16), [str(i) if i < 15 else "15+" for i in range(16)])
        ax.set_ylim(0, 100)
        ax.set_xlabel(xlabel)
        ax.set_title(title)
        at2 = data[data[now] == 2][target].mean() * 100
        ax.annotate(f"with 2 {'bikes' if now == 'bikes' else 'free docks'} (all hours):\n"
                    f"{at2:.0f}% chance of being critical in 15 min",
                    xy=(2.1, at2), xytext=(4, 45), fontsize=9, color=INK,
                    arrowprops=dict(arrowstyle="-", color=INK_2, lw=0.8))
    axes[0].set_ylabel("Probability of being critical in 15 minutes")
    axes[0].yaxis.set_major_formatter(matplotlib.ticker.FuncFormatter(lambda v, _: f"{v:.0f}%"))
    axes[0].legend(loc="upper right")

    persist_empty = data[data.bikes <= CRITICAL].empty_next.mean() * 100
    persist_full = data[data.docks <= CRITICAL].full_next.mean() * 100
    header(fig, "5 · The baseline for the model: the current state already predicts a lot",
           f"A station that is empty now is still empty 15 minutes later in {persist_empty:.0f}% of cases, a full one in {persist_full:.0f}%. "
           + "The LightGBM model must beat these curves. " + f"{len(data) / 1e6:.1f}"
           + " million (now, +15 min) pairs.")
    save(fig, "5_critical_in_15min.png")


def main() -> None:
    argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter).parse_args()
    print("Loading snapshots…")
    df = add_flows(load_status())
    stations = load_stations()
    arrondissements = load_arrondissements()
    pois = poi_counts(stations)
    print(f"  {len(df):,} rows, {df.station_id.nunique():,} stations, {df.ts.nunique():,} snapshots")
    fig1_station_types(df, stations, arrondissements, pois)
    fig2_empty_full(df, stations, arrondissements)
    fig3_flows(df, stations, arrondissements)
    fig4_rain(df)
    fig5_critical_15(df)


if __name__ == "__main__":
    main()
