"""Run one simulator configuration and write a result JSON.

    python bench/run.py --out results/base.json
    python bench/run.py --set protocol=lease_wall --set step_size=-0.05 --out results/x.json
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from sim.raftsim import Config, PROTOCOLS, simulate  # noqa: E402


def build(args) -> Config:
    values = dataclasses.asdict(Config())
    if args.config:
        values.update(json.loads(pathlib.Path(args.config).read_text()))
    types = {f.name: f.type for f in dataclasses.fields(Config)}
    for item in args.set:
        key, _, raw = item.partition("=")
        if key not in types:
            raise SystemExit(f"unknown config key {key!r}")
        values[key] = float(raw) if types[key] is float else int(raw) if types[key] is int else raw
    cfg = Config(**values)
    if cfg.protocol not in PROTOCOLS:
        raise SystemExit(f"protocol must be one of {PROTOCOLS}")
    return cfg


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", help="JSON file of Config fields")
    ap.add_argument("--set", action="append", default=[], metavar="KEY=VALUE")
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    result = simulate(build(args))
    out = pathlib.Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, indent=2))
    print(json.dumps({k: result[k] for k in ("protocol", "stale_reads", "unavailable_read_rate_pct", "p99_read_ms", "safe")}))


if __name__ == "__main__":
    main()
