"""Configuration objects for the leaky-bucket movie booking system.

All configs are frozen dataclasses so that an experiment can derive variants
safely with ``dataclasses.replace``.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field, replace
from typing import Optional, Tuple


# --------------------------------------------------------------------------
# Theatre / show
# --------------------------------------------------------------------------
@dataclass(frozen=True)
class SeatCategory:
    name: str
    rows: Tuple[str, ...]          # listed best row first
    price: float


@dataclass(frozen=True)
class Theatre:
    movie: str = "Starfall: The Last Orbit"
    screen: str = "Screen 1 (Dolby Atmos)"
    showtime: str = "Fri 20 Nov 2026, 07:00 PM"
    seats_per_row: int = 20
    categories: Tuple[SeatCategory, ...] = (
        SeatCategory("Recliner", ("J", "I"), 400.0),
        SeatCategory("Prime", ("G", "F", "H", "E", "D"), 250.0),
        SeatCategory("Classic", ("C", "B", "A"), 150.0),
    )
    aisles_after: Tuple[int, ...] = (4, 16)   # display only

    @property
    def total_seats(self) -> int:
        return sum(len(c.rows) for c in self.categories) * self.seats_per_row

    @property
    def rows_front_to_back(self) -> Tuple[str, ...]:
        return tuple(sorted({r for c in self.categories for r in c.rows}))


# --------------------------------------------------------------------------
# Payment gateway model
# --------------------------------------------------------------------------
@dataclass(frozen=True)
class GatewayConfig:
    """Stochastic payment gateway.

    * ``capacity``: concurrent payments the gateway handles without degradation.
    * ``success_prob``: probability a payment is approved under normal load.
    * ``mean_latency`` / ``latency_cv``: log-normal time the user + bank take.
    * ``overload_fail_slope``: when load ``rho = active/capacity > 1`` the
      success probability is multiplied by ``max(0.05, 1 - slope*(rho-1))`` and
      latency is multiplied by ``rho`` (simple M/M/c-style congestion).
    * ``abandon_prob``: user closes the payment page -> incomplete payment,
      the hold simply times out.
    """
    capacity: int = 25
    success_prob: float = 0.85
    mean_latency: float = 25.0
    latency_cv: float = 0.5
    overload_fail_slope: float = 0.25
    abandon_prob: float = 0.05


# --------------------------------------------------------------------------
# Demand / arrivals
# --------------------------------------------------------------------------
@dataclass(frozen=True)
class ArrivalConfig:
    n_users: int = 1000
    pattern: str = "flash"           # poisson | flash | waves | trace
    duration: float = 600.0          # seconds over which non-burst users arrive
    burst_fraction: float = 0.7      # flash: share of users in the opening surge
    burst_tau: float = 45.0          # flash/waves: mean of exponential burst offset
    wave_times: Tuple[float, ...] = (0.0, 300.0)
    ticket_dist: Tuple[Tuple[int, float], ...] = ((1, 0.35), (2, 0.45), (3, 0.10), (4, 0.10))
    mean_patience: float = 900.0     # seconds; math.inf = never abandons queue
    trace_path: Optional[str] = None  # pattern == "trace"


# --------------------------------------------------------------------------
# Simulation / policy
# --------------------------------------------------------------------------
POLICIES = ("leaky_bucket", "hybrid", "virtual_queue", "open_sale")
DISCIPLINES = ("fifo", "first_eligible", "fair_eligible", "random")
RELEASE_ORDERS = ("best_first", "front_to_back", "interleaved", "random")


@dataclass(frozen=True)
class SimConfig:
    theatre: Theatre = field(default_factory=Theatre)
    gateway: GatewayConfig = field(default_factory=GatewayConfig)
    arrivals: ArrivalConfig = field(default_factory=ArrivalConfig)

    policy: str = "leaky_bucket"
    # Leaky bucket: release `release_size` seats every `release_interval` s.
    release_size: int = 10
    release_interval: float = 15.0
    release_start: float = 0.0
    release_order: str = "best_first"
    # Optional cap on simultaneous payment attempts (virtual-queue gateways).
    max_concurrent: Optional[int] = None
    # Which waiting user gets the next released seat(s):
    #   fifo           strict queue order (head-of-line blocking for groups)
    #   first_eligible first user in queue order whose request fits
    #   fair_eligible  first_eligible, but once a user has been bypassed
    #                  `max_bypass` times seats are held back for them (no starvation)
    #   random         uncontrolled scramble (open sale)
    discipline: str = "fair_eligible"
    max_bypass: int = 3
    # How long released seats are held for a user while they pay.
    hold_timeout: float = 120.0
    # Bucket (queue) capacity; arrivals beyond it overflow (rejected).
    bucket_capacity: Optional[int] = None
    # Payment retries after a failed / incomplete payment.
    max_retries: int = 1
    retry_position: str = "back"     # back | front
    max_time: float = 6 * 3600.0
    seed: int = 1

    def validate(self) -> "SimConfig":
        """Raise ValueError with a readable message for any invalid setting."""
        def need(cond: bool, msg: str) -> None:
            if not cond:
                raise ValueError(msg)
        need(self.policy in POLICIES, f"policy must be one of {POLICIES}")
        need(self.discipline in DISCIPLINES, f"discipline must be one of {DISCIPLINES}")
        need(self.release_order in RELEASE_ORDERS, f"release_order must be one of {RELEASE_ORDERS}")
        need(self.release_size >= 1, "release_size (R) must be >= 1")
        need(self.release_interval > 0, "release_interval (T) must be > 0")
        need(self.release_start >= 0, "release_start must be >= 0")
        need(self.hold_timeout > 0, "hold_timeout must be > 0")
        need(self.max_concurrent is None or self.max_concurrent >= 1, "max_concurrent / gateways must be >= 1")
        need(self.bucket_capacity is None or self.bucket_capacity >= 1, "bucket_capacity must be >= 1")
        need(self.max_retries >= 0, "max_retries must be >= 0")
        need(self.max_bypass >= 0, "max_bypass must be >= 0")
        need(self.retry_position in ("back", "front"), "retry_position must be 'back' or 'front'")
        need(self.max_time > 0, "max_time must be > 0")
        g = self.gateway
        need(g.capacity >= 1, "gateway capacity must be >= 1")
        need(0.0 <= g.success_prob <= 1.0, "success_prob must be in [0, 1]")
        need(0.0 <= g.abandon_prob <= 1.0, "abandon_prob must be in [0, 1]")
        need(g.mean_latency > 0 and g.latency_cv >= 0, "mean_latency must be > 0 and latency_cv >= 0")
        need(g.overload_fail_slope >= 0, "overload_fail_slope must be >= 0")
        a = self.arrivals
        need(a.n_users >= 0, "n_users must be >= 0")
        need(a.pattern in ("poisson", "flash", "waves", "trace"), "unknown arrival pattern")
        need(a.pattern != "trace" or bool(a.trace_path), "trace pattern needs trace_path")
        need(a.pattern != "waves" or len(a.wave_times) > 0, "waves pattern needs at least one wave time")
        need(a.duration > 0 and a.burst_tau > 0, "duration and burst_tau must be > 0")
        need(0.0 <= a.burst_fraction <= 1.0, "burst_fraction must be in [0, 1]")
        need(a.mean_patience > 0, "mean_patience must be > 0 (use math.inf for no abandonment)")
        need(len(a.ticket_dist) > 0 and all(k >= 1 and p >= 0 for k, p in a.ticket_dist)
             and sum(p for _, p in a.ticket_dist) > 0,
             "ticket_dist needs (tickets>=1, prob>=0) pairs with a positive total")
        need(self.theatre.total_seats >= 1, "theatre must have at least one seat")
        return self


# --------------------------------------------------------------------------
# Policy presets (the three designs we compare)
# --------------------------------------------------------------------------
def leaky_bucket(base: SimConfig, release_size: int = 10, release_interval: float = 15.0,
                 discipline: str = "fair_eligible") -> SimConfig:
    """Sub-theme 3: open-loop release of R seats every T seconds."""
    return replace(base, policy="leaky_bucket", release_size=release_size,
                   release_interval=release_interval, max_concurrent=None,
                   discipline=discipline).validate()


def hybrid(base: SimConfig, release_size: int = 20, release_interval: float = 15.0,
           max_concurrent: int = 20) -> SimConfig:
    """Proposed improvement: leaky-bucket pacing + a cap on concurrent payments.

    The release schedule bounds the *average* rate (and is easy to announce to
    users); the cap bounds the *peak* gateway load when the bank slows down.
    """
    return replace(base, policy="hybrid", release_size=release_size,
                   release_interval=release_interval, max_concurrent=max_concurrent,
                   discipline="fair_eligible").validate()


def virtual_queue(base: SimConfig, gateways: int = 10) -> SimConfig:
    """Sub-theme 1 baseline: all seats open, G payment gateways, FIFO queue."""
    return replace(base, policy="virtual_queue", release_size=base.theatre.total_seats,
                   release_interval=1e9, max_concurrent=gateways,
                   discipline="fair_eligible").validate()


def open_sale(base: SimConfig) -> SimConfig:
    """No traffic control: everything opens at once, whoever grabs a seat first."""
    return replace(base, policy="open_sale", release_size=base.theatre.total_seats,
                   release_interval=1e9, max_concurrent=None,
                   discipline="random").validate()


def describe(cfg: SimConfig) -> str:
    if cfg.policy == "leaky_bucket":
        rate = cfg.release_size / cfg.release_interval * 60
        return f"Leaky bucket R={cfg.release_size}/T={cfg.release_interval:g}s ({rate:.0f} seats/min)"
    if cfg.policy == "hybrid":
        return (f"Hybrid leaky bucket R={cfg.release_size}/T={cfg.release_interval:g}s "
                f"+ cap {cfg.max_concurrent}")
    if cfg.policy == "virtual_queue":
        return f"Virtual queue G={cfg.max_concurrent}"
    return "Open sale (no control)"


INF = math.inf
