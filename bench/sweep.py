"""Sweep the adversarial matrix for every protocol and print a summary.

    python bench/sweep.py --out results/sweep.json

Each cell averages three seeds.  This is the baseline table the swarm improves.
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from sim.raftsim import Config, PROTOCOLS, simulate  # noqa: E402

# (name, overrides): the read path has to survive each of these.
CELLS = [
    ("clean", {}),
    ("skew50ms", {"skew": 0.05}),
    ("drift200ppm", {"drift": 200e-6, "assumed_drift": 200e-6}),
    ("drift2000ppm_underbudgeted", {"drift": 5000e-6, "assumed_drift": 200e-6}),
    ("drift5pct_unbudgeted", {"drift": 0.05}),
    ("drift5pct_budgeted", {"drift": 0.05, "assumed_drift": 0.05}),
    ("step_during_partition", {"step_at": 10.5, "step_size": -0.05}),
    ("slow_net", {"oneway": 0.02, "jitter": 0.005}),
]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--seeds", type=int, default=3)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    rows = []
    for name, overrides in CELLS:
        for protocol in PROTOCOLS:
            runs = []
            for seed in range(args.seeds):
                cfg = Config(protocol=protocol, seed=seed, **overrides)
                runs.append(simulate(cfg))
            rows.append({
                "cell": name,
                "protocol": protocol,
                "drift": overrides.get("drift", 0.0),
                "assumed_drift": overrides.get("assumed_drift", 0.0),
                "stale_reads": sum(r["stale_reads"] for r in runs),
                "unavailable_read_rate_pct": sum(r["unavailable_read_rate_pct"] for r in runs) / len(runs),
                "p99_read_ms": sum(r["p99_read_ms"] for r in runs) / len(runs),
                "safe": all(r["safe"] for r in runs),
            })
    out = pathlib.Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(rows, indent=2))
    for r in rows:
        verdict = "SAFE" if r["safe"] else "STALE"
        print(f"{r['cell']:<24}{r['protocol']:<16}{verdict:<7}"
              f"{r['stale_reads']:>7}{r['unavailable_read_rate_pct']:>9.2f}%"
              f"{r['p99_read_ms']:>9.2f}ms")


if __name__ == "__main__":
    main()
