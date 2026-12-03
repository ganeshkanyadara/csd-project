"""Performance, efficiency, fairness and consistency metrics for a SimResult."""
from __future__ import annotations

import csv
import math
from collections import Counter
from typing import Dict, List

import numpy as np

from .engine import SimResult
from .models import UserState


def _stats(prefix: str, xs: List[float]) -> Dict[str, float]:
    if not xs:
        return {f"{prefix}_mean": float("nan"), f"{prefix}_median": float("nan"),
                f"{prefix}_p95": float("nan"), f"{prefix}_max": float("nan")}
    a = np.asarray(xs, dtype=float)
    return {f"{prefix}_mean": float(a.mean()), f"{prefix}_median": float(np.median(a)),
            f"{prefix}_p95": float(np.percentile(a, 95)), f"{prefix}_max": float(a.max())}


def kendall_tau(order_a: List[float], order_b: List[float]) -> float:
    """Kendall rank correlation (tau-a, ties ignored). 1.0 = perfect FIFO."""
    n = len(order_a)
    if n < 2:
        return float("nan")
    a, b = np.asarray(order_a), np.asarray(order_b)
    da = np.sign(a[:, None] - a[None, :])
    db = np.sign(b[:, None] - b[None, :])
    prod = (da * db)[np.triu_indices(n, 1)]
    conc, disc = int((prod > 0).sum()), int((prod < 0).sum())
    return (conc - disc) / max(conc + disc, 1)


def jain_index(xs: List[float]) -> float:
    a = np.asarray(xs, dtype=float)
    if len(a) == 0 or (a ** 2).sum() == 0:
        return float("nan")
    return float(a.sum() ** 2 / (len(a) * (a ** 2).sum()))


def consistency_audit(res: SimResult) -> Dict[str, int]:
    """Verify the common requirement: confirmed only after successful payment."""
    inv = res.inventory
    by_attempt = {a.aid: a for a in res.attempts}
    seats = [b["seat"] for b in inv.booking_log]
    unpaid = 0
    for b in inv.booking_log:
        att = by_attempt.get(b["attempt"])
        if att is None or att.result != "success" or att.planned_outcome != "success":
            unpaid += 1
    users_wrong_count = sum(1 for u in res.users.values()
                            if u.state is UserState.BOOKED and len(u.seats) != u.tickets)
    failed_but_booked = sum(1 for u in res.users.values()
                            if u.state is not UserState.BOOKED and u.seats)
    owner_mismatch = sum(1 for u in res.users.values() if u.state is UserState.BOOKED
                         for s in u.seats if inv.seats[s].booked_by != u.uid)
    hold = res.config.hold_timeout
    after_expiry = sum(1 for b in inv.booking_log
                       if (a := by_attempt.get(b["attempt"])) is not None and b["time"] - a.start > hold + 1e-9)
    released_before = sum(1 for b in inv.booking_log
                          if (inv.seats[b["seat"]].released_at is None
                              or inv.seats[b["seat"]].released_at > b["time"] + 1e-9))
    return {"duplicate_allocations": len(seats) - len(set(seats)),
            "bookings_without_successful_payment": unpaid,
            "bookings_after_hold_expiry": after_expiry,
            "bookings_of_unreleased_seats": released_before,
            "seat_owner_mismatch": owner_mismatch,
            "booked_users_wrong_seat_count": users_wrong_count,
            "unbooked_users_with_seats": failed_but_booked,
            "seats_left_held": inv.held_count(),
            "invariant_violations": len(inv.check_invariants())}


