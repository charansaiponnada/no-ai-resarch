"""The two figures in the paper, both drawn from results/*.json.

    python figs/make_figs.py

fig1  the proved margin against the measured boundary  (results/e2.json)
fig2  what each protocol costs across the adversarial matrix  (results/sweep.json)
"""

from __future__ import annotations

import json
import pathlib
import sys

import numpy as np

sys.path.insert(0, str(pathlib.Path(__file__).parent))
from orx_figstyle import (COLUMN, PALETTE, TEXT, figure, save,  # noqa: E402
                          use_style)

ROOT = pathlib.Path(__file__).resolve().parents[1]
ONEWAY, ET = 0.001, 0.5


def boundary(lease: float, declared: float = 2000e-6) -> float:
    """Drift at which lease_mono's margin stops covering the promise."""
    m = lease * 2.0 * declared / (1.0 + declared) + 3.0 * ONEWAY
    a, b = lease - m, max(ET, lease)
    return (b - a - ONEWAY) / (a + b)


def fig_boundary() -> None:
    rows = [r for r in json.loads((ROOT / "results/e2.json").read_text())]
    use_style()
    fig, ax = figure(width=TEXT, ratio=0.52)

    grid = np.geomspace(0.2, 3.0, 200)
    ax.plot(grid, [1e6 * boundary(L) for L in grid], color=PALETTE["black"],
            linewidth=1.0, zorder=3, label="predicted boundary")
    ax.axvline(ET, color=PALETTE["black"], linewidth=0.6, linestyle=(0, (4, 3)),
               zorder=2)
    ax.annotate("election timeout", (ET, 6e2), xytext=(3, 0),
                textcoords="offset points", fontsize=6, color=PALETTE["black"])

    for lease in sorted({r["lease_s"] for r in rows}):
        sub = [r for r in rows if r["lease_s"] == lease and r["drift_ppm"] > 0]
        for r in sub:
            if r["stale_reads"]:
                ax.plot(lease, r["drift_ppm"], "x", color=PALETTE["red"],
                        markersize=5, markeredgewidth=1.3, zorder=4)
            else:
                ax.plot(lease, r["drift_ppm"], "o", color=PALETTE["blue"],
                        markersize=3.6, zorder=4)

    ax.plot([], [], "o", color=PALETTE["blue"], label="0 stale reads")
    ax.plot([], [], "x", color=PALETTE["red"], markersize=5,
            markeredgewidth=1.3, label="stale reads")
    ax.set_xscale("log")
    ax.set_yscale("log")
    ax.set_xticks([0.25, 0.5, 1.0, 2.0])
    ax.set_xticklabels(["0.25", "0.5", "1", "2"])
    ax.set_xlim(0.2, 3.0)
    ax.set_ylim(4e2, 4e5)
    ax.set_xlabel("lease length $L$ (s)")
    ax.set_ylabel("real clock drift $d$ (ppm)")
    ax.legend(loc="lower left", ncol=1)
    save(fig, str(ROOT / "figs/boundary"))


CELLS = [
    ("clean", "clean"),
    ("skew50ms", "skew 50 ms"),
    ("drift200ppm", "drift 200 ppm"),
    ("drift0p5pct_underbudgeted", "drift 0.5%\nbudget 200 ppm"),
    ("drift5pct_unbudgeted", "drift 5%\nno budget"),
    ("drift5pct_budgeted", "drift 5%\nbudgeted"),
    ("step_during_partition", "step $-50$ ms\nmid-partition"),
    ("slow_net", "slow net"),
]
SHORT = {"read_index": "read-index", "lease_wall": "wall lease",
         "lease_mono": "mono lease", "lease_adaptive": "measured (ours)"}


def fig_cost() -> None:
    rows = json.loads((ROOT / "results/sweep.json").read_text())
    by = {(r["cell"], r["protocol"]): r for r in rows}
    use_style()
    fig, ax = figure(width=TEXT, ratio=0.55)

    protocols = ["lease_wall", "lease_mono", "lease_adaptive"]
    width = 0.26
    for k, protocol in enumerate(protocols):
        xs, ys = [], []
        for i, (cell, _) in enumerate(CELLS):
            r = by[(cell, protocol)]
            xs.append(i + (k - 1.0) * width)
            ys.append(r["unavailable_read_rate_pct"])
        ax.bar(xs, ys, width=width * 0.9, color=PALETTE[("orange", "green", "red")[k]],
               label=SHORT[protocol], zorder=3)
        for x, y, (cell, _) in zip(xs, ys, CELLS):
            r = by[(cell, protocol)]
            if r["stale_reads"]:
                ax.annotate(f"{r['stale_reads']} stale", (x, 0.02), rotation=90,
                            ha="center", va="bottom", fontsize=5,
                            color=PALETTE["red"], zorder=5)

    ax.set_xticks(range(len(CELLS)))
    ax.set_xticklabels([label for _, label in CELLS], fontsize=6)
    ax.set_ylabel("reads not served (%)")
    ax.set_ylim(0, 0.75)
    ax.legend(loc="upper left", ncol=3, fontsize=6)
    save(fig, str(ROOT / "figs/cost"))


if __name__ == "__main__":
    fig_boundary()
    fig_cost()
