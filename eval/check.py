"""Guardrail: a run that claims safety must have no stale reads.

    python eval/check.py results/*.json

Exits non-zero when a claiming protocol returns stale data, when counters do
not add up, or when a result is internally impossible.
"""

from __future__ import annotations

import json
import pathlib
import sys

CLAIMING = {"read_index", "lease_mono", "lease_adaptive"}


def claims(r: dict) -> bool:
    """Does this protocol claim safety *for this configuration*?

    `lease_mono` only claims when its declared budget covers the real drift;
    a run outside the budget is an experiment, not a broken promise.
    """
    protocol = r.get("protocol")
    if protocol in ("read_index", "lease_adaptive"):
        return True
    if protocol == "lease_mono":
        cfg = r.get("config", r)
        return cfg.get("assumed_drift", 0.0) >= abs(cfg.get("drift", 0.0))
    return False


def problems(r: dict) -> list[str]:
    out: list[str] = []
    reads = r.get("reads")
    if reads and r.get("stale_reads", 0) + r.get("rejected_reads", 0) > reads:
        out.append("stale + rejected exceeds total reads")
    if r.get("p99_read_ms", 0.0) < r.get("p50_read_ms", 0.0):
        out.append("p99 below p50")
    if claims(r) and r.get("stale_reads"):
        out.append(f"{r['protocol']} claims safety but returned {r['stale_reads']} stale reads")
    if reads and not r.get("config", {}).get("duration"):
        out.append("missing duration")
    return out


def main() -> None:
    paths = [pathlib.Path(p) for p in sys.argv[1:]]
    if not paths:
        raise SystemExit("usage: python eval/check.py RESULTS...")
    bad = 0
    for path in paths:
        data = json.loads(path.read_text())
        for r in (data if isinstance(data, list) else [data]):
            if "protocol" not in r:
                continue
            found = problems(r)
            status = "FAIL" if found else "PASS"
            print(f"{status} {path.name}: {r.get('cell', '')} {r['protocol']} "
                  f"stale={r.get('stale_reads', 0)} "
                  f"unavail={r.get('unavailable_read_rate_pct', 0.0):.2f}% "
                  f"p99={r.get('p99_read_ms', 0.0):.2f}ms")
            for msg in found:
                print(f"      - {msg}")
            bad += bool(found)
    raise SystemExit(1 if bad else 0)


if __name__ == "__main__":
    main()
