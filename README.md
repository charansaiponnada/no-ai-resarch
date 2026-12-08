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
| `lease_adaptive` | monotonic clock, margin estimated from observed clock motion |

## Run

```bash
python bench/run.py --out results/base.json
python bench/sweep.py --out results/sweep.json
python eval/check.py results/*.json
```

`eval/check.py` exits non-zero if a claiming protocol serves stale data or the
counters are inconsistent. Wire it into the run command so no unsafe run passes.

## Baseline (3 seeds, `python bench/sweep.py`)

| cell | read_index | lease_wall | lease_mono | lease_adaptive |
|---|---|---|---|---|
| clean | safe, 3.47% unavail, 2.20ms p99 | safe, 0.14% | safe, 0.16% | safe, 0.16% |
| skew 50ms | safe | safe | safe | safe |
| drift 200ppm | safe | safe | safe | safe |
| drift 5% unbudgeted | safe | **stale** | **stale** | safe, 0.30% |
| drift 5% budgeted | safe | **stale** | safe, 0.13% | safe, 0.30% |
| step -50ms during partition | safe | **stale (20 reads)** | safe | safe |
| slow net (20ms oneway) | safe, 40ms | safe | safe | safe |

Current best safety-plus-latency point: `lease_mono` with the drift budget set
correctly — 0.13% unavailable at 0.20ms p99. `lease_wall` is cheaper on the
clean matrix and unsafe exactly where it matters.

## Grounding literature

- LeaseGuard: Raft Leases Done Right — arXiv 2512.15659
- Paxos vs Raft: Have we reached consensus on distributed consensus? — arXiv 2004.05074
- The End of Consensus Research? — arXiv 2610.30114
- Eliminating Servers in State Machine Replication — arXiv 2611.01363

## Known limits of the model

- No log truncation, no membership changes, no disk faults; replication is an
  oracle that commits.
- One leader crash per run, at a fixed time; no repeated partitions.
- Latency is synthetic (normal one-way delay); no real RPC stack.

These are deliberate: they make the safety argument auditable and the
experiments fast enough to sweep.
