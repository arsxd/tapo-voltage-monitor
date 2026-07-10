"""Offline analysis of the voltage log.

Prints per-plug min/max/average voltage, lists every out-of-norm moment,
and renders a voltage-over-time chart to voltage_plot.png.
"""

import csv
from datetime import datetime
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.dates as mdates
import matplotlib.pyplot as plt

from common import load_config

CFG = load_config()
LOG_FILE = CFG["log_path"]
PLOT_FILE = Path(__file__).parent / "voltage_plot.png"
V_LO, V_HI = CFG["voltage_norm"]

SURFACE, INK, INK_2 = "#fcfcfb", "#0b0b0b", "#52514e"
MUTED, GRID, BASELINE = "#898781", "#e1e0d9", "#c3c2b7"
BAND, CRITICAL = "#f0efec", "#d03b3b"
COLORS = ["#2a78d6", "#1baf7a", "#eda100", "#4a3aa7", "#e34948"]


def load():
    data, excursions = {}, []
    with open(LOG_FILE, newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            if not row.get("voltage_V"):
                continue  # power-only firmware: nothing to analyze
            # naive local time: matplotlib would otherwise re-render aware
            # timestamps in UTC and shift the axis
            ts = datetime.fromisoformat(row["timestamp"]).replace(tzinfo=None)
            v = float(row["voltage_V"])
            plug = row["plug_name"]
            data.setdefault(plug, ([], []))
            data[plug][0].append(ts)
            data[plug][1].append(v)
            if not V_LO <= v <= V_HI:
                excursions.append((ts, plug, v))
    return data, excursions


def report(data, excursions):
    print(f"File: {LOG_FILE}")
    for plug, (times, volts) in data.items():
        n = len(volts)
        print(f"\n=== {plug} ===")
        print(f"  samples : {n}")
        print(f"  period  : {times[0]:%Y-%m-%d %H:%M} - {times[-1]:%Y-%m-%d %H:%M}")
        print(f"  min     : {min(volts):.1f} V")
        print(f"  max     : {max(volts):.1f} V")
        print(f"  average : {sum(volts) / n:.1f} V")

    print(f"\n=== Excursions outside {V_LO:.0f}-{V_HI:.0f} V ===")
    if not excursions:
        print("  none recorded")
    else:
        for ts, plug, v in sorted(excursions):
            tag = "BELOW" if v < V_LO else "ABOVE"
            print(f"  {ts.isoformat()}  {plug:12s} {v:6.1f} V  ({tag} norm)")


def plot(data, excursions):
    plt.rcParams.update({
        "font.family": ["Segoe UI", "DejaVu Sans", "sans-serif"],
        "axes.unicode_minus": False,
    })
    fig, ax = plt.subplots(figsize=(11, 5.5), dpi=150)
    fig.patch.set_facecolor(SURFACE)
    ax.set_facecolor(SURFACE)

    ax.axhspan(V_LO, V_HI, color=BAND, zorder=0)
    for edge in (V_LO, V_HI):
        ax.axhline(edge, color=BASELINE, lw=0.8, ls=(0, (4, 4)), zorder=1)

    all_v = []
    for i, (plug, (times, volts)) in enumerate(data.items()):
        color = COLORS[i % len(COLORS)]
        ax.plot(times, volts, color=color, lw=1.4, label=plug, zorder=3)
        ax.annotate(plug, (times[-1], volts[-1]), xytext=(6, 0),
                    textcoords="offset points", va="center",
                    color=INK_2, fontsize=9)
        all_v += volts

    if excursions:
        ax.scatter([e[0] for e in excursions], [e[2] for e in excursions],
                   s=20, color=CRITICAL, zorder=4,
                   label=f"outside {V_LO:.0f}-{V_HI:.0f} V")

    ax.set_ylim(min(all_v) - 2, max(all_v) + 2)

    span_h = (max(t[0][-1] for t in data.values())
              - min(t[0][0] for t in data.values())).total_seconds() / 3600
    fmt = ("%H:%M:%S" if span_h <= 0.5
           else "%H:%M" if span_h <= 24
           else "%d.%m %H:%M")
    ax.xaxis.set_major_formatter(mdates.DateFormatter(fmt))
    ax.xaxis.set_major_locator(mdates.AutoDateLocator(maxticks=9))

    ax.grid(axis="y", color=GRID, lw=0.7)
    ax.tick_params(colors=MUTED, labelsize=9, length=0)
    for side in ("top", "right", "left"):
        ax.spines[side].set_visible(False)
    ax.spines["bottom"].set_color(BASELINE)

    ax.set_title("Mains voltage measured by Tapo smart plugs",
                 color=INK, fontsize=13, loc="left", pad=16)
    ax.text(0, 1.02, f"volts; gray band = normal range {V_LO:.0f}-{V_HI:.0f} V",
            transform=ax.transAxes, color=INK_2, fontsize=9.5)
    leg = ax.legend(loc="upper left", frameon=False, fontsize=9)
    for t in leg.get_texts():
        t.set_color(INK_2)

    fig.tight_layout()
    fig.savefig(PLOT_FILE, facecolor=SURFACE, bbox_inches="tight")
    print(f"\nChart saved: {PLOT_FILE}")


def main():
    if not LOG_FILE.exists():
        raise SystemExit(f"{LOG_FILE} not found - run monitor.py first")
    data, excursions = load()
    if not data:
        raise SystemExit("No voltage data in the log (power-only firmware, "
                         "or the file is empty)")
    report(data, excursions)
    plot(data, excursions)


if __name__ == "__main__":
    main()
