# Self-Certifying Leases

### A research proposal, in plain language, with the safety proof and the validation plan

**One paragraph.** Fast database reads come from one computer — the leader — answering without asking anyone. To stop a fired leader from answering with old data, systems give it a **lease**: a badge that expires after a fixed time. The badge is timed by a local clock, and every published design simply *assumes* that clock is accurate enough. When the assumption breaks — a virtual machine is paused, the operating system jumps the clock, a host runs 5% fast — the system does not crash. It silently returns stale data. This project replaces the assumption with a check: the leader measures its own clock against the other replicas using messages it already sends, and refuses to answer locally when it can no longer prove it is still the leader. We prove the safety condition, then measure how much speed and availability the proof costs.

---

## 1. The problem, without jargon

Three computers hold the same data. One is the leader: it answers reads immediately, which is why reads are fast. If the leader is cut off from the other two, they elect a new leader. The old one may not know it was fired, and for a few seconds two computers both believe they are in charge. The old one answers with data that is missing the newest writes. That is a **stale read**.

Stale reads are not a performance bug. They break bank balances, inventory counts and access-control decisions. Production systems have shipped this bug more than once.

The standard defence is the **lease**. The leader is told: "you may answer locally for one second, then stop." A new leader waits out the old badge before it starts. One boss at a time — as long as the clocks agree.

## 2. What everyone does today

- **Raft's original design** avoids the problem by asking a majority before every read. Correct, but every read pays a network round trip, and reads fight with writes for the same replicas.
- **LeaseGuard** (MongoDB, SIGMOD 2026) makes the log itself the lease and adds a clever trick so a new leader can serve reads before the old lease expires. Its trick **requires bounded-uncertainty clocks** — the Spanner-style hardware guarantee that a clock is within a known error.
- **A-GREEMENT** (EPFL, 2026) states its assumption out loud: *"Leases assume bounded clock-rate drift, but not synchronized clocks."*

Both are careful. Both set the safety margin once, from a datasheet or a deployment survey, and never check it again. If the real clock is worse than the datasheet — a migrated VM, a suspended laptop, a noisy neighbour — the margin is silently too small. Nothing in the system notices, because nothing is looking.

## 3. The gap

There is no mechanism that lets a leader **verify its own clock assumption** before serving a read, using the messages Raft already exchanges; and there is no measurement of what such verification costs in speed and availability.

External answers exist but do not fit most deployments: TrueTime needs a trusted time service, TEE-based leases need special hardware. Ordinary Raft systems — etcd, Consul, MongoDB, TiDB — have neither. They have heartbeats. Those heartbeats carry timestamps.

## 4. The idea

**Self-certifying lease.** On every heartbeat round the leader already learns something about the other clocks. We use it:

1. **Measure, don't assume.** From the timestamps in ordinary AppendEntries replies, estimate how fast each replica's clock runs relative to the leader's, and how uncertain that estimate is.
2. **Serve only what is proved.** Answer a read locally only while the *whole* uncertainty interval still fits inside the lease. Otherwise stop answering locally and fall back to the majority check — slower, but safe.
3. **Use a stopwatch, not a wall clock.** Lease durations are measured on the monotonic clock, which only counts up. A wall-clock jump (the common real-world failure) then cannot extend a lease. The monotonic clock catches it instantly, with no network.
4. **Let the lease shrink as certainty decays.** While isolated, the leader cannot re-measure. It widens its uncertainty at the known maximum rate and stops serving earlier. Safety survives isolation; the price is paid in availability, not correctness.

The fallback already exists in every Raft system: the quorum read. So the design adds no new message types and no new failure mode.

## 5. The safety proof

We keep it to school algebra. The point is that the proof is short enough to check by hand.

**Assumptions.**

- `t` is true time. Node *i*'s clock reads `C_i(t) = (1 + r_i)·t + o_i`, where `r_i` is a rate error and `o_i` an offset. Every node stays within a known rate bound: `|r_i| ≤ r`.
- The **monotonic** clock reads `M_i(t) = (1 + r_i)·t`. It has no offset and never jumps.
- Lease length `L`, measured on the monotonic clock, identical on every node.
- The leader subtracts a margin `m` before trusting its lease.
- `u` is an upper bound on the delay of a follower's reply reaching the leader.

**Events.** A follower receives a heartbeat at true time `a`. It promises not to vote before its monotonic clock reaches `M_f(a) + L`. In true time that promise expires at

```
T_f = a + L / (1 + r_f)
```

The leader receives that acknowledgement `u` later, at true time `a + u`, and sets its own expiry to `M_L(a+u) + L − m`, i.e.

```
T_L = a + u + (L − m) / (1 + r_L)
```

**Theorem.** If `m ≥ 2rL/(1+r) + u`, then `T_L ≤ T_f` for every follower, so the old leader stops before any new leader can be elected — and therefore before any new write can commit.

**Proof.** We need `T_L ≤ T_f`:

```
a + u + (L − m)/(1 + r_L)  ≤  a + L/(1 + r_f)
```

Cancel `a`, multiply out, and solve for `m`:

```
m  ≥  L − (1 + r_L)·( L/(1 + r_f) − u )
```

