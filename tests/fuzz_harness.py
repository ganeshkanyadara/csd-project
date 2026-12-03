"""Randomised invariant checker for the simulator (property-based "fuzz" testing).

Generates many random configurations - including extreme ones (0 users, tiny
theatres, gateways that always/never approve, zero patience, huge groups) - runs
them and checks invariants that must hold for *every* run.

    python tests/fuzz_harness.py            # 400 random configs
    python tests/fuzz_harness.py 2000       # more
"""
from __future__ import annotations

import math
import os
import random
import sys
from dataclasses import replace

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from leaky_booking.config import (ArrivalConfig, GatewayConfig, SeatCategory, SimConfig,  # noqa: E402
                                  Theatre, hybrid, leaky_bucket, open_sale, virtual_queue)
from leaky_booking.engine import simulate  # noqa: E402
from leaky_booking.metrics import consistency_audit, summarize  # noqa: E402
from leaky_booking.models import TERMINAL, UserState  # noqa: E402

EPS = 1e-6


def random_config(rng: random.Random) -> SimConfig:
    per_row = rng.choice([1, 3, 5, 8, 20])
    if rng.random() < 0.3:
        theatre = Theatre(seats_per_row=per_row, categories=(SeatCategory("Std", ("A", "B"), 100.0),),
                          aisles_after=(2,))
    else:
        theatre = Theatre(seats_per_row=per_row)
    dist = rng.choice([((1, 1.0),), ((1, .35), (2, .45), (3, .1), (4, .1)), ((4, 1.0),),
                       ((2, .5), (6, .5)), ((1, .9), (8, .1))])
    arr = ArrivalConfig(n_users=rng.choice([0, 1, 2, 10, 50, 200, 800]),
                        pattern=rng.choice(["poisson", "flash", "waves"]),
                        duration=rng.choice([1.0, 60.0, 600.0]),
                        burst_fraction=rng.random(), burst_tau=rng.choice([0.5, 10, 60]),
                        ticket_dist=dist,
                        mean_patience=rng.choice([math.inf, 1.0, 60.0, 900.0]))
    gw = GatewayConfig(capacity=rng.choice([1, 5, 25, 1000]),
                       success_prob=rng.choice([0.0, 0.3, 0.85, 1.0]),
                       mean_latency=rng.choice([0.5, 5, 25, 200]),
                       latency_cv=rng.choice([0.01, 0.5, 2.0]),
                       overload_fail_slope=rng.choice([0, 0.25, 2.0]),
                       abandon_prob=rng.choice([0.0, 0.05, 0.5, 1.0]))
    base = SimConfig(theatre=theatre, gateway=gw, arrivals=arr,
                     release_order=rng.choice(["best_first", "front_to_back", "interleaved", "random"]),
                     hold_timeout=rng.choice([1.0, 30.0, 120.0, 1000.0]),
                     bucket_capacity=rng.choice([None, None, 1, 10, 100]),
                     max_retries=rng.choice([0, 1, 3]),
                     retry_position=rng.choice(["back", "front"]),
                     max_bypass=rng.choice([0, 1, 3, 10]),
                     seed=rng.randint(1, 10 ** 6))
    pol = rng.choice(["lb", "lb", "hy", "vq", "os"])
    if pol == "lb":
        return leaky_bucket(base, rng.choice([1, 2, 5, 10, 50, 500]), rng.choice([0.5, 5.0, 15.0, 120.0]),
                            rng.choice(["fifo", "first_eligible", "fair_eligible", "random"]))
    if pol == "hy":
        return hybrid(base, rng.choice([1, 5, 20]), rng.choice([1.0, 15.0]), rng.choice([1, 3, 20]))
    if pol == "vq":
        return virtual_queue(base, rng.choice([1, 2, 10]))
    return open_sale(base)


