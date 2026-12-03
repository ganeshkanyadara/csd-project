"""Command-line simulator.

Examples
--------
    python -m leaky_booking.cli                                  # default leaky bucket, flash crowd
    python -m leaky_booking.cli --policy virtual_queue --gateways 10
    python -m leaky_booking.cli --release-size 20 --interval 30 --users 2000 --pattern waves
    python -m leaky_booking.cli --trace results/traces/my_trace.csv --out results/run1
"""
from __future__ import annotations

import argparse
import math
import os
from dataclasses import replace

from .arrivals import generate_users, save_trace
from .config import (ArrivalConfig, GatewayConfig, SimConfig, describe, hybrid, leaky_bucket,
                     open_sale, virtual_queue)
from .engine import simulate
from .metrics import export_events, export_users, format_summary, summarize


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Leaky-bucket movie booking simulator")
    p.add_argument("--policy", default="leaky_bucket", choices=["leaky_bucket", "hybrid", "virtual_queue", "open_sale"])
    p.add_argument("--release-size", type=int, default=10, help="R: seats released per tick")
    p.add_argument("--interval", type=float, default=15.0, help="T: seconds between releases")
    p.add_argument("--gateways", type=int, default=10, help="virtual queue gateways / hybrid concurrency cap")
    p.add_argument("--discipline", default="fair_eligible", choices=["fifo", "first_eligible", "fair_eligible", "random"])
    p.add_argument("--max-bypass", type=int, default=3, help="fair_eligible: bypasses before seats are reserved")
    p.add_argument("--release-order", default="best_first",
                   choices=["best_first", "front_to_back", "interleaved", "random"])
    p.add_argument("--users", type=int, default=1000)
    p.add_argument("--pattern", default="flash", choices=["poisson", "flash", "waves"])
    p.add_argument("--trace", default=None, help="replay arrivals from CSV trace")
    p.add_argument("--single-ticket", action="store_true", help="every user books exactly 1 seat")
    p.add_argument("--patience", type=float, default=900.0, help="mean patience (s); 0 = infinite")
    p.add_argument("--success-prob", type=float, default=0.85)
    p.add_argument("--latency", type=float, default=25.0)
    p.add_argument("--capacity", type=int, default=25, help="gateway concurrent capacity")
    p.add_argument("--hold", type=float, default=120.0, help="seat hold timeout (s)")
    p.add_argument("--bucket", type=int, default=0, help="bucket/queue capacity (0 = unlimited)")
    p.add_argument("--retries", type=int, default=1)
    p.add_argument("--seed", type=int, default=1)
    p.add_argument("--out", default=None, help="directory for event log / user CSVs")
    return p


def _build_config(a) -> SimConfig:
    arr = ArrivalConfig(n_users=a.users, pattern="trace" if a.trace else a.pattern,
                        trace_path=a.trace,
                        mean_patience=math.inf if a.patience <= 0 else a.patience,
                        ticket_dist=((1, 1.0),) if a.single_ticket else ArrivalConfig().ticket_dist)
    gw = GatewayConfig(capacity=a.capacity, success_prob=a.success_prob, mean_latency=a.latency)
    base = SimConfig(gateway=gw, arrivals=arr, hold_timeout=a.hold, release_order=a.release_order,
                     bucket_capacity=a.bucket or None, max_retries=a.retries, seed=a.seed,
                     max_bypass=a.max_bypass)
    if a.policy == "leaky_bucket":
        cfg = leaky_bucket(base, a.release_size, a.interval, a.discipline)
    elif a.policy == "hybrid":
        cfg = hybrid(base, a.release_size, a.interval, a.gateways)
    elif a.policy == "virtual_queue":
        cfg = virtual_queue(base, a.gateways)
    else:
        cfg = open_sale(base)

    return cfg


def main(argv=None) -> None:
    parser = build_parser()
    a = parser.parse_args(argv)
    try:
        cfg = _build_config(a)
    except (ValueError, OSError) as e:
        parser.error(str(e))
    try:
        users = generate_users(cfg.arrivals, cfg.seed)
    except (ValueError, OSError, KeyError) as e:
        parser.error(f"could not load arrivals: {e}")
    res = simulate(cfg, users)
    m = summarize(res)
    th = cfg.theatre
    print(f"\n=== {th.movie} | {th.screen} | {th.showtime} ===")
    print(f"Policy: {describe(cfg)} | hold {cfg.hold_timeout:g}s | discipline {cfg.discipline}\n")
    print(format_summary(m))
    if a.out:
        os.makedirs(a.out, exist_ok=True)
        save_trace(users, os.path.join(a.out, "arrival_trace.csv"))
        export_events(res, os.path.join(a.out, "event_log.csv"))
        export_users(res, os.path.join(a.out, "users.csv"))
        print(f"\nWrote arrival_trace.csv, event_log.csv, users.csv to {a.out}")


if __name__ == "__main__":
    main()
