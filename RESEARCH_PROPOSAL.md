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

Both are careful, and both do the same thing: they fix `r` once — from a datasheet, a deployment survey, or a hardware guarantee — and never check it again. LeaseGuard's inherited-lease read *requires* bounded-uncertainty clocks; A-GREEMENT names bounded drift as its assumption and moves on. Neither asks, at runtime, whether the bound still holds. If the real clock is worse than the datasheet — a migrated VM, a suspended laptop, a noisy neighbour — the margin is silently too small, and nothing in the system is looking.

That is the hole this project fills, and it is worth being precise about what is and is not new:

- **Not new:** estimating a clock's rate from message timestamps. That is classical — Paxson (1998), Moon–Skelly–Towsley (1999), and NTP's own filter. A "novel clock-skew estimator" here would be a re-derivation of the 1990s.
- **Not new:** gating local reads on a lease, or using a monotonic clock for it.
- **New:** a *contract* from the estimate to the lease safety condition. Which end of the measured interval is the dangerous one (the upper end, because a fast follower keeps a short promise). Which quantity must be tight (the relative rate) and which may be loose (the absolute rate, because it only multiplies the reply delay, where 1000 ppm costs 10 µs). And what becomes of the proof when the estimate is wrong.
- **New:** the measurement of what verification costs — fenced reads, latency, and the size of the interval actually achieved — which is the number an operator needs before turning it on.

We could not verify the runtime mechanism of every commercial lease implementation from primary sources. The comparison here rests on LeaseGuard and A-GREEMENT, whose text we quote; other systems are treated as the same static-budget class, and that is labelled as an assumption rather than a citation.

## 3. The gap

The literature has clock-rate estimators, and it has lease protocols. What it does not have is a statement of the form *"this lease is safe if and only if this measured interval contains the true rate"* — with the direction of the inequality worked out, the assumptions named, and the cost measured. Three specific things are missing:

1. **No lease design derives its rate bound from the consensus channel at runtime.** The bound is always an input, never an output.
2. **No paper separates what the estimator can prove from what it must assume.** So "we estimate the clock rate" and "the lease is safe" are joined by a confidence interval rather than by an implication.
3. **Nobody has measured what verification costs.** Fenced reads are the price, and without that number an operator cannot decide whether to turn it on.

External answers exist but do not fit most deployments: TrueTime needs a trusted time service, TEE-based leases need special hardware. Ordinary Raft systems — etcd, Consul, MongoDB, TiDB — have neither. They have heartbeats. Those heartbeats carry timestamps.

## 4. The idea

**Self-certifying lease.** On every heartbeat round the leader already learns something about the other clocks. We use it:

1. **Measure, don't assume.** From the timestamps in ordinary AppendEntries replies, estimate how fast each replica's clock runs relative to the leader's, and how uncertain that estimate is.
2. **Serve only what is proved.** Answer a read locally only while the *whole* uncertainty interval still fits inside the lease. Otherwise stop answering locally and fall back to the majority check — slower, but safe.
3. **Use a stopwatch, not a wall clock.** Lease durations are measured on the monotonic clock, which only counts up. A wall-clock jump (the common real-world failure) then cannot extend a lease. The monotonic clock catches it instantly, with no network.
4. **Know what an hour of isolation costs — it is microseconds.** While isolated the leader cannot re-measure. Relative clock rate moves at roughly 0.1 ppm/s (crystal ageing is about 1 ppm/month; thermal swing about 0.04 ppm/°C), so 10 s of isolation widens the bound by 1 ppm — one microsecond on a one-second lease. Even the paranoid fallback, throwing the measurement away and using a 1000 ppm envelope, costs 2 ms. There is no expensive case here, which is itself a result: the "isolation hole" that lease designs worry about is an artefact of assuming the rate can change by an arbitrary amount.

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

**What the theorem does not give you.** It assumes `r` is a true bound. Choosing `r` from a datasheet is exactly the assumption this project refuses to make, so the second half of the work is deriving `r` at runtime. That derivation is where the first draft of this proposal was wrong, and fixing it is the main result below.

### 5.5 Getting the bound from heartbeats — what can and cannot be proved

The theorem needs `r`: one bound on *every* node's rate against true time. Heartbeats cannot give that. A heartbeat carries two stamps — the leader's when it sent, the follower's when it received — and the ratio of two **differences** measures only the *relative* rate

$$\rho = \frac{1+r_F}{1+r_L}.$$