def check(cfg: SimConfig) -> list:
    res = simulate(cfg)
    errs = []
    inv = res.inventory
    users = list(res.users.values())
    total = cfg.theatre.total_seats
    unbooked_final = inv.unbooked_count()

    # 1. every user ends in a terminal state
    errs += [f"user {u.uid} non-terminal {u.state}" for u in users if u.state not in TERMINAL]
    # 2. consistency audit
    audit = consistency_audit(res)
    errs += [f"audit {k}={v}" for k, v in audit.items() if v]
    # 3. seat conservation & ownership
    booked = [u for u in users if u.state is UserState.BOOKED]
    if sum(u.tickets for u in booked) != inv.booked_count():
        errs.append("booked seat count != sum of booked users' tickets")
    for u in booked:
        for s in u.seats:
            if inv.seats[s].booked_by != u.uid:
                errs.append(f"seat {s} not owned by booker {u.uid}")
    if inv.held_count() != 0:
        errs.append("seats still HELD at end")
    # 4. bookings happen on a successful attempt, within the hold
    by_uid = {}
    for a in res.attempts:
        by_uid.setdefault(a.uid, []).append(a)
    for u in booked:
        ok = [a for a in by_uid.get(u.uid, []) if a.result == "success"]
        if len(ok) != 1:
            errs.append(f"user {u.uid} booked with {len(ok)} successful attempts")
        elif ok[0].end - ok[0].start > cfg.hold_timeout + EPS:
            errs.append(f"user {u.uid} confirmed after hold expiry")
    for a in res.attempts:
        if a.result is None:
            errs.append(f"attempt {a.aid} never resolved")
        if a.result == "success" and a.planned_outcome != "success":
            errs.append(f"attempt {a.aid} success without approval")
    # 5. release schedule
    rel = res.releases
    if any(n > cfg.release_size for _, n in rel):
        errs.append("release larger than R")
    if sum(n for _, n in rel) > total:
        errs.append("released more seats than exist")
    for (t1, _), (t2, _) in zip(rel, rel[1:]):
        if t2 - t1 < cfg.release_interval - EPS:
            errs.append("releases closer than T")
            break
    # 6. concurrency cap
    if cfg.max_concurrent is not None and max((r[6] for r in res.timeseries), default=0) > cfg.max_concurrent:
        errs.append("concurrent payments exceeded cap")
    # 7. time ordering per user
    for u in users:
        if u.first_offer_at is not None and u.first_offer_at < u.arrival - EPS:
            errs.append(f"user {u.uid} offered before arrival")
        if u.booked_at is not None and (u.first_offer_at is None or u.booked_at < u.first_offer_at - EPS):
            errs.append(f"user {u.uid} booked before offer")
        if u.attempts > cfg.max_retries + 1:
            errs.append(f"user {u.uid} exceeded retry limit")
    # 8. never "sold out" while enough seats remained
    for u in users:
        if u.state is UserState.SOLD_OUT and u.tickets <= unbooked_final:
            errs.append(f"user {u.uid} SOLD_OUT but {unbooked_final} seats still unbooked (needs {u.tickets})")
            break
    if res.sold_out_at is not None and inv.booked_count() != total:
        errs.append("sold_out flagged but seats remain")
    # 9. monotone time series
    ts = res.timeseries
    for a, b in zip(ts, ts[1:]):
        if b[0] < a[0] - EPS or b[4] < a[4]:
            errs.append("time series not monotone")
            break
    # 10. overflow only when bucket was full; queue bound
    if cfg.bucket_capacity is None and any(u.state is UserState.OVERFLOW for u in users):
        errs.append("overflow without a bucket capacity")
    # 11. work conservation at the end: nobody left waiting while seats were free
    if any(u.state is UserState.UNSERVED for u in users) and not res.horizon_hit:
        errs.append("UNSERVED users although the horizon was not reached")
    if res.horizon_hit and res.end_time > cfg.max_time + EPS:
        errs.append("simulation ran past max_time")
    # 12. metrics must compute
    try:
        summarize(res)
    except Exception as e:  # noqa: BLE001
        errs.append(f"summarize crashed: {e!r}")
    return errs


def main(n: int = 400, seed: int = 12345) -> int:
    rng = random.Random(seed)
    failures = 0
    for i in range(n):
        cfg = random_config(rng)
        try:
            errs = check(cfg)
        except Exception as e:  # noqa: BLE001
            errs = [f"CRASH {e!r}"]
        if errs:
            failures += 1
            if failures <= 15:
                print(f"[{i}] policy={cfg.policy} disc={cfg.discipline} R={cfg.release_size} "
                      f"T={cfg.release_interval} cap={cfg.max_concurrent} users={cfg.arrivals.n_users} "
                      f"seats={cfg.theatre.total_seats} seed={cfg.seed}\n    " + "\n    ".join(errs[:5]))
    print(f"{n} random configurations, {failures} with invariant violations")
    return failures


if __name__ == "__main__":
    sys.exit(1 if main(int(sys.argv[1]) if len(sys.argv) > 1 else 400) else 0)
