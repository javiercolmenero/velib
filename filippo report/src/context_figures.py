"""Build the vector figures and LaTeX numbers for the Vélib visual report."""

import csv
import json
from math import ceil, cos, radians

import matplotlib

matplotlib.use("Agg")

import matplotlib.pyplot as plt
import numpy as np
from matplotlib.patches import Polygon
from matplotlib.ticker import MultipleLocator, PercentFormatter

from .context_experiment import FAMILIES, OUTPUT, SEGMENTS
from .velib_data import STATIC


INK = "#172b39"
MUTED = "#4f626d"
GRID = "#e2e8eb"
TEAL = "#087a72"
SLATE = "#788c9a"
RUST = "#ac4e25"
PALETTE = ("#6751a3", "#0d706c", "#b94b26", "#144c87", "#939fa5")


def station_map(stats, destination):
    with (OUTPUT / "station_segments.csv").open(encoding="utf-8", newline="") as stream:
        stations = [row for row in csv.DictReader(stream) if row["observed"] == "1"]
    districts = json.loads((STATIC / "arrondissements.geojson").read_text(encoding="utf-8-sig"))
    fig, ax = plt.subplots(figsize=(7.1, 3.52))
    fig.subplots_adjust(left=0, right=0.76, top=0.99, bottom=0.03)
    ax.set_facecolor("#f5f8f8")
    for zone in districts["features"]:
        geometry = zone["geometry"]
        polygons = geometry["coordinates"] if geometry["type"] == "MultiPolygon" else [geometry["coordinates"]]
        for polygon in polygons:
            ax.add_patch(Polygon(polygon[0], facecolor="white", edgecolor="#bfcdd2", linewidth=0.55))
    for segment, color in reversed(list(zip(SEGMENTS, PALETTE))):
        group = [row for row in stations if row["segment"] == segment]
        ax.scatter([float(row["longitude"]) for row in group], [float(row["latitude"]) for row in group],
                   s=8.5, color=color, linewidths=0, alpha=0.88)
    ax.set(xlim=(2.155, 2.55), ylim=(48.735, 48.966), aspect=1 / cos(radians(48.85)),
           xticks=[], yticks=[])
    scale_left, scale_latitude = 2.51, 48.749
    scale_right = scale_left + 2 / (111.195 * cos(radians(scale_latitude)))
    ax.plot([scale_left, scale_right], [scale_latitude, scale_latitude], color=MUTED, linewidth=1)
    ax.text((scale_left + scale_right) / 2, scale_latitude + 0.006, "2 km", ha="center", color=MUTED, fontsize=8)
    for spine in ax.spines.values():
        spine.set_visible(False)

    side = fig.add_axes((0.76, 0.06, 0.24, 0.85))
    side.set_axis_off()
    side.text(0.01, 0.93, "Station surroundings", fontweight="bold", transform=side.transAxes)
    for i, (entry, color) in enumerate(zip(stats, PALETTE)):
        y = 0.76 - 0.145 * i
        side.scatter(0.025, y, s=22, color=color, transform=side.transAxes, clip_on=False)
        side.text(0.11, y + 0.018, entry["name"], transform=side.transAxes, va="center", fontsize=9)
        side.text(0.11, y - 0.052, f"{entry['stations']:,} stations", transform=side.transAxes,
                  va="center", color=MUTED, fontsize=8)
    fig.savefig(destination)
    plt.close(fig)


def paired_bars(ax, data, metric, xmax, step, reference, *, labels=True):
    ax.set_axisbelow(True)
    ax.grid(axis="x", color=GRID, linewidth=0.75)
    ax.axvline(100 * reference, color=RUST, linewidth=1.1, linestyle=(0, (3, 3)))
    for i, family in enumerate(FAMILIES):
        for variant, offset, color in (("A", -0.15, SLATE), ("B", 0.15, TEAL)):
            fit = data[family, variant]
            value = 100 * fit[metric]
            ax.barh(i + offset, value, height=0.24, color=color)
            ax.text(value + xmax * 0.019, i + offset, f"{value:.2f}%", va="center", color=INK, fontsize=8.5)
    ax.set(xlim=(0, xmax), ylim=(2.47, -0.48), yticks=range(len(FAMILIES)),
           yticklabels=FAMILIES if labels else [])
    ax.xaxis.set_major_locator(MultipleLocator(step))
    ax.xaxis.set_major_formatter(PercentFormatter(decimals=0))
    ax.tick_params(length=0, pad=5, labelsize=8, colors=MUTED)
    for spine in ax.spines.values():
        spine.set_visible(False)


def comparison_key(fig, reference):
    for x, label, color in [(0.01, "A  Vélib + weather", SLATE), (0.32, "B  Adds city segment", TEAL)]:
        fig.text(x, 0.035, "■", color=color, fontsize=9)
        fig.text(x + 0.025, 0.035, label, color=INK, fontsize=8.5)
    fig.text(0.65, 0.035, "– –", color=RUST, fontsize=9)
    fig.text(0.70, 0.035, reference, color=INK, fontsize=8.5)


