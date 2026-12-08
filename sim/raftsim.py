"""Discrete-event model of Raft read paths under clock skew, drift and steps.

Only the read path is modelled.  Writes are assumed to be replicated correctly
by the quorum substrate, so the model tracks just two things: when a write
committed, and which value a node would return to a read at a given instant.

A read is *stale* when it returns a value older than the newest committed write
at the moment it is served.  A read is *rejected* (unavailable) when the node
it reached cannot prove it is still leader.  Safety means zero stale reads.
"""

from __future__ import annotations

import heapq
import random
from dataclasses import dataclass, asdict
from statistics import mean

from sim import clockest

PROTOCOLS = ("read_index", "lease_wall", "lease_mono", "lease_adaptive")


@dataclass
class Config:
    n: int = 5
    duration: float = 30.0
    seed: int = 0
    protocol: str = "lease_mono"
    heartbeat: float = 0.05
    election_timeout: float = 0.5
    lease: float = 1.0
    oneway: float = 0.001
    jitter: float = 0.0004
    skew: float = 0.0          # static per-node wall offset, uniform in +/- skew
    drift: float = 0.0         # per-node clock rate error, uniform in +/- drift
    assumed_drift: float = 0.0  # drift the protocol is willing to budget for
    delay_var: float = 0.0      # declared bound on one leg's delay spread
    step_at: float = -1.0      # when the leader's wall clock is stepped
    step_size: float = 0.0     # step in seconds, negative = jumps backwards
    crash_at: float = 10.0     # leader is isolated from here on
    discovery: float = 0.05    # readers keep hitting the old leader this long
    read_rate: float = 200.0
    write_rate: float = 20.0
    read_service: float = 0.0002
    warmup: float = 1.0


class Node:
    __slots__ = ("idx", "wall_offset", "drift", "boot", "alive", "value", "lease_until",
                 "last_heard", "leader_belief", "obs")

    def __init__(self, idx: int, wall_offset: float, drift: float, boot: float) -> None:
        self.idx = idx
        self.wall_offset = wall_offset
        self.drift = drift
        self.boot = boot
        self.alive = True
        self.value = 0
        self.lease_until = float("-inf")
        self.last_heard = float("-inf")
        self.leader_belief = False
        self.obs: list[tuple[float, float, float]] = []


