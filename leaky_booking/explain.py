"""Narrated walk-through of ONE small simulation, in plain English.

The full experiments use 1000 users and 200 seats, which is too much to follow
by eye.  This module runs the *same* engine (``engine.simulate``) on a tiny
show - 8 seats, 10 named customers, R = 2 seats every T = 10 s - and prints
every event as a sentence together with a picture of the seat row and the
queue.  At the end it re-checks the project's core rules on that run.

    python -m leaky_booking.explain                   # leaky bucket (default)
    python -m leaky_booking.explain --policy open_sale
    python -m leaky_booking.explain --policy virtual_queue
    python -m leaky_booking.explain --seed 7          # a different random story

Seat row legend:  #  locked (not released yet)   .  available
                  h  held (customer is paying)   B  booked (paid)
"""
from __future__ import annotations

import argparse
import math
from collections import Counter

from .config import (ArrivalConfig, GatewayConfig, SeatCategory, SimConfig, Theatre, describe,
                     hybrid, leaky_bucket, open_sale, virtual_queue)
from .engine import simulate
from .metrics import consistency_audit
from .models import User

NAMES = ["Asha", "Ben", "Chen", "Divya", "Eli", "Farah", "Gopal", "Hana", "Ivan", "Jaya"]
# (arrival time in s, tickets): a surge of 7 people at the start, 3 latecomers
CROWD = [(0.0, 1), (0.5, 2), (1.0, 1), (1.5, 1), (2.0, 2), (2.5, 1), (3.0, 1),
         (25.0, 1), (32.0, 1), (40.0, 2)]

TINY_HALL = Theatre(movie="Demo show", screen="Mini screen", showtime="now",
                    seats_per_row=8, categories=(SeatCategory("Prime", ("A",), 200.0),),
                    aisles_after=())

SYMBOL = {"LOCKED": "#", "AVAILABLE": ".", "HELD": "h", "BOOKED": "B"}


def demo_config(policy: str = "leaky_bucket", seed: int = 4) -> SimConfig:
    base = SimConfig(
        theatre=TINY_HALL,
        # capacity 3: the bank handles 3 payments at once without slowing down
        gateway=GatewayConfig(capacity=3, success_prob=0.75, mean_latency=6.0, latency_cv=0.6,
                              abandon_prob=0.10),
        arrivals=ArrivalConfig(n_users=len(CROWD), mean_patience=math.inf),
        hold_timeout=15.0, max_retries=1, seed=seed)
    if policy == "leaky_bucket":
        return leaky_bucket(base, release_size=2, release_interval=10.0)
    if policy == "hybrid":
        return hybrid(base, release_size=2, release_interval=10.0, max_concurrent=2)
    if policy == "virtual_queue":
        return virtual_queue(base, gateways=2)
    return open_sale(base)


def demo_users():
    return [User(uid, t, k) for uid, (t, k) in enumerate(CROWD)]


def name(uid) -> str:
    return NAMES[uid] if uid is not None and 0 <= uid < len(NAMES) else str(uid)


