"""E2, E4, E6 -- the experiments the proposal lists as still open.

    python bench/experiments.py e2 --out results/e2.json
    python bench/experiments.py e4 --out results/e4.json
    python bench/experiments.py e6 --out results/e6.json

E2  Is the proved margin the real boundary?  Sweep the real drift past the
    declared budget at four lease lengths and compare every cell against the
    drift at which 2*d*L/(1+d) = m stops being enough.
E4  Can the design be made to fail?  Declare the delay spread 5x too small.
E6  What does certification cost at failover, in heartbeats?
"""

from __future__ import annotations

import argparse
import json
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from sim.raftsim import Config, simulate  # noqa: E402

ONEWAY = 0.001
JITTER = 0.0004


def boundary(lease: float, declared: float, et: float = 0.5,
             rd: float = ONEWAY, u: float = 3.0 * ONEWAY) -> tuple[float, float]:
    """lease_mono's subtraction m, and the drift at which it stops being enough.

    A stale read needs the successor's commit to land before the old leader's
    lease runs out.  The successor waits ``max(et, lease)`` in its own clock,
    the old leader serves for ``lease - m`` in its own, and the reply leg ``rd``
    is spent before the promise starts, so

        (lease - m)(1 + d) + rd > max(et, lease)(1 - d)

    is the failure condition; solving it for d gives the second return value.
    """
    m = lease * 2.0 * declared / (1.0 + declared) + u
    a, b = lease - m, max(et, lease)
    return m, max(0.0, (b - a - rd) / (a + b))


def e2(seeds: int) -> list[dict]:
    declared = 2000e-6
    drifts = [0, 1000e-6, 2000e-6, 3000e-6, 4000e-6, 5000e-6, 6000e-6, 8000e-6,
              10000e-6, 14000e-6, 17000e-6, 20000e-6]
    rows = []
    for lease in (0.25, 0.5, 1.0, 2.0):
        m, dstar = boundary(lease, declared)
        for drift in drifts:
            # A fast write stream so the successor can commit inside the window
            # the old leader is still wrong about; 0.5 s of client discovery.
            stale = sum(
                simulate(Config(protocol="lease_mono", lease=lease, drift=drift,
                                assumed_drift=declared, discovery=0.5, write_rate=2000.0,
                                seed=s))["stale_reads"]
                for s in range(seeds))
            rows.append({
                "lease_s": lease,
                "drift_ppm": 1e6 * drift,
                "predicted_margin_ms": 1e3 * m,
                "predicted_boundary_ppm": 1e6 * dstar,
                "predicted_unsafe": drift > dstar,
                "stale_reads": stale,
                "observed_unsafe": stale > 0,
            })
    return rows


def e4(seeds: int) -> list[dict]:
    """Under-declare the one assumed quantity and see whether safety survives.

    A declaration 5x too small leaves a rate error of 2*(Dtrue-Ddecl)/W
    uncovered, and the margin multiplies whatever it misses by the lease.
    That uncovered term reaches the few-millisecond scale of the margin
    between 8 and 16 s, so the sweep brackets it there.
    """
    true_dvar = 4.0 * JITTER
    span_s = 15.0                        # bound_minrtt anchors half a 30 s window apart
    rows = []
    for lease in (8.0, 16.0, 32.0):
        for mode, dvar in (("declared", true_dvar), ("underdeclared_5x", true_dvar / 5.0)):
            lacks = 2.0 * (true_dvar - dvar) / span_s
            runs = [simulate(Config(protocol="lease_adaptive", lease=lease, drift=2000e-6,
                                    delay_var=dvar, jitter=JITTER, crash_at=40.0,
                                    discovery=0.5, write_rate=2000.0,
                                    duration=100.0, seed=s))
                    for s in range(seeds)]
            rows.append({
                "lease_s": lease,
                "declaration": mode,
                "declared_dvar_ms": 1e3 * dvar,
                "uncovered_ppm": 1e6 * lacks,
                "uncovered_ms": 1e3 * lease * lacks,
                "stale_reads": sum(r["stale_reads"] for r in runs),
                "runs_stale": sum(1 for r in runs if r["stale_reads"]),
                "runs": len(runs),
                "unavailable_pct": sum(r["unavailable_read_rate_pct"] for r in runs) / len(runs),
            })
    return rows


def e6(seeds: int) -> list[dict]:
    rows = []
    for protocol in ("lease_mono", "lease_adaptive"):
        for seed in range(seeds):
            r = simulate(Config(protocol=protocol, crash_at=10.0, duration=20.0, seed=seed))
            rows.append({
                "protocol": protocol,
                "seed": seed,
                "election_at_s": r["election_at_s"],
                "first_serve_after_election_ms": r["first_serve_after_election_ms"],
                "fenced_reads_after_election": r["fenced_reads_after_election"],
                "cert_ppm": r["cert_ppm"],
                "stale_reads": r["stale_reads"],
                "unavailable_pct": r["unavailable_read_rate_pct"],
            })
    return rows


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("which", choices=("e2", "e4", "e6"))
    ap.add_argument("--out", required=True)
    ap.add_argument("--seeds", type=int, default=3)
    args = ap.parse_args()
    rows = {"e2": e2, "e4": e4, "e6": e6}[args.which](args.seeds)
    out = pathlib.Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(rows, indent=2))
    for r in rows:
        print("  ".join(f"{k}={v}" for k, v in r.items() if k != "seed"))
    print(f"{len(rows)} rows -> {out}")


if __name__ == "__main__":
    main()