Absolute rate would need true time, which is precisely what the network does not carry. The draft tried to turn a relative interval into an absolute bound by taking `r̂ = max(|r_lo|, |r_hi|)`. **That step is invalid**: no number of relative samples pins down an absolute rate. It is also unnecessary, which is the useful part.

Rewrite the safety condition in `rho` alone. Multiply `T_L ≤ T_F` by `(1+r_L)`, which is positive:

$$m \;\ge\; L\left(1-\frac{1}{\rho}\right) + u\,(1+r_L).$$

`1/rho` falls as `rho` rises, so the right-hand side is largest when `rho` is largest: a *fast* follower keeps a *short* promise, and that is the dangerous direction. So with a measured upper bound `rho_hi ≥ rho` and any declared envelope `|r_L| ≤ r_max`,

$$m \;=\; L\left(1-\frac{1}{\rho_{hi}}\right) + u\,(1+r_{max})$$

is sufficient for every world consistent with the measurement. ∎

This is the point of the whole construction: **the tight term is measured, and the loose term is multiplied by `u`.** A deliberately pessimistic 1000 ppm envelope changes `u(1+r_max)` by 0.1% — 10 µs on a 10 ms reply delay. The estimator never has to be good in absolute terms, only in relative ones.

**What the estimator gives.** For samples `i, j` with send stamps `s` on the leader's monotonic clock and receive stamps `a` on the follower's, the slope

$$g=\frac{a_j-a_i}{s_j-s_i} \qquad\text{obeys}\qquad \left|g-\rho\right| \;\le\; \frac{(1+r_{max})\,\Delta d}{\,s_j-s_i\,},$$

where `Δd` is how much the one-way delay differed between those two samples. Only differences appear, so boot epochs and static offsets cancel exactly. Intersecting this over many pairs keeps the bound valid and tightens it, with width falling as `1/W`.

**The one thing that is assumed.** `Δd` — a bound on how much the delay *varies* inside the window `W`. This replaces "the clock is within 200 ppm for the life of the machine" with "the network's delay spread is under `D` for the next thirty seconds". Three reasons it is the better of the two:

1. **It is observed.** Every heartbeat reports a round trip, so the spread can be watched and re-declared, instead of being believed once at deployment.
2. **It is short-horizon.** It has to hold for the window, not for the life of the machine, and it is re-established by every lease renewal.
3. **Over-declaring it is cheap.** It enters the margin only as `D/W`: 1 ms of declared jitter over a 30 s window costs 33 ppm.

The failure mode is stated rather than hidden. If the true spread exceeds the declared one, the interval becomes overconfident and the proof no longer applies — that is the only way this design can be unsafe. `sim/clockest.py` runs exactly that case: declaring 1 ms while the true spread is 5 ms makes **300 of 300** intervals miss the truth. `bench/estcheck.py` then asserts that it never happens in any simulated cell.

**Measured, not asserted.** Three seeds each, from `bench/estcheck.py`:

| cell | interval contains true rate | median half-width | median error / half-width | margin p90 |
|---|---|---|---|---|
| clean | 100% | 342 ppm | 0.12 | 5.3 ms |
| 5% drift, no declared budget | 100% | 339 ppm | 0.13 | 99.1 ms |
| slow net (20 ms one-way, 5 ms jitter) | 100% | 4254 ppm | 0.13 | 88.4 ms |

The interval is about eight times wider than the error it has to cover. That is the right kind of wrong: a valid bound should be conservative. In the 5% cell the margin is 99 ms of a 1000 ms lease, and the protocol keeps every read safe without ever being told that 5% was possible.

## 6. Validation plan

The harness is built and committed: `sim/raftsim.py` (four read protocols), `bench/sweep.py` (adversarial matrix), `eval/check.py` (a run with one stale read fails). Every experiment runs at least three seeds and reports a whole matrix row, never a single lucky cell.

| # | Question | Experiment | Pass criterion |
|---|---|---|---|
| E1 | Does the failure exist and is it reproducible? | Wall-clock lease, step −50 ms at t=10.5 s during partition | Stale reads > 0; monotonic lease = 0 |
| E2 | Is the proved margin the real boundary? | Sweep actual drift from 0 to 10× the declared budget, and lease length from 10 ms to 10 s | First stale read at the predicted margin, moving in the right direction as `L` grows |
| E3 | Is the runtime interval honest? | `bench/estcheck.py`: containment of the true relative rate, at every heartbeat, in every cell | 100% containment — **and** containment must fail when the delay spread is under-declared 5× |
| E4 | How does this design fail? | Declare `delay_var` at one fifth of the true jitter | Stale reads appear. A design that cannot be made to fail has not been tested |
| E5 | Do per-node bounds beat one global bound? | Heterogeneous clocks, one bad node | Equal safety, lower fenced-read rate |
| E6 | What does a failover cost? | Force an election; count fenced reads until the new leader can certify | Fencing bounded by a stated number of heartbeats |

