"""Clock-rate bounds from ordinary heartbeat timestamps.

The estimator assumes no clock model.  It assumes a bound on *delay spread*,
which is a property of the network, is observed on every heartbeat, and only
has to hold inside the sample window W.

Contract
--------
``pairs``  are ``(s_i, a_i, e_i)``: the leader's monotonic stamp when it sent
heartbeat *i*, the follower's monotonic stamp when it received it, and the
leader's monotonic stamp when the reply came back.
``D``      bounds a delay difference between two chosen samples (see each
function).
``rb``     a deliberately loose bound on ``|r|``, 1000 ppm.  It only ever
multiplies ``D``, so its looseness costs almost nothing.

With ``rho = (1 + r_F) / (1 + r_L)``, every pair ``i < j`` obeys

    | (a_j - a_i)/(s_j - s_i) - rho |  <=  (1 + rb) * D / (s_j - s_i)

*Proof.*  ``a_i = (1 + r_F)(t_i + d_i - b_F)`` and ``s_i = (1 + r_L)(t_i - b_L)``,
so ``(a_j - a_i)/(s_j - s_i) = rho * (1 + (d_j - d_i)/(t_j - t_i))`` and
``t_j - t_i = (s_j - s_i)/(1 + r_L)``.  Hence the error is
``(1 + r_F)(d_j - d_i)/(s_j - s_i)``, bounded by ``(1 + rb) D / (s_j - s_i)``.  ∎

Only *differences* appear, so boot epochs (offsets) cancel exactly: a cluster
whose clocks disagree by seconds is estimated as accurately as one that agrees.

Intersecting many pairs keeps the bound valid and tightens it; the half-width
falls as ``1/W``.  Nothing here is statistical: a violated interval means the
delay-spread assumption was violated, not that the estimator was unlucky.
"""

from __future__ import annotations

from dataclasses import dataclass
from math import inf

RB = 1e-3


@dataclass(frozen=True)
class Interval:
    lo: float
    hi: float

    @property
    def half_width(self) -> float:
        return 0.5 * (self.hi - self.lo)

    def contains(self, x: float) -> bool:
        return self.lo <= x <= self.hi


def _pair_interval(pts: list[tuple[float, float, float]], i: int, j: int,
                   D: float, rb: float) -> Interval:
    s0, a0, _ = pts[i]
    s1, a1, _ = pts[j]
    ds = s1 - s0
    if abs(ds) < 1e-9:
        return Interval(-inf, inf)
    g = (a1 - a0) / ds
    h = (1.0 + rb) * D / abs(ds)
    return Interval(g - h, g + h)


def _intersect(pts, anchors, D, rb) -> Interval:
    lo, hi = -inf, inf
    for i in anchors:
        for j in range(len(pts)):
            iv = _pair_interval(pts, i, j, D, rb)
            lo = max(lo, iv.lo)
            hi = min(hi, iv.hi)
    return Interval(lo, hi)


def bound_ends(pairs, D: float, rb: float = RB) -> Interval:
    """``D`` must bound the one-way delay over the whole window: ``d in [0, D]``.

    Valid for every possible clock rate and every offset; needs no minimum
    delay and no synchronised clocks.  Width ~ 2D/W.
    """
    pts = sorted(pairs)
    if len(pts) < 2:
        return Interval(-inf, inf)
    return _intersect(pts, (0, len(pts) - 1), D, rb)


def bound_minrtt(pairs, Dvar: float, rb: float = RB) -> Interval:
    """``Dvar`` must bound the *spread of each leg*, not the delay itself.

    Anchors on the two lowest-RTT samples at least half a window apart, so the
    forward delays differ by at most ``2 Dvar`` (one ``Dvar`` for the forward
    legs, one for the return legs that the RTT filter cannot see through).
    Narrower and faster-converging than ``bound_ends``; the price is that the
    assumption is about jitter rather than about a hard delay ceiling.
    """
    pts = sorted(pairs)
    if len(pts) < 2:
        return Interval(-inf, inf)
    span = 0.5 * (pts[-1][0] - pts[0][0])
    order = sorted(pts, key=lambda p: p[2] - p[0])
    i = order[0]
    j = next((p for p in order if abs(p[0] - i[0]) >= span), pts[-1])
    idx = {id(p): k for k, p in enumerate(pts)}
    return _intersect(pts, (idx[id(i)], idx[id(j)]), 2.0 * Dvar, rb)


def point(pairs, Dvar: float) -> float:
    """The min-RTT slope itself: a point estimate, for reporting only."""
    iv = bound_minrtt(pairs, Dvar)
    return 0.5 * (iv.lo + iv.hi)


def widened(iv: Interval, dt: float, drho_per_s: float) -> Interval:
    """Grow an interval while the leader is isolated and cannot re-measure.

    ``drho_per_s`` bounds how fast the *relative* rate can change.  Crystal
    ageing is ~1 ppm/month; thermal swing is ~0.04 ppm/°C.  0.1 ppm/s is a
    conservative design value, and 10 s of isolation then costs 1 ppm.
    """
    return Interval(iv.lo - dt * drho_per_s, iv.hi + dt * drho_per_s)


# -- self-check -------------------------------------------------------------

if __name__ == "__main__":
    import random
    import statistics

    R = 200e-6
    BOOT = 1e5
    HZ = 20.0

    def make(rng, W, D, dmin=0.0, rate=R):
        rl, rf = rng.uniform(-rate, rate), rng.uniform(-rate, rate)
        bl, bf = rng.uniform(0, BOOT), rng.uniform(0, BOOT)
        rho = (1 + rf) / (1 + rl)
        pts = []
        for k in range(int(W * HZ)):
            t = k / HZ
            d, u = dmin + rng.uniform(0, D), dmin + rng.uniform(0, D)
            pts.append((bl + t * (1 + rl), bf + (t + d) * (1 + rf), bl + (t + d + u) * (1 + rl)))
        return pts, rho

    rng = random.Random(7)

    print("mode      W(s)   median half-width   max |err|   coverage")
    for mode in ("ends", "minrtt"):
        for W in (1.0, 10.0, 100.0):
            D = 1e-3 if mode == "ends" else 5e-5
            hw, err, ok = [], [], 0
            for _ in range(300):
                pts, rho = make(rng, W, D, dmin=0.0 if mode == "ends" else 5e-4)
                iv = bound_ends(pts, D) if mode == "ends" else bound_minrtt(pts, D)
                ok += iv.contains(rho)
                hw.append(iv.half_width)
                err.append(abs(0.5 * (iv.lo + iv.hi) - rho))
            print(f"{mode:8s} {W:5.0f}   {1e6*statistics.median(hw):11.1f} ppm  "
                  f"{1e6*max(err):8.1f} ppm   {100*ok/300:5.1f}%")
            assert ok == 300, f"{mode} W={W} lost coverage"

    # A violated delay bound is the only way the interval can miss.
    missed = 0
    for _ in range(300):
        pts, rho = make(rng, 10.0, 5e-3)          # true spread is 5 ms ...
        missed += not bound_ends(pts, 1e-3).contains(rho)   # ... declared as 1 ms
    print(f"\nviolated delay bound: {missed}/300 intervals missed the truth")
    assert missed > 0

    # Isolation: how much margin does 10 s of unmeasured drift cost?
    iv = bound_minrtt(make(rng, 10.0, 5e-5, dmin=5e-4)[0], 5e-5)
    for dt in (1.0, 10.0, 60.0):
        print(f"isolated {dt:4.0f}s -> +{1e6*(widened(iv, dt, 1e-7).half_width - iv.half_width):.2f} ppm")
    print("\ncontract holds")
