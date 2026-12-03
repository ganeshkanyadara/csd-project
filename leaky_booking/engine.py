"""Discrete-event simulator for leaky-bucket (and baseline) movie booking.

Event types
-----------
ARRIVAL       user reaches the booking page and joins the bucket (queue)
RELEASE       leaky-bucket tick: R more seats leak into the AVAILABLE pool
PAY_DONE      payment gateway answers (approved / declined)
HOLD_EXPIRE   the user did not finish paying within ``hold_timeout``
ABANDON       a waiting user's patience runs out
LATE_PAYMENT  a payment approved *after* its hold expired -> refunded

Core rule (common requirement for sub-themes 1-3): seats move to BOOKED only
inside ``SeatInventory.confirm`` which is called solely on an approved payment
whose hold is still live.  Failed / incomplete payments return the seats to the
pool, where they are offered to the next eligible user in queue order.
"""
from __future__ import annotations

import heapq
import itertools
import math
import random
from dataclasses import dataclass
from typing import Dict, List, Optional

from .config import SimConfig
from .inventory import SeatInventory
from .models import PaymentAttempt, User, UserState
from .payment import PaymentGatewayModel

ARRIVAL, RELEASE, PAY_DONE, HOLD_EXPIRE, ABANDON, LATE_PAYMENT = range(6)
# On equal timestamps process completions before releases before arrivals so
# freed seats are reused immediately and a fresh arrival can't jump ahead.
_PRIORITY = {PAY_DONE: 0, HOLD_EXPIRE: 0, LATE_PAYMENT: 0, ABANDON: 1, RELEASE: 2, ARRIVAL: 3}


@dataclass
class SimResult:
    config: SimConfig
    users: Dict[int, User]
    inventory: SeatInventory
    attempts: List[PaymentAttempt]
    events: List[dict]
    timeseries: List[tuple]          # (t, queue, available, held, booked, locked, active_payments)
    releases: List[tuple]            # (t, n_released)
    sold_out_at: Optional[float]
    end_time: float
    idle_seat_seconds: float         # released seats sitting unused
    idle_seat_seconds_with_demand: float  # ... while someone was waiting
    queue_integral: float
    total_overtakes: int
    horizon_hit: bool = False        # True if max_time cut the run short