E3's second half is the load-bearing one. A coverage test that only ever passes is not evidence of anything; the estimator has to be shown *failing* when its assumption is broken, or the pass says nothing.

**Already run** (3 seeds, `python bench/sweep.py`, eight cells). `lease_adaptive` is safe in every cell. The two cells that break the static designs do not break it: with 5% drift and no declared budget it serves 0 stale reads at 0.13% fenced, where `lease_mono` and `lease_wall` both go stale; a −50 ms wall-clock step during partition yields 15 stale reads for `lease_wall` and none for either monotonic protocol. E1, E3 and half of E5 are therefore done; E2, E4 and E6 are next.

**Metrics.** Stale reads (hard zero), fenced-read rate, p50/p99 read latency, interval width and containment, detection latency per adversary, and reads recovered versus the read-index baseline.

**Falsification.** If E2 finds stale reads *below* the predicted margin, the model or the proof is wrong and the theorem must be repaired before anything else — that happened once already, in the direction of the margin (see 5.5), and is the reason the estimator uses the upper end of the interval. If E4 cannot make the design fail, the experiment is not exercising the assumption it claims to test.

## 7. What success looks like

- Zero stale reads across every matrix cell, including steps during partition and 5% drift with no declared budget.
- p99 read latency unchanged, because the check runs on messages that already exist.
- A measured frontier: how many reads certification costs, what interval width it achieves, and where the static-bound designs sit.
- One limit stated plainly instead of hidden: the bound rests on a declared delay *spread*, not on a declared clock. That is the assumption to attack, and E4 attacks it.

## 8. What is actually contributed

Four things, of which two exist and two are planned:

1. **An estimator with a contract, not a confidence interval.** The classical slope estimate (Paxson; Moon–Skelly–Towsley) is repurposed with a deterministic error bound derived from a delay-spread declaration, and only differences of stamps are used so offsets cancel exactly. *Implemented and checked: 100% containment in every cell, interval ~8× wider than the error it covers.*
2. **A safety argument whose tight quantity is measured.** The theorem is reduced to `m = L(1 − 1/rho_hi) + u(1+r_max)`, where the measured term is the relative rate and the loose term is multiplied by the reply delay. This is a repair of the draft's invalid step from a relative interval to an absolute bound. *Proved and numerically checked.*
3. **A protocol and its cost.** Monotonic lease, measured margin, self-fencing when uncertified. *Implemented; costs 0.13% fenced reads at unchanged latency.*
4. **A machine-checked model.** Not done. The margin inequality is arithmetic over a two-parameter family and is currently checked numerically; a TLA+ or exhaustive-state model of the serve/fence decision is the next piece of work, and the claim should not be made without it.

**In one line:** everyone trusts the clock; we make the system check it, and we say exactly what the check buys and what it costs.

## References

1. A. J. J. Davis, M. Demirbas, L. Deng. *LeaseGuard: Raft Leases Done Right.* arXiv:2512.15659.
2. C. Burgelin et al. *The End of Consensus Research?* arXiv:2610.30114.
3. H. Howard, R. Mortier. *Paxos vs Raft.* arXiv:2004.05074.
4. D. Park et al. *Eliminating Servers in State Machine Replication.* arXiv:2611.01363.
5. *PaxosLease Revisited: A Checked Model of Diskless Distributed Leases.* arXiv:2609.14640.
6. *Characterising the precision of a clock without any external time reference.* arXiv:2609.31832.
7. V. Paxson. *On calibrating measurements of packet transit times.* SIGMETRICS 1998.
8. S. B. Moon, P. Skelly, D. Towsley. *Estimation and removal of clock skew from network delay measurements.* INFOCOM 1999.
9. D. Mills et al. *Network Time Protocol v4.* RFC 5905, 2010.
10. J. C. Corbett et al. *Spanner: Google's globally distributed database.* OSDI 2012.

Items 1–6 were read directly. Items 7–9 are the classical estimator literature this work repurposes and are cited as such, not as new results. Item 10 is the origin of the bounded-uncertainty clock assumption that LeaseGuard inherits.
