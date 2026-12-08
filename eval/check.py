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


def problems(r: dict) -> list[str]:
    out: list[str] = []
    if r["stale_reads"] + r["rejected_reads"] > r["reads"]:
        out.append("stale + rejected exceeds total reads")
    if r["p99_read_ms"] < r["p50_read_ms"]:
        out.append("p99 below p50")
    if r["protocol"] in CLAIMING and r["stale_reads"]:
        out.append(f"{r['protocol']} claims safety but returned {r['stale_reads']} stale reads")
    if r["reads"] and not r["config"].get("duration"):
        out.append("missing duration")
    return out


def main() -> None:
    paths = [pathlib.Path(p) for p in sys.argv[1:]]
    if not paths:
        raise SystemExit("usage: python eval/check.py RESULTS...")
    bad = 0
    for path in paths:
        r = json.loads(path.read_text())
        found = problems(r)
        status = "FAIL" if found else "PASS"
        print(f"{status} {path.name}: {r['protocol']} stale={r['stale_reads']} "
              f"unavail={r['unavailable_read_rate_pct']:.2f}% p99={r['p99_read_ms']:.2f}ms")
        for msg in found:
            print(f"      - {msg}")
        bad += bool(found)
    raise SystemExit(1 if bad else 0)


if __name__ == "__main__":
    main()