class Sim:
    def __init__(self, cfg: Config) -> None:
        self.cfg = cfg
        self.rng = random.Random(cfg.seed)
        self.heap: list[tuple[float, int, str, dict]] = []
        self.seq = 0
        self.t = 0.0
        self.nodes = [
            Node(i, self.rng.uniform(-cfg.skew, cfg.skew),
                 -cfg.drift if i == 0 else cfg.drift,
                 self.rng.uniform(0.0, 1e5))
            for i in range(cfg.n)
        ]
        self.leader = 0
        self.known_leader = 0
        self.nodes[0].leader_belief = True
        self.committed = 0
        self.reads = 0
        self.stale = 0
        self.rejected = 0
        self.latencies: list[float] = []
        self.first_stale: float | None = None
        self.last_stale: float | None = None
        self.election_time: float | None = None
        self.first_write_after_election: float | None = None
        self.first_serve: float | None = None      # first local read served *after* election
        self.cert_ppm: float | None = None         # width of the first post-election certificate
        self.fenced_after_election = 0
        self._schedule(0.0, "heartbeat", {})
        self._schedule(0.0, "read", {})
        self._schedule(0.0, "write", {})
        self._schedule(cfg.crash_at, "crash", {})
        if cfg.step_at >= 0:
            self._schedule(cfg.step_at, "step", {})

    # -- clocks -------------------------------------------------------------
    def clock(self, node: Node, t: float) -> float:
        if self.cfg.protocol == "lease_wall":
            return t * (1.0 + node.drift) + node.wall_offset
        return node.boot + t * (1.0 + node.drift)

    def from_clock(self, node: Node, c: float) -> float:
        if self.cfg.protocol == "lease_wall":
            return (c - node.wall_offset) / (1.0 + node.drift)
        return (c - node.boot) / (1.0 + node.drift)

    # -- event plumbing -----------------------------------------------------
    def _schedule(self, t: float, kind: str, payload: dict) -> None:
        self.seq += 1
        heapq.heappush(self.heap, (t, self.seq, kind, payload))

    def _delay(self) -> float:
        return max(1e-6, self.rng.gauss(self.cfg.oneway, self.cfg.jitter))

    def _has_quorum(self, idx: int) -> bool:
        if idx == 0:
            return self.t < self.cfg.crash_at
        return True

    def _margin(self, acks: list[tuple[float, float, float]]) -> float:
        """Safety subtraction from the lease, in the protocol's own clock."""
        cfg = self.cfg
        if cfg.protocol == "lease_wall":
            return 0.0
        rtt = 3.0 * cfg.oneway
        drift = cfg.lease * (2.0 * cfg.assumed_drift) / (1.0 + cfg.assumed_drift)
        if cfg.protocol == "lease_adaptive":
            # m = L(1 - 1/rho_hi) + u(1+rb): the tight term is *measured*; the
            # only declared quantity is the delay spread, in cfg.delay_var.
            # rho_hi, not rho_lo: a fast follower keeps a shorter promise, and
            # that is the direction that can expose a stale read.
            dvar = cfg.delay_var or 4.0 * cfg.jitter
            window = max(4, int(30.0 / cfg.heartbeat))
            hi = None
            for n in self.nodes[1:]:
                if len(n.obs) >= 2:
                    iv = clockest.bound_minrtt(n.obs[-window:], dvar)
                    hi = iv.hi if hi is None else max(hi, iv.hi)
            if hi is not None and self.cert_ppm is None:
                self.cert_ppm = 1e6 * (hi - 1.0)
            if hi is None:
                # no certificate yet: fall back to the declared budget, or refuse
                if cfg.assumed_drift <= 0.0:
                    return float("inf")
                hi = (1.0 + cfg.assumed_drift) / (1.0 - cfg.assumed_drift)
            if hi <= 0.0:
                return float("inf")
            drift = max(0.0, cfg.lease * (1.0 - 1.0 / hi))
            return rtt * (1.0 + clockest.RB) + drift
        return rtt + drift

    # -- handlers -----------------------------------------------------------
    def _heartbeat(self) -> None:
        if self.t > self.cfg.duration:
            return
        idx = self.leader
        leader = self.nodes[idx]
        if not leader.alive or not leader.leader_belief:
            return
        send_local = self.clock(leader, self.t)
        acks: list[tuple[float, float, float]] = []
        for node in self.nodes:
            if node.idx == idx:
                continue
            if node.idx == 0 and self.t >= self.cfg.crash_at:
                continue  # partitioned: the old leader cannot hear the new one
            arrive = self.t + self._delay()
            heard = self.clock(node, arrive)
            node.last_heard = heard
            node.lease_until = heard + self.cfg.lease
            ack = arrive + self._delay()
            ack_local = self.clock(leader, ack)
            node.obs.append((send_local, heard, ack_local))
            acks.append((ack, heard, ack_local))
        acks.sort()
        needed = self.cfg.n // 2  # acknowledgements besides the leader
        if len(acks) >= needed:
            ack_at, _, _ = acks[needed - 1]
            expiry = self.clock(leader, ack_at) + self.cfg.lease - self._margin(acks)
            leader.lease_until = max(leader.lease_until, expiry)
        self._schedule(self.t + self.cfg.heartbeat, "heartbeat", {})

    def _crash(self) -> None:
        self.nodes[0].alive = False
        for node in self.nodes[1:]:
            when_local = max(node.last_heard + self.cfg.election_timeout, node.lease_until)
            when = max(self.t, self.from_clock(node, when_local))
            self._schedule(when, "election", {"idx": node.idx})

    def _step(self) -> None:
        self.nodes[0].wall_offset += self.cfg.step_size

    def _election(self, idx: int) -> None:
        if self.leader != 0 or self.election_time is not None:
            return
        self.leader = idx
        self.election_time = self.t
        node = self.nodes[idx]
        node.leader_belief = True
        node.value = self.committed  # a winner is assumed to hold every committed write
        # A new leader has heard from nobody since the election: it holds no lease
        # yet and must earn one from a heartbeat round before serving locally.
        node.lease_until = float("-inf")
        self.cert_ppm = None
        self.first_serve = None
        self.fenced_after_election = 0
        for other in self.nodes:  # samples were taken against the old leader's clock
            other.obs.clear()
        self._schedule(self.t + self.cfg.discovery, "discover", {"idx": idx})
        self._schedule(self.t + self.cfg.heartbeat, "heartbeat", {})

    def _discover(self, idx: int) -> None:
        self.known_leader = idx

    def _read(self) -> None:
        if self.t > self.cfg.duration:
            return
        self._schedule(self.t + self.rng.expovariate(self.cfg.read_rate), "read", {})
        if self.t < self.cfg.warmup:
            return
        node = self.nodes[self.known_leader]
        self.reads += 1
        # A partitioned leader still serves the reads that reach it: that is
        # exactly the failure the lease is supposed to prevent.
        if not node.leader_belief:
            self.rejected += 1
            return
        if self.cfg.protocol == "read_index":
            if not self._has_quorum(node.idx):
                self.rejected += 1
                return
            latency = self.cfg.read_service + 2.0 * self.cfg.oneway
        else:
            if self.clock(node, self.t) >= node.lease_until:
                self.rejected += 1
                if self.election_time is not None and node.idx == self.leader:
                    self.fenced_after_election += 1
                return
            latency = self.cfg.read_service
            if self.election_time is not None and self.first_serve is None:
                self.first_serve = self.t
        self.latencies.append(latency)
        if node.value < self.committed:
            self.stale += 1
            if self.first_stale is None:
                self.first_stale = self.t
            self.last_stale = self.t

    def _write(self) -> None:
        if self.t > self.cfg.duration:
            return
        self._schedule(self.t + self.rng.expovariate(self.cfg.write_rate), "write", {})
        if self.t < self.cfg.warmup:
            return
        idx = self.leader
        if not self.nodes[idx].alive or not self.nodes[idx].leader_belief:
            return
        if not self._has_quorum(idx):
            return
        self._schedule(self.t + 2.0 * self.cfg.oneway, "commit", {"idx": idx})

    def _commit(self, idx: int) -> None:
        if idx != self.leader:
            return
        self.committed += 1
        self.nodes[idx].value = self.committed
        if self.first_write_after_election is None and self.election_time is not None:
            self.first_write_after_election = self.t

    # -- main loop ----------------------------------------------------------
    def run(self) -> dict:
        while self.heap and self.heap[0][0] <= self.cfg.duration:
            t, _, kind, payload = heapq.heappop(self.heap)
            self.t = t
            getattr(self, "_" + kind)(**payload)
        return self._result()

    def _result(self) -> dict:
        lat = sorted(self.latencies)
        def pct(p: float) -> float:
            if not lat:
                return 0.0
            return 1000.0 * lat[min(len(lat) - 1, int(p * len(lat)))]
        gap = 0.0
        if self.first_stale is not None and self.first_write_after_election is not None:
            gap = 1000.0 * (self.last_stale - self.first_write_after_election)
        return {
            "protocol": self.cfg.protocol,
            "config": asdict(self.cfg),
            "reads": self.reads,
            "stale_reads": self.stale,
            "rejected_reads": self.rejected,
            "stale_read_rate_pct": 100.0 * self.stale / self.reads if self.reads else 0.0,
            "unavailable_read_rate_pct": 100.0 * self.rejected / self.reads if self.reads else 0.0,
            "p50_read_ms": pct(0.50),
            "p99_read_ms": pct(0.99),
            "committed_writes": self.committed,
            "election_at_s": self.election_time,
            "first_serve_after_election_ms": (
                None if self.first_serve is None or self.election_time is None
                else 1000.0 * (self.first_serve - self.election_time)),
            "fenced_reads_after_election": self.fenced_after_election,
            "cert_ppm": self.cert_ppm,
            "stale_window_ms": gap,
            "safe": self.stale == 0,
        }


def simulate(cfg: Config) -> dict:
    return Sim(cfg).run()


if __name__ == "__main__":
    import json as _json
    print(_json.dumps(simulate(Config()), indent=2))