def comparisons(data, summary, references, out):
    fig, (overall, onset) = plt.subplots(1, 2, figsize=(7.1, 2.47), gridspec_kw={"wspace": 0.28})
    fig.subplots_adjust(left=0.19, right=0.99, top=0.83, bottom=0.20)
    paired_bars(overall, data, "overall_ap", 110, 25, summary["test_positives"] / summary["test_rows"])
    paired_bars(onset, data, "onset_ap", ceil(max(row["onset_ap"] for row in data.values()) * 20) * 5 + 6,
                5, summary["onset_positives"] / summary["onset_rows"], labels=False)
    overall.set_title("All station readings", loc="left", fontweight="bold", pad=9)
    onset.set_title("Currently noncritical", loc="left", fontweight="bold", pad=9)
    comparison_key(fig, "Event prevalence")
    fig.savefig(out / "average_precision.pdf")
    plt.close(fig)

    fig, (ax, counts) = plt.subplots(1, 2, figsize=(7.1, 2.24), gridspec_kw={"width_ratios": [3.7, 1.3]})
    fig.subplots_adjust(left=0.19, right=0.99, top=0.80, bottom=0.22, wspace=0.16)
    xmax = ceil(max(row["precision"] for row in data.values()) * 20) * 5 + 6
    paired_bars(ax, data, "precision", xmax, 10, references["nearest_threshold"]["precision"])
    ax.set_title("Alert precision", loc="left", fontweight="bold", pad=8)
    counts.set_axis_off()
    counts.set(ylim=(2.47, -0.48), xlim=(0, 1))
    counts.set_title("Correct alerts", loc="left", fontweight="bold", pad=8, fontsize=10)
    for i, family in enumerate(FAMILIES):
        for variant, offset, color in (("A", -0.15, MUTED), ("B", 0.15, TEAL)):
            counts.text(0.01, i + offset, f"{data[family, variant]['true_positives']:,}",
                        va="center", fontsize=8.5, color=color)
    comparison_key(fig, "Closest-to-threshold rule")
    fig.savefig(out / "alert_precision.pdf")
    plt.close(fig)


def daily_deltas(daily, destination):
    fig, ax = plt.subplots(figsize=(7.1, 1.91))
    fig.subplots_adjust(left=0.09, right=0.98, top=0.90, bottom=0.29)
    ax.axhline(0, color=SLATE, linewidth=0.95)
    scores = [{(fit["family"], fit["variant"]): fit["onset_ap"] for fit in row["models"]} for row in daily]
    days = [row["date"][8:] + " Oct" for row in daily]
    for family, marker, color in zip(FAMILIES, ("o", "s", "^"), ("#36568a", RUST, TEAL)):
        deltas = [100 * (scores_day[family, "B"] - scores_day[family, "A"]) for scores_day in scores]
        ax.plot(days, deltas, marker=marker, markersize=4, color=color, label=family, linewidth=1.5)
    ax.set_ylabel("B − A (pp)", color=MUTED, fontsize=8)
    ax.grid(axis="y", color=GRID, linewidth=0.75)
    ax.tick_params(length=0, pad=5, labelsize=8, colors=MUTED)
    for spine in ax.spines.values():
        spine.set_visible(False)
    handles, labels = ax.get_legend_handles_labels()
    fig.legend(handles, labels, frameon=False, loc="lower center", bbox_to_anchor=(0.53, -0.015), ncol=3, fontsize=8.5)
    fig.savefig(destination)
    plt.close(fig)


def main():
    plt.rcParams.update({"font.size": 10.1, "text.color": INK, "axes.labelcolor": MUTED,
                         "pdf.fonttype": 42, "font.family": "DejaVu Sans"})
    stats = json.loads((OUTPUT / "metrics.json").read_text(encoding="utf-8"))
    data = {(row["family"], row["variant"]): row for row in stats["models"]}
    counts = stats["data"]
    out = OUTPUT / "figures"
    out.mkdir(exist_ok=True)
    station_map(stats["segments"], out / "station_segments.pdf")
    comparisons(data, counts, stats["references"], out)
    daily_deltas(stats["daily"], out / "daily_deltas.pdf")

    a, b = [data["LightGBM", variant] for variant in ("A", "B")]
    numbers = {
        "StationCount": f"{counts['stations']:,}", "TrainCount": f"{counts['train_rows']:,}",
        "TestCount": f"{counts['test_rows']:,}", "TestMillions": f"{counts['test_rows'] / 1e6:.2f}",
        "OnsetCount": f"{counts['onset_positives']:,}", "OnsetRows": f"{counts['onset_rows']:,}",
        "OnsetRate": f"{100 * counts['onset_positives'] / counts['onset_rows']:.2f}",
        "PersistentShare": f"{100 * counts['persisting_positives'] / counts['test_positives']:.1f}",
        "TestRate": f"{100 * counts['test_positives'] / counts['test_rows']:.1f}",
        "LgbmOnsetA": f"{100 * a['onset_ap']:.2f}", "LgbmOnsetB": f"{100 * b['onset_ap']:.2f}",
        "LgbmAlertA": f"{100 * a['precision']:.2f}", "LgbmAlertB": f"{100 * b['precision']:.2f}",
        "LgbmExtraHits": f"{b['true_positives'] - a['true_positives']:+,}",
        "AlertCount": f"{b['alerts']:,}", "LgbmRecall": f"{100 * b['recall']:.1f}",
    }
    (OUTPUT / "numbers.tex").write_text(
        "".join(fr"\newcommand{{\{name}}}{{{value}}}" + "\n" for name, value in numbers.items()), encoding="utf-8",
    )


if __name__ == "__main__":
    main()
