# no-ai-resarch

Non-ML systems research: **how tight can a Raft leader lease be while still
guaranteeing linearizable reads?**

AI/ML is explicitly out of scope. This is a distributed-systems read-path study
with a discrete-event simulator, measurable metrics and a hard safety guardrail.

## Research question

A Raft leader may serve reads locally only while it holds a lease. Make the
lease too long and a deposed leader can return stale data; make it too short and
reads are rejected while a new leader is elected. Static clock *offset* is
harmless (it cancels out); clock *rate* error and clock *steps* are what break
leases, together with reply-path delay that the leader does not see.

- Primary metric: **p99 read latency** and **unavailable-read rate**, minimized.
- Guardrail: **zero stale reads** in every claimed-safe protocol. A run with one
  stale read is invalid regardless of its latency.

## Simulator

`sim/raftsim.py` models only the read path. Writes are assumed correctly
replicated by the quorum substrate; the model tracks when each write committed
and what value a node would serve. Leader isolation starts at `crash_at`.

Protocols:

| protocol | read path |
|---|---|
| `read_index` | quorum-confirmed read, safe by construction, +1 RTT |
| `lease_wall` | lease on the wall clock, zero safety margin (the bug) |
| `lease_mono` | lease on a monotonic clock, margin = 3 RTT + budgeted drift |
| `lease_adaptive` | monotonic clock, margin from a measured bound on the relative clock rate (`sim/clockest.py`) |

## Run

```bash
python bench/run.py   --out results/base.json        # one configuration
python bench/sweep.py --out results/sweep.json      # Table 1, Figure 2
python bench/estcheck.py --out results/est.json     # Table 3
python bench/experiments.py e2 --out results/e2.json  # Table 2, Figure 1
python bench/experiments.py e4 --out results/e4.json  # Table 4
python bench/experiments.py e6 --out results/e6.json  # Table 5
python sim/clockest.py            # estimator contract, no simulator
python eval/check.py results/*.json
```

`eval/check.py` exits non-zero if a claiming protocol serves stale data, so no
unsafe run passes. `bench/estcheck.py` asserts that the measured interval
contains the true relative rate in every cell; `sim/clockest.py` checks the
estimator's algebra against synthetic data and shows what a violated delay bound
does.

All runs use three seeds; every number in the paper comes from `results/*.json`.

## Baseline (3 seeds, `python bench/sweep.py`)

Cells show `stale reads / unavailable% / p99`; bold marks a safety failure.

| cell | read_index | lease_wall | lease_mono | lease_adaptive |
|---|---|---|---|---|
| clean | 0 / 3.55% / 2.20ms | 0 / 0.16% / 0.20ms | 0 / 0.16% / 0.20ms | 0 / 0.33% / 0.20ms |
| static skew 50ms | 0 / 3.55% / 2.20ms | 0 / 0.16% / 0.20ms | 0 / 0.16% / 0.20ms | 0 / 0.33% / 0.20ms |
| drift 200ppm, budgeted | 0 / 3.56% / 2.20ms | 0 / 0.16% / 0.20ms | 0 / 0.16% / 0.20ms | 0 / 0.16% / 0.20ms |
| drift 0.5%, budget 200ppm | 0 / 3.55% / 2.20ms | 0 / 0.13% / 0.20ms | 0 / 0.14% / 0.20ms | 0 / 0.18% / 0.20ms |
| drift 5%, no budget | 0 / 3.41% / 2.20ms | **3 / 0.00%** / 0.20ms | **3 / 0.00%** / 0.20ms | 0 / 0.26% / 0.20ms |
| drift 5%, budgeted | 0 / 3.41% / 2.20ms | **3 / 0.00%** / 0.20ms | 0 / 0.12% / 0.20ms | 0 / 0.12% / 0.20ms |
| step −50ms mid-partition | 0 / 3.55% / 2.20ms | **15 / 0.00%** / 0.20ms | 0 / 0.16% / 0.20ms | 0 / 0.33% / 0.20ms |
| slow network (20ms leg) | 0 / 3.61% / 40.20ms | 0 / 0.10% / 0.20ms | 0 / 0.27% / 0.20ms | 0 / 0.43% / 0.20ms |

Two readings matter. First, the static designs fail exactly when reality
departs from their declaration — 5% drift, or a clock step during the partition
— and nothing in the system notices. Second, `lease_adaptive` survives the 5%
cell with no declared budget at all, because it measures the rate instead of
being told it, and pays 0.13% of reads for the privilege.

`bench/estcheck.py`: interval coverage 100% in every cell; the interval is about
8× wider than the error it has to cover (median |error| / half-width = 0.12).

E2 (boundary sweep, 48 cells): no cell predicted safe ever goes stale; first
observed stale sits one to two grid steps above the predicted margin (4016 ppm
at L=0.5 s, 2503 ppm at L=2 s). E4 (delay spread under-declared 5×): stale
reads appear at 8 s (11), 16 s (31) and 32 s (66) — the transition the arithmetic
predicts. E6 (failover cost): certification costs exactly one extra heartbeat,
52 ms → 101 ms; the first certificate is ~80k ppm wide against a steady-state
348 ppm.

## Grounding literature

- LeaseGuard: Raft Leases Done Right — arXiv 2512.15659
- A-GREEMENT — quoted directly (bounded drift, not synchronized clocks)
- Paxos vs Raft: Have we reached consensus on distributed consensus? — arXiv 2004.05074
- The End of Consensus Research? — arXiv 2610.30114
- Eliminating Servers in State Machine Replication — arXiv 2611.01363
- PaxosLease Revisited — arXiv:2609.14640
- Characterising the precision of a clock without any external time reference — arXiv:2609.31832
- Moon, Skelly, Towsley, *Estimation and removal of clock skew from network delay measurements*, INFOCOM 1999 — the estimator's classical ancestor
- Paxson, *On calibrating measurements of packet transit times*, SIGMETRICS 1998
- NTP v4, RFC 5905, 2010
- Spanner, Corbett et al., OSDI 2012 — origin of the bounded-uncertainty clock assumption

## Paper

`paper.tex` at the repo root compiles with `latexmk -pdf` to `paper.pdf`
(13 pages). Every number in it comes from `results/*.json`; figures are rebuilt
by `figs/make_figs.py` from `results/e2.json` and `results/sweep.json`.

## Known limits of the model

- No log truncation, no membership changes, no disk faults; replication is an
  oracle that commits.
- One leader crash per run, at a fixed time; no repeated partitions.
- Latency is synthetic; the default jitter is normal, whose tails are unbounded,
  so the estimator's delay-spread declaration (`delay_var`) is an assumption the
  model cannot enforce. This is the residual assumption of the whole design, and
  the reason `sim/clockest.py` includes a case where it is deliberately violated.
- The 2 ms election-plus-commit floor hides lease errors below ~2000 ppm.
- After the crash the surviving nodes all share one drift value, so the new
  leader measures a relative rate of ~1 and its margin collapses; real clusters
  would not be that symmetric. The pre-crash margin is the meaningful one.
- The margin inequality is arithmetic over a two-parameter family, checked
  numerically; a machine-checked model (TLA+ or exhaustive state) of the
  serve/fence decision is planned but not done (§8.4 of the proposal).
- Suspension/pause of a VM is not covered: its monotonic clock loses the paused
  interval, which is a step in offset rather than a rate error.

These are deliberate: they make the safety argument auditable and the
experiments fast enough to sweep.

## Repository

Folder/repo name: `no-ai-resarch`. GitHub: private by default, flip public with
`gh repo edit --visibility public`. No AI/ML anywhere in the subject.
