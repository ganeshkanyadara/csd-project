"""Demand generation (synthetic traces) and trace import/export.

Patterns
--------
* ``poisson`` - homogeneous Poisson arrivals over ``duration``.
* ``flash``   - a booking-opens surge: ``burst_fraction`` of users arrive with
                an exponential offset (mean ``burst_tau``) after t=0, the rest
                uniformly over ``duration``.  Typical of blockbuster releases.
* ``waves``   - several surges (e.g. booking opens + a social-media spike).
* ``trace``   - read a CSV with columns ``user_id,arrival_time,tickets[,patience]``
                (so real traces from Sub-theme 5 can be replayed).
"""
from __future__ import annotations

import csv
import math
import random
from typing import List

from .config import ArrivalConfig
from .models import User


def _sample_tickets(rng: random.Random, dist) -> int:
    r, acc = rng.random() * sum(p for _, p in dist), 0.0   # tolerate weights not summing to 1
    for k, p in dist:
        acc += p
        if r <= acc:
            return k
    return dist[-1][0]


def generate_users(cfg: ArrivalConfig, seed: int) -> List[User]:
    if cfg.pattern == "trace":
        assert cfg.trace_path, "trace pattern needs trace_path"
        return load_trace(cfg.trace_path)
    rng = random.Random(seed * 7919 + 17)
    times: List[float] = []
    n = cfg.n_users
    if cfg.pattern == "poisson":
        times = [rng.uniform(0, cfg.duration) for _ in range(n)]
    elif cfg.pattern == "flash":
        nb = int(round(n * cfg.burst_fraction))
        times = [rng.expovariate(1 / cfg.burst_tau) for _ in range(nb)]
        times += [rng.uniform(0, cfg.duration) for _ in range(n - nb)]
    elif cfg.pattern == "waves":
        w = len(cfg.wave_times)
        nb = int(round(n * cfg.burst_fraction))
        times = [cfg.wave_times[i % w] + rng.expovariate(1 / cfg.burst_tau) for i in range(nb)]
        times += [rng.uniform(0, cfg.duration) for _ in range(n - nb)]
    else:
        raise ValueError(f"unknown pattern {cfg.pattern}")
    times.sort()
    users = []
    for i, t in enumerate(times):
        patience = (rng.expovariate(1 / cfg.mean_patience)
                    if math.isfinite(cfg.mean_patience) else math.inf)
        users.append(User(uid=i, arrival=t, tickets=_sample_tickets(rng, cfg.ticket_dist),
                          patience=patience))
    return users


def save_trace(users: List[User], path: str) -> None:
    with open(path, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["user_id", "arrival_time", "tickets", "patience"])
        for u in users:
            w.writerow([u.uid, f"{u.arrival:.4f}", u.tickets,
                        "inf" if math.isinf(u.patience) else f"{u.patience:.4f}"])


def load_trace(path: str) -> List[User]:
    """Load ``user_id,arrival_time[,tickets][,patience]``; reject bad rows with a clear message."""
    users, seen = [], set()
    with open(path, newline="", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        cols = set(reader.fieldnames or [])
        missing = {"user_id", "arrival_time"} - cols
        if missing:
            raise ValueError(f"{path}: missing column(s) {', '.join(sorted(missing))} "
                             f"(found: {', '.join(sorted(cols)) or 'none'})")
        for line, row in enumerate(reader, start=2):
            try:
                uid = int(row["user_id"])
                arrival = float(row["arrival_time"])
                tickets = int(row.get("tickets") or 1)
                patience = float(row.get("patience") or "inf")
            except (TypeError, ValueError) as e:
                raise ValueError(f"{path} line {line}: {e}") from None
            if uid in seen:
                raise ValueError(f"{path} line {line}: duplicate user_id {uid}")
            if not math.isfinite(arrival) or arrival < 0:
                raise ValueError(f"{path} line {line}: arrival_time must be a finite number >= 0")
            if tickets < 1:
                raise ValueError(f"{path} line {line}: tickets must be >= 1")
            if not patience > 0:
                raise ValueError(f"{path} line {line}: patience must be > 0 (or 'inf')")
            seen.add(uid)
            users.append(User(uid=uid, arrival=arrival, tickets=tickets, patience=patience))
    users.sort(key=lambda u: (u.arrival, u.uid))
    return users