The right-hand side is largest when the leader's clock is slow (`r_L = −r`) and the follower's is fast (`r_f = +r`):

```
m  ≥  L − (1 − r)·( L/(1 + r) − u )
   =  L − L(1 − r)/(1 + r) + u(1 − r)
   =  L·[ (1 + r) − (1 − r) ]/(1 + r) + u(1 − r)
   =  2rL/(1 + r) + u(1 − r)
```

Choosing `m = 2rL/(1+r) + u` satisfies this, because `u ≥ u(1−r)` for `r ≥ 0`. A new leader needs votes from a majority, and no follower votes before its promise expires, so the earliest possible election is no earlier than the earliest `T_f`. Its first write needs another round trip, so it commits after `T_f`. Hence no write can commit before `T_L`. ∎

Two consequences worth stating plainly:

- **Offsets do not matter.** `o_i` never appears. A cluster whose clocks disagree by seconds is still safe; only the *rate* matters. This is why "just sync the clocks" is not the fix, and why static skew tests prove nothing.
- **Jumps do not matter either**, because the interval is measured on the monotonic clock. A backward wall-clock step cannot stretch a lease.

**What the theorem does not give you.** It assumes `r` is a true bound. Choosing `r` from a datasheet is exactly the assumption this project refuses to make. So the second half of the work is estimating `r` at runtime and proving the estimate is honest.

**Estimated bound.** From heartbeat timestamps, over a window, fit the slope of `M_f − M_L`; that slope estimates `r_f − r_L`. Let `[r_lo, r_hi]` be an interval that (with measured confidence) contains the true relative rate, and let `r̂ = max(|r_lo|, |r_hi|)`. The theorem still applies with `r̂` in place of `r` — **conditionally** on the interval being correct. During isolation no new samples arrive, so the interval must widen at rate `δ` per second; add `2δ·(t − t_last)` to the margin and the lease self-expires earlier. The coverage of that interval is the one thing that cannot be proved on paper: it is measured in experiment E3.

## 6. Validation plan

The harness is built and committed: `sim/raftsim.py` (four read protocols), `bench/sweep.py` (adversarial matrix), `eval/check.py` (a run with one stale read fails). Every experiment runs at least three seeds and reports a whole matrix row, never a single lucky cell.

| # | Question | Experiment | Pass criterion |
|---|---|---|---|
| E1 | Does the failure exist and is it reproducible? | Wall-clock lease, step −50 ms at t=10.5 s during partition | Stale reads > 0; monotonic lease = 0 |
| E2 | Is the proved bound the real boundary? | Sweep actual drift from 0 to 10× the assumed bound; find the first stale read | First stale appears at the predicted `m = 2rL/(1+r) + u`, within one sweep step |
| E3 | Is the runtime estimate honest? | Compare `[r_lo, r_hi]` against the true simulated rate over 10⁴ rounds | Coverage ≥ 99.9%; false fences < 1% of reads |
| E4 | Can isolation be made safe? | Isolate for 0.1–10 s; with and without uncertainty growth | With growth: 0 stale, fenced reads rise; without: stale reads appear |
| E5 | Do per-node bounds beat one global bound? | Heterogeneous clocks (one bad node) | Equal safety, lower fenced-read rate than the global bound |

**Metrics.** Stale reads (hard zero), fenced-read rate, p50/p99 read latency, detection latency per adversary, and reads recovered versus the read-index baseline.

**Falsification.** If E2 finds stale reads *below* the predicted margin, either the model or the proof is wrong and the theorem must be repaired before anything else. If E3 coverage falls below 99.9%, the self-certifying claim is not usable and the proposal reduces to a measurement study. Both outcomes are publishable; neither is papered over.

## 7. What success looks like

- Zero stale reads across every matrix cell, including steps during partition and 5% drift.
- p99 read latency within a few percent of an unverified lease, because the check runs on messages that already exist.
- A measured frontier: how much availability certification costs, and where the static-bound designs sit on it.
- One negative result stated honestly: a leader that is isolated and drifting has no way to re-measure; it can only shrink its lease. We quantify that window instead of hiding it.

## 8. Why this is not just a benchmark

The mechanism is new: an uncertainty interval bootstrapped from the consensus channel itself, used to gate reads, with monotonic clocks removing the step failure and uncertainty growth removing the isolation hole. The theorem is short enough for a reviewer to verify in ten minutes, and every assumption it makes is either proved or measured — never assumed.

**In one line:** everyone trusts the clock; we make the system check it, and we prove what the check guarantees.

## References

1. A. J. J. Davis, M. Demirbas, L. Deng. *LeaseGuard: Raft Leases Done Right.* arXiv:2512.15659.
2. C. Burgelin et al. *The End of Consensus Research?* arXiv:2610.30114.
3. H. Howard, R. Mortier. *Paxos vs Raft.* arXiv:2004.05074.
4. D. Park et al. *Eliminating Servers in State Machine Replication.* arXiv:2611.01363.
5. *PaxosLease Revisited: A Checked Model of Diskless Distributed Leases.* arXiv:2609.14640.
6. *Characterising the precision of a clock without any external time reference.* arXiv:2609.31832.