class BookingSimulator:
    def __init__(self, cfg: SimConfig, users: List[User], log_events: bool = True):
        self.cfg = cfg.validate()
        ids = [u.uid for u in users]
        if len(ids) != len(set(ids)):
            raise ValueError("user ids must be unique")
        if any(u.tickets < 1 or u.arrival < 0 or not u.patience > 0 for u in users):
            raise ValueError("every user needs tickets >= 1, arrival >= 0 and patience > 0")
        self.rng = random.Random(cfg.seed * 1_000_003 + 1)
        self.inv = SeatInventory(cfg.theatre, cfg.release_order, random.Random(cfg.seed + 2))
        self.gw = PaymentGatewayModel(cfg.gateway, random.Random(cfg.seed * 31 + 3))
        self.users: Dict[int, User] = {u.uid: u for u in users}
        self.queue: List[int] = []
        self.heap: list = []
        self._seq = itertools.count()
        self._aid = itertools.count(1)
        self.now = 0.0
        self.active: Dict[int, PaymentAttempt] = {}
        self.attempts: List[PaymentAttempt] = []
        self.events: List[dict] = []
        self.log_events = log_events
        self.timeseries: List[tuple] = []
        self.releases: List[tuple] = []
        self.sold_out_at: Optional[float] = None
        self.idle = 0.0
        self.idle_demand = 0.0
        self.q_integral = 0.0
        self.overtakes = 0
        self.horizon_hit = False
        self._max_tickets = max([k for k, _ in cfg.arrivals.ticket_dist] + [u.tickets for u in users] + [1])

    # ----------------------------------------------------------- utilities
    def _schedule(self, t: float, kind: int, data) -> None:
        heapq.heappush(self.heap, (t, _PRIORITY[kind], next(self._seq), kind, data))

    def _log(self, kind: str, uid=None, **info) -> None:
        if self.log_events:
            self.events.append({"t": round(self.now, 4), "event": kind, "user": uid, **info})

    def _advance(self, t: float) -> None:
        dt = t - self.now
        if dt > 0:
            avail = self.inv.available_count()
            self.idle += avail * dt
            if self.queue:
                self.idle_demand += avail * dt
            self.q_integral += len(self.queue) * dt
        self.now = t

    def _snapshot(self) -> None:
        self.timeseries.append((self.now, len(self.queue), self.inv.available_count(),
                                self.inv.held_count(), self.inv.booked_count(),
                                self.inv.locked_count(), len(self.active)))

    def _finish(self, u: User, state: UserState, reason: str = "") -> None:
        u.state = state
        u.finished_at = self.now
        self._log(state.value, u.uid, reason=reason)

    # ----------------------------------------------------------------- run
    def run(self) -> SimResult:
        for u in self.users.values():
            self._schedule(u.arrival, ARRIVAL, u.uid)
        self._schedule(self.cfg.release_start, RELEASE, None)

        while self.heap:
            t, _, _, kind, data = heapq.heappop(self.heap)
            if t > self.cfg.max_time:
                self.horizon_hit = True
                self._advance(self.cfg.max_time)
                break
            self._advance(t)
            if kind == ARRIVAL:
                self._on_arrival(self.users[data])
            elif kind == RELEASE:
                self._on_release()
            elif kind == PAY_DONE:
                self._on_pay_done(data)
            elif kind == HOLD_EXPIRE:
                self._on_hold_expire(data)
            elif kind == ABANDON:
                self._on_abandon(self.users[data])
            elif kind == LATE_PAYMENT:
                data.late_success_refunded = True
                self._log("LATE_PAYMENT_REFUNDED", data.uid, attempt=data.aid, amount=data.amount)
            self._snapshot()

        # Horizon reached with payments still in flight: abort them cleanly so no
        # seat is left HELD and no user is left PAYING (never confirm them).
        for aid, att in list(self.active.items()):
            att.end, att.result = self.now, "horizon"
            self.inv.cancel_hold(aid, self.now)
            self._finish(self.users[att.uid], UserState.UNSERVED, "horizon reached during payment")
        self.active.clear()
        for uid in list(self.queue):
            self._finish(self.users[uid], UserState.UNSERVED, "horizon reached")
        self.queue.clear()
        for u in self.users.values():          # users who never arrived before horizon
            if u.state is UserState.NOT_ARRIVED:
                u.state = UserState.UNSERVED

        return SimResult(self.cfg, self.users, self.inv, self.attempts, self.events,
                         self.timeseries, self.releases, self.sold_out_at, self.now,
                         self.idle, self.idle_demand, self.q_integral, self.overtakes,
                         self.horizon_hit)

    # -------------------------------------------------------------- events
    def _on_arrival(self, u: User) -> None:
        if self.sold_out_at is not None or u.tickets > self.inv.unbooked_count():
            self._finish(u, UserState.SOLD_OUT, "sold out on arrival")
            return
        cap = self.cfg.bucket_capacity
        if cap is not None and len(self.queue) >= cap:
            self._finish(u, UserState.OVERFLOW, "bucket full")
            return
        u.state = UserState.WAITING
        u.enqueued_at = self.now
        self.queue.append(u.uid)
        self._log("JOIN", u.uid, tickets=u.tickets, position=len(self.queue))
        if math.isfinite(u.patience):
            self._schedule(u.deadline, ABANDON, u.uid)
        self._dispatch()

    def _on_release(self) -> None:
        released = self.inv.release(self.cfg.release_size, self.now)
        if released:
            self.releases.append((self.now, len(released)))
            self._log("RELEASE", None, n=len(released), seats=" ".join(released))
        if self.inv.locked_count() > 0:
            self._schedule(self.now + self.cfg.release_interval, RELEASE, None)
        self._dispatch()

    def _on_abandon(self, u: User) -> None:
        if u.state is UserState.WAITING:
            self.queue.remove(u.uid)
            self._finish(u, UserState.ABANDONED, "patience exhausted")

    def _on_pay_done(self, aid: int) -> None:
        att = self.active.pop(aid, None)
        if att is None:
            return
        u = self.users[att.uid]
        att.end = self.now
        if att.planned_outcome == "success":
            ref = f"SIM-{aid:06d}"
            seats = self.inv.confirm(aid, ref, self.now)
            if seats is None:           # defensive: hold vanished -> refund, never book
                att.result = "timeout"
                att.late_success_refunded = True
                self._handle_failure(u, "hold lost")
            else:
                att.result = "success"
                u.seats = seats
                u.booked_at = self.now
                self._finish(u, UserState.BOOKED, f"seats {' '.join(seats)} ref {ref}")
                if self.inv.unbooked_count() == 0:
                    self._sell_out()
        else:
            att.result = "declined"
            self.inv.cancel_hold(aid, self.now)
            self._log("PAYMENT_DECLINED", u.uid, attempt=aid)
            self._handle_failure(u, "declined")
        self._dispatch()

    def _on_hold_expire(self, aid: int) -> None:
        att = self.active.pop(aid, None)
        if att is None:
            return
        u = self.users[att.uid]
        att.end = self.now
        att.result = "abandoned" if att.planned_outcome == "abandoned" else "timeout"
        freed = self.inv.cancel_hold(aid, self.now)
        self._log("HOLD_EXPIRED", u.uid, attempt=aid, seats=" ".join(freed), why=att.result)
        if att.planned_outcome == "success":   # bank approves after the hold is gone
            self._schedule(att.start + att.planned_latency, LATE_PAYMENT, att)
        self._handle_failure(u, att.result)
        self._dispatch()

    # ------------------------------------------------------------- helpers
    def _handle_failure(self, u: User, why: str) -> None:
        u.failures.append(why)
        if self.sold_out_at is not None or u.tickets > self.inv.unbooked_count():
            self._finish(u, UserState.SOLD_OUT, f"{why}; no seats left")
        elif u.attempts <= self.cfg.max_retries and self.now < u.deadline:
            u.state = UserState.WAITING
            if self.cfg.retry_position == "front":
                self.queue.insert(0, u.uid)
            else:
                self.queue.append(u.uid)
            self._log("REQUEUE", u.uid, why=why, position=len(self.queue))
        else:
            self._finish(u, UserState.PAYMENT_FAILED, why)

    def _sell_out(self) -> None:
        self.sold_out_at = self.now
        self._log("SOLD_OUT", None)
        for uid in self.queue:
            self._finish(self.users[uid], UserState.SOLD_OUT, "show sold out")
        self.queue.clear()

    def _purge_impossible(self) -> None:
        """Remove waiting users whose request can never be met any more."""
        remaining = self.inv.unbooked_count()
        if remaining >= self._max_tickets:
            return
        keep = []
        for uid in self.queue:
            u = self.users[uid]
            if u.tickets > remaining:
                self._finish(u, UserState.SOLD_OUT, "not enough seats left for group")
            else:
                keep.append(uid)
        self.queue = keep

    def _select(self, avail: int) -> Optional[int]:
        d = self.cfg.discipline
        if d == "fifo":
            return 0 if self.users[self.queue[0]].tickets <= avail else None
        if d == "first_eligible":
            for i, uid in enumerate(self.queue):
                if self.users[uid].tickets <= avail:
                    return i
            return None
        if d == "fair_eligible":
            for i, uid in enumerate(self.queue):
                u = self.users[uid]
                if u.tickets <= avail:
                    for j in range(i):          # everyone we jump over is bypassed once more
                        self.users[self.queue[j]].bypassed += 1
                    return i
                if u.bypassed >= self.cfg.max_bypass:
                    return None                 # hold seats back until this user fits
            return None
        eligible = [i for i, uid in enumerate(self.queue) if self.users[uid].tickets <= avail]
        return self.rng.choice(eligible) if eligible else None

    def _dispatch(self) -> None:
        """Offer AVAILABLE seats to waiting users (queue order) and start payments."""
        self._purge_impossible()
        cap = self.cfg.max_concurrent
        while self.queue:
            if cap is not None and len(self.active) >= cap:
                break
            avail = self.inv.available_count()
            if avail == 0:
                break
            idx = self._select(avail)
            if idx is None:
                break
            uid = self.queue.pop(idx)
            u = self.users[uid]
            # fairness bookkeeping: earlier arrivals still waiting when we got served
            ahead = sum(1 for o in self.queue if self.users[o].arrival < u.arrival)
            u.skipped_ahead += ahead
            self.overtakes += ahead

            aid = next(self._aid)
            seats = self.inv.hold(uid, u.tickets, aid, self.now)
            assert seats is not None
            u.state = UserState.PAYING
            u.attempts += 1
            if u.first_offer_at is None:
                u.first_offer_at = self.now
            amount = sum(self.inv.seats[s].price for s in seats)
            latency, outcome = self.gw.attempt(len(self.active) + 1)
            att = PaymentAttempt(aid, uid, seats, amount, self.now, latency, outcome,
                                 len(self.active) + 1)
            self.active[aid] = att
            self.attempts.append(att)
            self._log("HOLD", uid, attempt=aid, seats=" ".join(seats), amount=amount)
            if outcome != "abandoned" and latency <= self.cfg.hold_timeout:
                self._schedule(self.now + latency, PAY_DONE, aid)
            else:
                self._schedule(self.now + self.cfg.hold_timeout, HOLD_EXPIRE, aid)


def simulate(cfg: SimConfig, users: Optional[List[User]] = None, log_events: bool = True) -> SimResult:
    """Convenience wrapper: generate (or copy) users and run one replication."""
    from .arrivals import generate_users
    if users is None:
        users = generate_users(cfg.arrivals, cfg.seed)
    else:   # never mutate caller's objects
        users = [User(u.uid, u.arrival, u.tickets, u.patience) for u in users]
    return BookingSimulator(cfg, users, log_events).run()