def summarize(res: SimResult) -> Dict[str, float]:
    cfg = res.config
    users = sorted(res.users.values(), key=lambda u: (u.arrival, u.uid))
    n = len(users)
    total = cfg.theatre.total_seats
    booked = [u for u in users if u.state is UserState.BOOKED]
    states = Counter(u.state.value for u in users)
    seats_sold = res.inventory.booked_count()

    m: Dict[str, float] = {
        "users": n,
        "seats_total": total,
        "seats_sold": seats_sold,
        "seat_utilization": seats_sold / total,
        "users_booked": len(booked),
        "user_success_rate": len(booked) / n if n else float("nan"),
        "revenue": sum(s.price for s in res.inventory.seats.values() if s.booked_by is not None),
    }
    for st in UserState:
        if st is not UserState.NOT_ARRIVED and st is not UserState.WAITING and st is not UserState.PAYING:
            m[f"n_{st.value.lower()}"] = states.get(st.value, 0)

    # ---------------- waiting time ----------------------------------------
    m.update(_stats("wait_to_confirm", [u.booked_at - u.arrival for u in booked]))
    m.update(_stats("wait_to_first_offer", [u.first_offer_at - u.arrival
                                            for u in users if u.first_offer_at is not None]))
    rejected = [u for u in users if u.state in (UserState.SOLD_OUT, UserState.UNSERVED)
                and u.finished_at is not None]
    m.update(_stats("time_to_rejection", [u.finished_at - u.arrival for u in rejected]))
    m["mean_queue_length"] = res.queue_integral / res.end_time if res.end_time > 0 else 0.0
    m["max_queue_length"] = max((r[1] for r in res.timeseries), default=0)

    # ---------------- seat allocation efficiency --------------------------
    m["sell_out_time"] = res.sold_out_at if res.sold_out_at is not None else float("nan")
    m["last_booking_time"] = max((u.booked_at for u in booked), default=float("nan"))
    m["release_finish_time"] = res.releases[-1][0] if res.releases else float("nan")
    attempts = res.attempts
    results = Counter(a.result for a in attempts)
    m["payment_attempts"] = len(attempts)
    m["payment_success"] = results.get("success", 0)
    m["payment_declined"] = results.get("declined", 0)
    m["payment_timeout"] = results.get("timeout", 0)
    m["payment_abandoned"] = results.get("abandoned", 0)
    m["late_payments_refunded"] = sum(a.late_success_refunded for a in attempts)
    m["payment_failure_rate"] = (1 - results.get("success", 0) / len(attempts)) if attempts else float("nan")
    m["attempts_per_booking"] = len(attempts) / len(booked) if booked else float("nan")
    wasted = sum((a.end - a.start) * len(a.seats) for a in attempts
                 if a.result != "success" and a.end is not None)
    m["wasted_hold_seat_seconds"] = wasted
    m["idle_seat_seconds"] = res.idle_seat_seconds
    m["idle_seat_seconds_with_demand"] = res.idle_seat_seconds_with_demand
    m["avg_seat_idle_s"] = res.idle_seat_seconds / max(seats_sold, 1)

    # ---------------- surge smoothing (load on payment system) ------------
    m["peak_concurrent_payments"] = max((r[6] for r in res.timeseries), default=0)
    m["mean_gateway_load_at_start"] = (float(np.mean([a.load_at_start for a in attempts]))
                                       / cfg.gateway.capacity if attempts else float("nan"))
    m["overloaded_attempt_share"] = (sum(a.load_at_start > cfg.gateway.capacity for a in attempts)
                                     / len(attempts) if attempts else float("nan"))
    if attempts:
        starts = np.array([a.start for a in attempts])
        bins = np.arange(starts.min(), starts.max() + 10.0, 10.0)
        counts, _ = np.histogram(starts, bins=bins) if len(bins) > 1 else (np.array([len(starts)]), None)
        m["peak_payment_starts_per_10s"] = int(counts.max())
        m["payment_rate_cv"] = float(counts.std() / counts.mean()) if counts.mean() > 0 else float("nan")
    else:
        m["peak_payment_starts_per_10s"] = 0
        m["payment_rate_cv"] = float("nan")

    # ---------------- fairness --------------------------------------------
    m["kendall_tau_arrival_vs_booking"] = kendall_tau([u.arrival for u in booked],
                                                      [u.booked_at for u in booked])
    m["total_overtakes"] = res.total_overtakes
    m["fifo_violation_rate"] = (sum(1 for u in booked if u.skipped_ahead > 0) / len(booked)
                                if booked else float("nan"))
    m["jain_wait_to_confirm"] = jain_index([u.booked_at - u.arrival for u in booked])
    for k in sorted({u.tickets for u in users}):
        grp = [u for u in users if u.tickets == k]
        m[f"success_rate_group_{k}"] = sum(u.state is UserState.BOOKED for u in grp) / len(grp)
    # success probability by arrival decile (fairness w.r.t. arrival order)
    for d in range(10):
        part = users[d * n // 10:(d + 1) * n // 10]
        m[f"success_decile_{d + 1}"] = (sum(u.state is UserState.BOOKED for u in part) / len(part)
                                        if part else float("nan"))

    m.update(consistency_audit(res))
    return m


def export_events(res: SimResult, path: str) -> None:
    keys: List[str] = []
    for e in res.events:
        for k in e:
            if k not in keys:
                keys.append(k)
    with open(path, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=keys)
        w.writeheader()
        w.writerows(res.events)


def export_users(res: SimResult, path: str) -> None:
    with open(path, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["user_id", "arrival", "tickets", "final_state", "attempts", "first_offer_at",
                    "booked_at", "finished_at", "wait_to_confirm", "seats", "failures"])
        for u in sorted(res.users.values(), key=lambda u: u.uid):
            w.writerow([u.uid, f"{u.arrival:.3f}", u.tickets, u.state.value, u.attempts,
                        "" if u.first_offer_at is None else f"{u.first_offer_at:.3f}",
                        "" if u.booked_at is None else f"{u.booked_at:.3f}",
                        "" if u.finished_at is None else f"{u.finished_at:.3f}",
                        "" if u.booked_at is None else f"{u.booked_at - u.arrival:.3f}",
                        " ".join(u.seats), "|".join(u.failures)])


def format_summary(m: Dict[str, float]) -> str:
    def f(k, fmt="{:.1f}"):
        v = m.get(k, float("nan"))
        return "n/a" if isinstance(v, float) and math.isnan(v) else fmt.format(v)
    lines = [
        f"Users: {m['users']}   booked users: {m['users_booked']}   seats sold: {m['seats_sold']}/{m['seats_total']}"
        f"  ({m['seat_utilization']:.0%})   revenue: Rs {m['revenue']:,.0f}",
        f"Outcomes: booked={m['n_booked']} sold_out={m['n_sold_out']} overflow={m['n_overflow']} "
        f"abandoned={m['n_abandoned']} payment_failed={m['n_payment_failed']} unserved={m['n_unserved']}",
        f"Wait to confirmation (s): mean {f('wait_to_confirm_mean')}  median {f('wait_to_confirm_median')}"
        f"  p95 {f('wait_to_confirm_p95')}  max {f('wait_to_confirm_max')}",
        f"Time until rejected users learn they lost (s): mean {f('time_to_rejection_mean')}"
        f"  p95 {f('time_to_rejection_p95')}",
        f"Sell-out time: {f('sell_out_time')} s   last booking: {f('last_booking_time')} s",
        f"Payments: {m['payment_attempts']} attempts, {m['payment_success']} ok, "
        f"{m['payment_declined']} declined, {m['payment_timeout']} timeout, {m['payment_abandoned']} abandoned, "
        f"{m['late_payments_refunded']} late->refunded  (failure rate {f('payment_failure_rate', '{:.1%}')})",
        f"Gateway: peak concurrent {m['peak_concurrent_payments']}  peak starts/10s {m['peak_payment_starts_per_10s']}"
        f"  overloaded share {f('overloaded_attempt_share', '{:.1%}')}  rate CV {f('payment_rate_cv', '{:.2f}')}",
        f"Efficiency: attempts/booking {f('attempts_per_booking', '{:.2f}')}  idle seat-s w/ demand "
        f"{f('idle_seat_seconds_with_demand', '{:.0f}')}  wasted hold seat-s {f('wasted_hold_seat_seconds', '{:.0f}')}",
        f"Fairness: Kendall tau {f('kendall_tau_arrival_vs_booking', '{:.3f}')}  FIFO violation rate "
        f"{f('fifo_violation_rate', '{:.1%}')}  overtakes {m['total_overtakes']}  Jain(wait) {f('jain_wait_to_confirm', '{:.3f}')}",
        f"Consistency: duplicates={m['duplicate_allocations']} unpaid_bookings={m['bookings_without_successful_payment']}"
        f" invariant_violations={m['invariant_violations']}",
    ]
    return "\n".join(lines)
