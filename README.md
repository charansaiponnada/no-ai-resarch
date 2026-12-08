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
python bench/run.py --out results/base.json
python bench/sweep.py --out results/sweep.json
python bench/estcheck.py --out results/est.json
python sim/clockest.py            # estimator contract, no simulator
python eval/check.py results/*.json
```

`eval/check.py` exits non-zero if a claiming protocol serves stale data or the
counters are inconsistent. Wire it into the run command so no unsafe run passes.
`bench/estcheck.py` asserts that the measured interval contains the true
relative rate in every cell; `sim/clockest.py` checks the estimator's algebra
against synthetic data and shows what a violated delay bound does.

## Baseline (3 seeds, `python bench/sweep.py`)

Cells show `unavailable% / p99`; a stale read anywhere in the cell fails it.

| cell | read_index | lease_wall | lease_mono | lease_adaptive |
|---|---|---|---|---|
| clean | 3.54% / 2.20ms | 0.16% / 0.20ms | 0.16% / 0.20ms | 0.16% / 0.20ms |
| skew 50ms | 3.54% / 2.20ms | 0.16% / 0.20ms | 0.16% / 0.20ms | 0.16% / 0.20ms |
| drift 200ppm | 3.57% / 2.20ms | 0.16% / 0.20ms | 0.16% / 0.20ms | 0.16% / 0.20ms |
| drift 0.5%, budget 200ppm | 3.55% / 2.20ms | 0.13% / 0.20ms | 0.14% / 0.20ms | 0.18% / 0.20ms |
| drift 5%, no budget | 3.41% / 2.20ms | **STALE 3** | **STALE 3** | 0.13% / 0.20ms |
| drift 5%, budget 5% | 3.41% / 2.20ms | **STALE 3** | 0.13% / 0.20ms | 0.13% / 0.20ms |
| step -50ms in partition | 3.54% / 2.20ms | **STALE 15** | 0.16% / 0.20ms | 0.16% / 0.20ms |
| slow net (20ms oneway) | 3.61% / 40.20ms | 0.10% / 0.20ms | 0.27% / 0.20ms | 0.29% / 0.20ms |

Two readings matter. First, `lease_mono` and `lease_wall` go stale exactly when
the real drift exceeds what was budgeted — 5% here — and nothing in the system
notices. Second, `lease_adaptive` survives that cell with no declared budget at
all, because it measures the rate instead of being told it, and pays 0.13% of
reads for the privilege.

`bench/estcheck.py`: interval coverage 100% in every cell; the interval is about
8× wider than the error it has to cover (median |error| / half-width = 0.12).

The 0.5%-vs-200ppm cell is a deliberate null result: the model's election plus
commit floor is ~2 ms, so a 2 ms lease error is not observable. That is a
resolution limit of this simulator, not evidence that the under-declared budget
is harmless.

## Grounding literature

- LeaseGuard: Raft Leases Done Right — arXiv 2512.15659
- Paxos vs Raft: Have we reached consensus on distributed consensus? — arXiv 2004.05074
- The End of Consensus Research? — arXiv 2610.30114
- Eliminating Servers in State Machine Replication — arXiv 2611.01363
- Moon, Skelly, Towsley, *Estimation and removal of clock skew from network
  delay measurements*, INFOCOM 1999 — the estimator's classical ancestor
- Paxson, *On calibrating measurements of packet transit times*, SIGMETRICS 1998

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

These are deliberate: they make the safety argument auditable and the
experiments fast enough to sweep.