class Narrator:
    """Rebuilds seat and queue state from the engine's event log, one event at a time."""

    def __init__(self, seat_ids):
        self.seat_ids = list(seat_ids)
        self.state = {s: "LOCKED" for s in self.seat_ids}
        self.queue = []                      # uids, in queue order
        self.hold_of = {}                    # attempt id -> seats
        self.attempt_of = {}                 # uid -> current attempt id

    def picture(self) -> str:
        row = "".join(SYMBOL[self.state[s]] for s in self.seat_ids)
        q = ", ".join(name(u) for u in self.queue) or "(empty)"
        return f"      seats [{row}]   queue: {q}"

    def _leave_queue(self, uid):
        if uid in self.queue:
            self.queue.remove(uid)

    def say(self, e) -> str:
        k, uid, who = e["event"], e.get("user"), name(e.get("user"))
        if k == "JOIN":
            self.queue.append(uid)
            n = e["tickets"]
            return f"{who} arrives, wants {n} ticket{'s' * (n > 1)}, joins the queue at position {e['position']}"
        if k == "RELEASE":
            for s in e["seats"].split():
                self.state[s] = "AVAILABLE"
            return f"LEAK: the bucket releases {e['n']} seat(s) [{e['seats']}]"
        if k == "HOLD":
            seats = e["seats"].split()
            self.hold_of[e["attempt"]] = seats
            self.attempt_of[uid] = e["attempt"]
            for s in seats:
                self.state[s] = "HELD"
            skipped = self.queue[:self.queue.index(uid)] if uid in self.queue else []
            self._leave_queue(uid)
            why = (f" (skips {', '.join(name(s) for s in skipped)}: not enough seats for their group yet)"
                   if skipped else "")
            return (f"{who} is first in line whose group fits{why} -> seats {e['seats']} HELD, "
                    f"payment #{e['attempt']} of Rs {e['amount']:.0f} starts")
        if k == "PAYMENT_DECLINED":
            for s in self.hold_of.get(e["attempt"], []):
                self.state[s] = "AVAILABLE"
            return f"{who}'s payment #{e['attempt']} is DECLINED by the bank -> seats go back to the pool"
        if k == "HOLD_EXPIRED":
            for s in e["seats"].split():
                self.state[s] = "AVAILABLE"
            why = "closed the payment page" if e["why"] == "abandoned" else "bank too slow"
            return (f"{who}'s hold EXPIRED ({why}) -> seats {e['seats']} go back to the pool, "
                    f"no booking is made")
        if k == "REQUEUE":
            self.queue.append(uid)
            return f"{who} gets one retry and goes to the BACK of the queue (position {e['position']})"
        if k == "LATE_PAYMENT_REFUNDED":
            return f"{who}'s bank approved payment #{e['attempt']} after the hold expired -> REFUNDED, not booked"
        if k == "SOLD_OUT" and uid is None:
            return "SOLD OUT: every seat is booked"
        if k == "BOOKED":
            for s in self.hold_of.get(self.attempt_of.get(uid), []):
                self.state[s] = "BOOKED"
            return f"{who}'s payment succeeded -> BOOKED ({e['reason']})"
        # remaining terminal states: SOLD_OUT, PAYMENT_FAILED, ABANDONED, OVERFLOW, UNSERVED
        self._leave_queue(uid)
        return f"{who} leaves: {k.replace('_', ' ').lower()} ({e.get('reason', '')})"


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description="Narrated small simulation (8 seats, 10 customers)")
    ap.add_argument("--policy", default="leaky_bucket",
                    choices=["leaky_bucket", "hybrid", "virtual_queue", "open_sale"])
    ap.add_argument("--seed", type=int, default=4,
                    help="seed 4 shows every case: decline, retry, hold expiry, late refund, sell-out")
    a = ap.parse_args(argv)

    cfg = demo_config(a.policy, a.seed)
    res = simulate(cfg, demo_users())
    order = sorted(res.inventory.seats, key=lambda s: res.inventory.seats[s].number)
    nar = Narrator(order)

    print(f"\nPolicy : {describe(cfg)}")
    print(f"Show   : {len(order)} seats in one row, Rs 200 each; hold time {cfg.hold_timeout:g} s; "
          f"bank answers in ~{cfg.gateway.mean_latency:g} s, approves {cfg.gateway.success_prob:.0%}")
    print("Crowd  : " + ", ".join(f"{name(i)}({k}) @{t:g}s" for i, (t, k) in enumerate(CROWD)))
    print("Legend : # locked   . available   h held (paying)   B booked\n")
    print(nar.picture())
    for e in res.events:
        print(f"t={e['t']:6.1f}s  {nar.say(e)}")
        print(nar.picture())

    outcome = Counter(u.state.value for u in res.users.values())
    booked = [u for u in res.users.values() if u.state.value == "BOOKED"]
    print("\nOUTCOME")
    print("  " + ", ".join(f"{k.lower()}: {v}" for k, v in sorted(outcome.items())))
    for u in sorted(booked, key=lambda u: u.booked_at):
        print(f"  {name(u.uid):6s} arrived {u.arrival:5.1f}s  booked {u.booked_at:6.1f}s  "
              f"(waited {u.booked_at - u.arrival:5.1f}s)  seats {' '.join(u.seats)}")
    peak = max((row[6] for row in res.timeseries), default=0)
    print(f"  peak payments in progress at once: {peak} (bank capacity {cfg.gateway.capacity})")

    audit = consistency_audit(res)
    print("\nRULE CHECKS ON THIS RUN (all must be 0)")
    for k, v in audit.items():
        print(f"  [{'PASS' if v == 0 else 'FAIL'}] {k.replace('_', ' ')}: {v}")
    if cfg.policy in ("leaky_bucket", "hybrid"):
        gaps = [b[0] - a[0] for a, b in zip(res.releases, res.releases[1:])]
        ok = all(n <= cfg.release_size for _, n in res.releases) and all(g >= cfg.release_interval - 1e-9 for g in gaps)
        print(f"  [{'PASS' if ok else 'FAIL'}] at most R={cfg.release_size} seats per release, "
              f"releases at least T={cfg.release_interval:g}s apart")


if __name__ == "__main__":
    main()
