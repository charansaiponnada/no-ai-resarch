"""Is the measured interval honest inside a running simulator?

    python bench/estcheck.py --out results/est.json

For every heartbeat the estimator produces an interval for the relative rate
``rho = (1+r_F)/(1+r_L)``.  This compares it against the rate the simulator
actually used, for the leader serving at that moment, and reports coverage and
how much wider the interval is than the error it has to cover.

Coverage below 100% means the delay-spread declaration was violated: the
interval is then overconfident, which is the one way this design can be unsafe.
"""

from __future__ import annotations

import argparse
import json
import pathlib
import statistics
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from sim import clockest  # noqa: E402
from sim.raftsim import Config, Sim  # noqa: E402

CELLS = [
    ("clean", {}),
    ("drift5pct", {"drift": 0.05}),
    ("slow_net", {"oneway": 0.02, "jitter": 0.005}),
]


def run(over: dict, seed: int) -> dict:
    cfg = Config(protocol="lease_adaptive", seed=seed, **over)
    sim = Sim(cfg)
    original = sim._margin
    hit: list[bool] = []
    slack: list[float] = []
    width: list[float] = []
    margin: list[float] = []
    window = max(4, int(30.0 / cfg.heartbeat))
    dvar = cfg.delay_var or 4.0 * cfg.jitter

    def measured(acks):
        out = original(acks)
        if len(acks):
            margin.append(out)
        for node in sim.nodes:
            if node.idx != sim.leader and len(node.obs) >= 2:
                iv = clockest.bound_minrtt(node.obs[-window:], dvar)
                truth = (1 + node.drift) / (1 + sim.nodes[sim.leader].drift)
                hit.append(iv.contains(truth))
                width.append(iv.half_width)
                if iv.half_width > 0:
                    slack.append(abs(0.5 * (iv.lo + iv.hi) - truth) / iv.half_width)
        return out

    sim._margin = measured
    sim.run()
    return {"hit": hit, "slack": slack, "width": width, "margin": margin}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--seeds", type=int, default=3)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()

    rows = []
    for cell, over in CELLS:
        hit, slack, width, margin = [], [], [], []
        for seed in range(args.seeds):
            r = run(over, seed)
            hit += r["hit"]
            slack += r["slack"]
            width += r["width"]
            margin += [m for m in r["margin"] if m != float("inf")]
        row = {
            "cell": cell,
            "samples": len(hit),
            "coverage_pct": 100.0 * sum(hit) / len(hit),
            "median_half_width_ppm": 1e6 * statistics.median(width),
            "median_error_over_half_width": statistics.median(slack),
            "median_margin_ms": 1e3 * statistics.median(margin),
            "p90_margin_ms": 1e3 * sorted(margin)[min(len(margin) - 1, int(0.9 * len(margin)))],
        }
        rows.append(row)
        print(f"{cell:10s} coverage {row['coverage_pct']:5.1f}%  "
              f"width {row['median_half_width_ppm']:7.1f} ppm  "
              f"error/width {row['median_error_over_half_width']:.2f}  "
              f"margin p50 {row['median_margin_ms']:6.2f} p90 {row['p90_margin_ms']:7.2f} ms")

    pathlib.Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    pathlib.Path(args.out).write_text(json.dumps(rows, indent=2))
    assert all(r["coverage_pct"] == 100.0 for r in rows), "interval missed the true rate"


if __name__ == "__main__":
    main()
