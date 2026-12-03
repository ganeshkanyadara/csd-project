"""Full experiment suite for Sub-theme 3 (leaky-bucket movie booking).

Runs every experiment with N independent seeds, writes raw + aggregated CSVs,
publication-style plots and a Markdown summary into ``results/``.

    python experiments/run_experiments.py            # full run (20 seeds)
    python experiments/run_experiments.py --seeds 5  # quick run
"""
from __future__ import annotations

import argparse
import csv
import math
import os
import sys
import time
from dataclasses import replace
from multiprocessing import Pool

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import matplotlib  # noqa: E402
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

from leaky_booking.arrivals import generate_users, save_trace  # noqa: E402
from leaky_booking.config import (ArrivalConfig, GatewayConfig, SimConfig, describe,  # noqa: E402
                                  hybrid, leaky_bucket, open_sale, virtual_queue)
from leaky_booking.engine import simulate  # noqa: E402
from leaky_booking.metrics import export_events, export_users, summarize  # noqa: E402

RES = os.path.join(ROOT, "results")
PLOTS = os.path.join(RES, "plots")
TRACES = os.path.join(RES, "traces")

# Validated categorical palette (first three slots pass all-pairs CVD checks)
C_LB, C_VQ, C_OS = "#2a78d6", "#eb6834", "#1baf7a"
C_EXTRA = ["#2a78d6", "#eb6834", "#1baf7a", "#eda100", "#e87ba4", "#008300"]
POLICY_COLORS = {"leaky_bucket": C_LB, "virtual_queue": C_VQ, "open_sale": C_OS, "hybrid": "#eda100"}
POLICY_LABEL = {"leaky_bucket": "Leaky bucket (R=10, T=15s)",
                "virtual_queue": "Virtual queue (G=10)", "open_sale": "Open sale"}
# E1 also shows the proposed design; the other sweeps compare the three base policies only
E1_LABEL = {**POLICY_LABEL, "hybrid": "Hybrid (R=20, T=15s, cap 20)"}
INK, INK2, GRID = "#0b0b0b", "#52514e", "#e4e3df"

plt.rcParams.update({
    "figure.dpi": 130, "savefig.dpi": 150, "font.size": 9.5, "axes.titlesize": 10.5,
    "axes.titleweight": "bold", "axes.edgecolor": GRID, "axes.labelcolor": INK2,
    "xtick.color": INK2, "ytick.color": INK2, "axes.grid": True, "grid.color": GRID,
    "grid.linewidth": 0.7, "axes.spines.top": False, "axes.spines.right": False,
    "lines.linewidth": 2, "lines.markersize": 5.5, "legend.frameon": False,
    "text.color": INK, "figure.facecolor": "#fcfcfb", "axes.facecolor": "#fcfcfb",
})

BASE = SimConfig()          # 200 seats, flash crowd of 1000 users, gateway capacity 25


# --------------------------------------------------------------------------
# running helpers
# --------------------------------------------------------------------------
def _run_one(cfg: SimConfig) -> dict:
    return summarize(simulate(cfg, log_events=False))


def run_grid(pool, configs_by_key: dict, seeds) -> dict:
    """configs_by_key: key -> SimConfig (seed ignored). Returns key -> list[metrics]."""
    jobs, keys = [], []
    for key, cfg in configs_by_key.items():
        for s in seeds:
            jobs.append(replace(cfg, seed=s))
            keys.append(key)
    out = {k: [] for k in configs_by_key}
    for k, m in zip(keys, pool.map(_run_one, jobs, chunksize=4)):
        out[k].append(m)
    return out


def agg(rows: list, metric: str):
    vals = np.array([r[metric] for r in rows], dtype=float)
    vals = vals[~np.isnan(vals)]
    if len(vals) == 0:
        return float("nan"), float("nan")
    ci = 1.96 * vals.std(ddof=1) / math.sqrt(len(vals)) if len(vals) > 1 else 0.0
    return float(vals.mean()), float(ci)


def write_csv(name: str, results: dict, key_names: tuple):
    rows = []
    for key, runs in results.items():
        key = key if isinstance(key, tuple) else (key,)
        for i, r in enumerate(runs):
            rows.append({**dict(zip(key_names, key)), "replication": i + 1, **r})
    with open(os.path.join(RES, f"{name}_raw.csv"), "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)
    metrics = [k for k in rows[0] if k not in key_names and k != "replication"]
    with open(os.path.join(RES, f"{name}_summary.csv"), "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(list(key_names) + [f"{m}_{s}" for m in metrics for s in ("mean", "ci95")])
        for key, runs in results.items():
            key = key if isinstance(key, tuple) else (key,)
            row = list(key)
            for m in metrics:
                row += [f"{v:.4f}" for v in agg(runs, m)]
            w.writerow(row)


def fmt(mean, ci, digits=1, pct=False):
    if math.isnan(mean):
        return "-"
    if pct:
        return f"{mean * 100:.{digits}f}% ± {ci * 100:.{digits}f}"
    return f"{mean:.{digits}f} ± {ci:.{digits}f}"


def md_table(header, rows):
    s = "| " + " | ".join(header) + " |\n|" + "|".join("---" for _ in header) + "|\n"
    for r in rows:
        s += "| " + " | ".join(str(x) for x in r) + " |\n"
    return s


def errline(ax, xs, runs_list, metric, color, label, marker="o", scale=1.0):
    m = np.array([agg(r, metric)[0] for r in runs_list]) * scale
    c = np.array([agg(r, metric)[1] for r in runs_list]) * scale
    ax.plot(xs, m, marker=marker, color=color, label=label)
    ax.fill_between(xs, m - c, m + c, color=color, alpha=0.15, linewidth=0)


def save(fig, name):
    fig.tight_layout()
    fig.savefig(os.path.join(PLOTS, name), bbox_inches="tight")
    plt.close(fig)


# --------------------------------------------------------------------------
# experiments
# --------------------------------------------------------------------------
def e1_policy_comparison(pool, seeds, md):
    cfgs = {"leaky_bucket": leaky_bucket(BASE, 10, 15.0),
            "virtual_queue": virtual_queue(BASE, 10),
            "open_sale": open_sale(BASE),
            "hybrid": hybrid(BASE, 20, 15.0, 20)}   # our recommended design
    res = run_grid(pool, cfgs, seeds)
    write_csv("E1_policy_comparison", res, ("policy",))

    metrics = [("wait_to_confirm_mean", "Mean wait to confirmation (s)", 1, False),
               ("wait_to_confirm_p95", "P95 wait to confirmation (s)", 1, False),
               ("time_to_rejection_mean", "Mean time until rejection (s)", 1, False),
               ("sell_out_time", "Sell-out time (s)", 1, False),
               ("seat_utilization", "Seat utilisation", 1, True),
               ("users_booked", "Users who booked", 1, False),
               ("payment_failure_rate", "Payment failure rate", 1, True),
               ("attempts_per_booking", "Payment attempts per booking", 2, False),
               ("peak_concurrent_payments", "Peak concurrent payments", 1, False),
               ("overloaded_attempt_share", "Attempts started while gateway overloaded", 1, True),
               ("late_payments_refunded", "Late payments refunded", 2, False),
               ("wasted_hold_seat_seconds", "Wasted hold (seat-seconds)", 0, False),
               ("idle_seat_seconds_with_demand", "Idle released seat-s while users wait", 0, False),
               ("kendall_tau_arrival_vs_booking", "Kendall tau (arrival vs booking order)", 3, False),
               ("jain_wait_to_confirm", "Jain index of waiting times", 3, False),
               ("n_abandoned", "Users abandoned (patience)", 1, False),
               ("duplicate_allocations", "Duplicate seat allocations", 0, False),
               ("bookings_without_successful_payment", "Bookings without payment", 0, False)]
    rows = [[label] + [fmt(*agg(res[p], m), d, pct) for p in cfgs] for m, label, d, pct in metrics]
    md.append("## E1 - Policy comparison under a flash crowd\n\n"
              f"1000 users (70% arrive in a surge right after booking opens), 200 seats, "
              f"gateway capacity {BASE.gateway.capacity}, success prob {BASE.gateway.success_prob}, "
              f"mean payment time {BASE.gateway.mean_latency:g}s, hold {BASE.hold_timeout:g}s. "
              f"Mean ± 95% CI over {len(seeds)} seeds.\n\n")
    md.append(md_table(["Metric"] + [E1_LABEL[p] for p in cfgs], rows) + "\n")

    # --- bar chart of headline metrics
    fig, axes = plt.subplots(2, 3, figsize=(12, 6.2))
    for ax, (m, title, pct) in zip(axes.flat, [
            ("wait_to_confirm_mean", "Mean wait to confirmation (s)", False),
            ("time_to_rejection_mean", "Mean time until rejected (s)", False),
            ("payment_failure_rate", "Payment failure rate (%)", True),
            ("peak_concurrent_payments", "Peak concurrent payments", False),
            ("attempts_per_booking", "Payment attempts per booking", False),
            ("kendall_tau_arrival_vs_booking", "Order fairness (Kendall tau)", False)]):
        vals = [agg(res[p], m) for p in cfgs]
        sc = 100 if pct else 1
        bars = ax.bar(range(len(cfgs)), [v[0] * sc for v in vals], yerr=[v[1] * sc for v in vals],
                      color=[POLICY_COLORS[p] for p in cfgs], width=0.6, capsize=3,
                      error_kw={"ecolor": INK2, "elinewidth": 1})
        for b, v in zip(bars, vals):
            ax.annotate(f"{v[0] * sc:.1f}" if m != "kendall_tau_arrival_vs_booking" else f"{v[0]:.2f}",
                        (b.get_x() + b.get_width() / 2, b.get_height() + v[1] * sc), ha="center", va="bottom",
                        fontsize=8.5, color=INK, xytext=(0, 3), textcoords="offset points")
        if m == "peak_concurrent_payments":
            ax.axhline(BASE.gateway.capacity, color=INK2, ls="--", lw=1)
            ax.text(len(cfgs) - 0.65, BASE.gateway.capacity, " gateway\n capacity", color=INK2, fontsize=7.5, va="center")
        ax.set_xticks(range(len(cfgs)), ["Leaky\nbucket", "Virtual\nqueue", "Open\nsale", "Hybrid"])
        ax.set_title(title)
        ax.grid(axis="x", visible=False)
    fig.suptitle("E1 - Leaky bucket and hybrid vs. baselines (flash crowd, 1000 users, 200 seats)", fontweight="bold")
    save(fig, "E1_policy_bars.png")

    # --- time series for seed 1
    fig, axes = plt.subplots(1, 3, figsize=(12, 3.6))
    for p, cfg in cfgs.items():
        r = simulate(replace(cfg, seed=1), log_events=False)
        ts = np.array(r.timeseries)
        for ax, col in zip(axes, (1, 6, 4)):
            ax.step(ts[:, 0], ts[:, col], where="post", color=POLICY_COLORS[p], label=E1_LABEL[p])
    axes[1].axhline(BASE.gateway.capacity, color=INK2, ls="--", lw=1)
    for ax, t in zip(axes, ("Users waiting in queue", "Concurrent payments (gateway load)",
                            "Seats booked (cumulative)")):
        ax.set_title(t)
        ax.set_xlabel("time since booking opened (s)")
        ax.set_xlim(0, 700)
    axes[2].legend(loc="lower right", fontsize=8)
    save(fig, "E1_timeseries.png")

    # --- fairness: success probability by arrival decile
    fig, ax = plt.subplots(figsize=(6.5, 3.6))
    xs = np.arange(1, 11)
    for p in cfgs:
        errline(ax, xs, [[{"v": r[f"success_decile_{d}"]} for r in res[p]] for d in xs], "v",
                POLICY_COLORS[p], E1_LABEL[p], scale=100)
    ax.set_xticks(xs)
    ax.set_xlabel("arrival-order decile (1 = earliest 10% of users)")
    ax.set_ylabel("chance of getting a seat (%)")
    ax.set_title("E1 - Who gets the seats? Success probability by arrival order")
    ax.legend()
    save(fig, "E1_fairness_deciles.png")
    return res


def e2_release_rate(pool, seeds, md):
    Rs = [1, 2, 4, 6, 10, 15, 20, 30, 50, 100, 200]
    cfgs = {R: leaky_bucket(BASE, R, 15.0) for R in Rs}
    res = run_grid(pool, cfgs, seeds)
    write_csv("E2_release_rate", res, ("release_size",))
    rates = [R / 15 * 60 for R in Rs]
    rl = [res[R] for R in Rs]
    fig, axes = plt.subplots(2, 3, figsize=(12, 6.2))
    plots = [("wait_to_confirm_mean", "Mean wait to confirmation (s)", 1),
             ("time_to_rejection_mean", "Mean time until rejection (s)", 1),
             ("payment_failure_rate", "Payment failure rate (%)", 100),
             ("peak_concurrent_payments", "Peak concurrent payments", 1),
             ("sell_out_time", "Sell-out time (s)", 1),
             ("users_booked", "Users who booked (of 1000)", 1)]
    for ax, (m, t, sc) in zip(axes.flat, plots):
        errline(ax, rates, rl, m, C_LB, "Leaky bucket", scale=sc)
        ax.set_xscale("log")
        ax.set_title(t)
        ax.set_xlabel("release rate R/T (seats per minute, log scale)")
        if m == "peak_concurrent_payments":
            ax.axhline(BASE.gateway.capacity, color=INK2, ls="--", lw=1)
            ax.text(rates[0], BASE.gateway.capacity * 1.08, "gateway capacity", color=INK2, fontsize=7.5)
    fig.suptitle("E2 - Effect of the leak (release) rate, T = 15 s fixed", fontweight="bold")
    save(fig, "E2_release_rate.png")
    rows = [[R, f"{R / 15 * 60:.0f}", fmt(*agg(res[R], "wait_to_confirm_mean")),
             fmt(*agg(res[R], "wait_to_confirm_p95")), fmt(*agg(res[R], "time_to_rejection_mean")),
             fmt(*agg(res[R], "payment_failure_rate"), pct=True),
             fmt(*agg(res[R], "peak_concurrent_payments")),
             fmt(*agg(res[R], "sell_out_time"), 0), fmt(*agg(res[R], "kendall_tau_arrival_vs_booking"), 3)]
            for R in Rs]
    md.append("## E2 - Release rate sweep (T = 15 s)\n\n")
    md.append(md_table(["R (seats/tick)", "seats/min", "Mean wait (s)", "P95 wait (s)",
                        "Time to rejection (s)", "Payment failure", "Peak concurrent",
                        "Sell-out (s)", "Kendall tau"], rows) + "\n")
    return res


def e3_granularity(pool, seeds, md):
    pairs = [(1, 1.5), (2, 3.0), (5, 7.5), (10, 15.0), (20, 30.0), (40, 60.0), (100, 150.0)]
    cfgs = {p: leaky_bucket(BASE, p[0], p[1]) for p in pairs}
    res = run_grid(pool, cfgs, seeds)
    write_csv("E3_granularity", res, ("release_size", "release_interval"))
    xs = [p[1] for p in pairs]
    rl = [res[p] for p in pairs]
    fig, axes = plt.subplots(1, 4, figsize=(13, 3.4))
    for ax, (m, t, sc) in zip(axes, [("peak_concurrent_payments", "Peak concurrent payments", 1),
                                     ("peak_payment_starts_per_10s", "Peak payment starts per 10 s", 1),
                                     ("wait_to_confirm_mean", "Mean wait to confirmation (s)", 1),
                                     ("payment_failure_rate", "Payment failure rate (%)", 100)]):
        errline(ax, xs, rl, m, C_LB, "Leaky bucket", scale=sc)
        ax.set_xscale("log")
        ax.set_xticks(xs, [f"{p[0]}/{p[1]:g}" for p in pairs], rotation=45, fontsize=7.5)
        ax.minorticks_off()
        ax.set_xlabel("R / T (s)  - same 40 seats/min")
        ax.set_title(t)
    fig.suptitle("E3 - Burst granularity at a fixed average rate (40 seats/min)", fontweight="bold")
    save(fig, "E3_granularity.png")
    rows = [[f"{p[0]} / {p[1]:g}s", fmt(*agg(res[p], "peak_concurrent_payments")),
             fmt(*agg(res[p], "peak_payment_starts_per_10s")), fmt(*agg(res[p], "payment_rate_cv"), 2),
             fmt(*agg(res[p], "wait_to_confirm_mean")), fmt(*agg(res[p], "payment_failure_rate"), pct=True)]
            for p in pairs]
    md.append("## E3 - Burst granularity at a fixed 40 seats/min\n\n")
    md.append(md_table(["R / T", "Peak concurrent", "Peak starts/10s", "Rate CV",
                        "Mean wait (s)", "Payment failure"], rows) + "\n")


def e4_payment_reliability(pool, seeds, md):
    ps = [0.5, 0.6, 0.7, 0.8, 0.9, 0.99]
    cfgs = {}
    for p in ps:
        b = replace(BASE, gateway=replace(BASE.gateway, success_prob=p), max_retries=2)
        cfgs[("leaky_bucket", p)] = leaky_bucket(b)
        cfgs[("virtual_queue", p)] = virtual_queue(b)
        cfgs[("open_sale", p)] = open_sale(b)
    res = run_grid(pool, cfgs, seeds)
    write_csv("E4_payment_reliability", res, ("policy", "success_prob"))
    fig, axes = plt.subplots(1, 4, figsize=(13, 3.4))
    for ax, (m, t, sc) in zip(axes, [("attempts_per_booking", "Payment attempts per booking", 1),
                                     ("wait_to_confirm_mean", "Mean wait to confirmation (s)", 1),
                                     ("sell_out_time", "Sell-out time (s)", 1),
                                     ("wasted_hold_seat_seconds", "Wasted hold (seat-seconds)", 1)]):
        for pol in ("leaky_bucket", "virtual_queue", "open_sale"):
            errline(ax, ps, [res[(pol, p)] for p in ps], m, POLICY_COLORS[pol], POLICY_LABEL[pol], scale=sc)
        ax.set_xlabel("payment approval probability")
        ax.set_title(t)
    axes[0].legend(fontsize=7.5)
    fig.suptitle("E4 - Sensitivity to payment failures (max 2 retries)", fontweight="bold")
    save(fig, "E4_payment_reliability.png")
    rows = [[p] + [fmt(*agg(res[(pol, p)], "attempts_per_booking"), 2) for pol in POLICY_LABEL]
            + [fmt(*agg(res[(pol, p)], "sell_out_time"), 0) for pol in POLICY_LABEL] for p in ps]
    md.append("## E4 - Payment reliability sweep\n\n")
    md.append(md_table(["p(success)", "Attempts/booking LB", "Attempts/booking VQ", "Attempts/booking OS",
                        "Sell-out LB (s)", "Sell-out VQ (s)", "Sell-out OS (s)"], rows) + "\n")


def e5_demand(pool, seeds, md):
    ns = [100, 200, 400, 800, 1600, 3200]
    cfgs = {}
    for n in ns:
        b = replace(BASE, arrivals=replace(BASE.arrivals, n_users=n))
        cfgs[("leaky_bucket", n)] = leaky_bucket(b)
        cfgs[("virtual_queue", n)] = virtual_queue(b)
        cfgs[("open_sale", n)] = open_sale(b)
    res = run_grid(pool, cfgs, seeds)
    write_csv("E5_demand", res, ("policy", "n_users"))
    fig, axes = plt.subplots(1, 4, figsize=(13, 3.4))
    for ax, (m, t, sc) in zip(axes, [("seat_utilization", "Seat utilisation (%)", 100),
                                     ("wait_to_confirm_mean", "Mean wait to confirmation (s)", 1),
                                     ("payment_failure_rate", "Payment failure rate (%)", 100),
                                     ("peak_concurrent_payments", "Peak concurrent payments", 1)]):
        for pol in ("leaky_bucket", "virtual_queue", "open_sale"):
            errline(ax, ns, [res[(pol, n)] for n in ns], m, POLICY_COLORS[pol], POLICY_LABEL[pol], scale=sc)
        ax.set_xscale("log")
        ax.set_xticks(ns, [str(n) for n in ns])
        ax.minorticks_off()
        ax.set_xlabel("number of users (log scale)")
        ax.set_title(t)
    axes[0].legend(fontsize=7.5)
    fig.suptitle("E5 - Scaling with demand (200 seats)", fontweight="bold")
    save(fig, "E5_demand.png")
    rows = [[n] + [fmt(*agg(res[(pol, n)], "seat_utilization"), 1, True) for pol in POLICY_LABEL]
            + [fmt(*agg(res[(pol, n)], "wait_to_confirm_mean")) for pol in POLICY_LABEL] for n in ns]
    md.append("## E5 - Demand sweep\n\n")
    md.append(md_table(["Users", "Utilisation LB", "Utilisation VQ", "Utilisation OS",
                        "Wait LB (s)", "Wait VQ (s)", "Wait OS (s)"], rows) + "\n")


def e6_discipline(pool, seeds, md):
    discs = ["fifo", "first_eligible", "fair_eligible", "random"]
    cfgs = {d: leaky_bucket(BASE, 3, 6.0, discipline=d) for d in discs}   # small R -> group blocking
    res = run_grid(pool, cfgs, seeds)
    write_csv("E6_discipline", res, ("discipline",))
    fig, axes = plt.subplots(1, 3, figsize=(13, 3.6))
    groups = [1, 2, 3, 4]
    w = 0.2
    for i, d in enumerate(discs):
        vals = [agg(res[d], f"success_rate_group_{g}") for g in groups]
        axes[0].bar(np.arange(4) + (i - 1.5) * w, [v[0] * 100 for v in vals], w * 0.9,
                    yerr=[v[1] * 100 for v in vals], color=C_EXTRA[i], label=d, capsize=2,
                    error_kw={"ecolor": INK2, "elinewidth": 1})
    axes[0].set_xticks(range(4), [f"{g} ticket{'s' if g > 1 else ''}" for g in groups])
    axes[0].set_title("Success rate by group size (%)")
    axes[0].legend(fontsize=7.5, ncol=2)
    axes[0].grid(axis="x", visible=False)
    for ax, (m, t) in zip(axes[1:], [("kendall_tau_arrival_vs_booking", "Order fairness (Kendall tau)"),
                                      ("idle_seat_seconds_with_demand", "Idle released seat-s while users wait")]):
        vals = [agg(res[d], m) for d in discs]
        ax.bar(range(4), [v[0] for v in vals], yerr=[v[1] for v in vals], color=C_EXTRA[:4], width=0.6,
               capsize=3, error_kw={"ecolor": INK2, "elinewidth": 1})
        ax.set_xticks(range(4), [d.replace("_", "\n") for d in discs])
        ax.set_title(t)
        ax.grid(axis="x", visible=False)
    fig.suptitle("E6 - Queue discipline with group bookings (R=3 seats every 6 s)", fontweight="bold")
    save(fig, "E6_discipline.png")
    rows = [[d] + [fmt(*agg(res[d], f"success_rate_group_{g}"), 1, True) for g in groups]
            + [fmt(*agg(res[d], "kendall_tau_arrival_vs_booking"), 3),
               fmt(*agg(res[d], "idle_seat_seconds_with_demand"), 0),
               fmt(*agg(res[d], "wait_to_confirm_mean")), fmt(*agg(res[d], "sell_out_time"), 0)]
            for d in discs]
    md.append("## E6 - Queue discipline (group bookings, R=3/T=6s)\n\n")
    md.append(md_table(["Discipline", "1 ticket", "2 tickets", "3 tickets", "4 tickets", "Kendall tau",
                        "Idle seat-s w/ demand", "Mean wait (s)", "Sell-out (s)"], rows) + "\n")


def e7_bucket_capacity(pool, seeds, md):
    caps = [25, 50, 100, 200, 400, None]
    cfgs = {c: replace(leaky_bucket(BASE), bucket_capacity=c) for c in caps}
    res = run_grid(pool, cfgs, seeds)
    write_csv("E7_bucket_capacity", res, ("bucket_capacity",))
    lbl = [str(c) if c else "inf" for c in caps]
    fig, axes = plt.subplots(1, 3, figsize=(12, 3.4))
    for ax, (m, t) in zip(axes, [("n_overflow", "Rejected on arrival (bucket full)"),
                                 ("time_to_rejection_mean", "Mean time until rejection (s)"),
                                 ("n_abandoned", "Abandoned after waiting")]):
        errline(ax, range(len(caps)), [res[c] for c in caps], m, C_LB, "Leaky bucket")
        ax.set_xticks(range(len(caps)), lbl)
        ax.set_xlabel("bucket (queue) capacity")
        ax.set_title(t)
    fig.suptitle("E7 - Finite bucket: overflow vs. pointless waiting", fontweight="bold")
    save(fig, "E7_bucket_capacity.png")
    rows = [[l, fmt(*agg(res[c], "n_overflow")), fmt(*agg(res[c], "n_abandoned")),
             fmt(*agg(res[c], "n_sold_out")), fmt(*agg(res[c], "time_to_rejection_mean")),
             fmt(*agg(res[c], "users_booked")), fmt(*agg(res[c], "seat_utilization"), 1, True)]
            for c, l in zip(caps, lbl)]
    md.append("## E7 - Bucket capacity\n\n")
    md.append(md_table(["Capacity", "Overflow", "Abandoned", "Sold-out rejections",
                        "Time to rejection (s)", "Users booked", "Utilisation"], rows) + "\n")


def e8_arrival_patterns(pool, seeds, md):
    pats = ["poisson", "flash", "waves"]
    cfgs = {}
    for pat in pats:
        b = replace(BASE, arrivals=replace(BASE.arrivals, pattern=pat))
        cfgs[("leaky_bucket", pat)] = leaky_bucket(b)
        cfgs[("virtual_queue", pat)] = virtual_queue(b)
        cfgs[("open_sale", pat)] = open_sale(b)
    res = run_grid(pool, cfgs, seeds)
    write_csv("E8_arrival_patterns", res, ("policy", "pattern"))
    fig, axes = plt.subplots(1, 3, figsize=(12, 3.4))
    w = 0.26
    for ax, (m, t, sc) in zip(axes, [("peak_concurrent_payments", "Peak concurrent payments", 1),
                                     ("payment_failure_rate", "Payment failure rate (%)", 100),
                                     ("wait_to_confirm_mean", "Mean wait to confirmation (s)", 1)]):
        for i, pol in enumerate(POLICY_LABEL):
            vals = [agg(res[(pol, p)], m) for p in pats]
            ax.bar(np.arange(3) + (i - 1) * w, [v[0] * sc for v in vals], w * 0.92,
                   yerr=[v[1] * sc for v in vals], color=POLICY_COLORS[pol], label=POLICY_LABEL[pol],
                   capsize=2, error_kw={"ecolor": INK2, "elinewidth": 1})
        ax.set_xticks(range(3), pats)
        ax.set_title(t)
        ax.grid(axis="x", visible=False)
    axes[0].legend(fontsize=7.5)
    fig.suptitle("E8 - Arrival patterns", fontweight="bold")
    save(fig, "E8_arrival_patterns.png")
    rows = [[pat, POLICY_LABEL[pol], fmt(*agg(res[(pol, pat)], "peak_concurrent_payments")),
             fmt(*agg(res[(pol, pat)], "payment_failure_rate"), pct=True),
             fmt(*agg(res[(pol, pat)], "wait_to_confirm_mean")),
             fmt(*agg(res[(pol, pat)], "kendall_tau_arrival_vs_booking"), 3)]
            for pat in pats for pol in POLICY_LABEL]
    md.append("## E8 - Arrival patterns\n\n")
    md.append(md_table(["Pattern", "Policy", "Peak concurrent", "Payment failure", "Mean wait (s)",
                        "Kendall tau"], rows) + "\n")


def e9_hold_timeout(pool, seeds, md):
    holds = [30, 60, 120, 240, 480]
    b = replace(BASE, gateway=replace(BASE.gateway, abandon_prob=0.15))
    cfgs = {h: replace(leaky_bucket(b), hold_timeout=float(h)) for h in holds}
    res = run_grid(pool, cfgs, seeds)
    write_csv("E9_hold_timeout", res, ("hold_timeout",))
    fig, axes = plt.subplots(1, 3, figsize=(12, 3.4))
    for ax, (m, t, sc) in zip(axes, [("payment_failure_rate", "Payment failure rate (%)", 100),
                                     ("wasted_hold_seat_seconds", "Wasted hold (seat-seconds)", 1),
                                     ("sell_out_time", "Sell-out time (s)", 1)]):
        errline(ax, holds, [res[h] for h in holds], m, C_LB, "Leaky bucket", scale=sc)
        ax.set_xlabel("seat hold timeout (s)")
        ax.set_title(t)
    fig.suptitle("E9 - Seat hold timeout (15% of users abandon the payment page)", fontweight="bold")
    save(fig, "E9_hold_timeout.png")
    rows = [[h, fmt(*agg(res[h], "payment_failure_rate"), pct=True), fmt(*agg(res[h], "payment_timeout")),
             fmt(*agg(res[h], "late_payments_refunded"), 2), fmt(*agg(res[h], "wasted_hold_seat_seconds"), 0),
             fmt(*agg(res[h], "sell_out_time"), 0), fmt(*agg(res[h], "wait_to_confirm_mean"))]
            for h in holds]
    md.append("## E9 - Hold timeout\n\n")
    md.append(md_table(["Hold (s)", "Payment failure", "Timeouts", "Late refunds", "Wasted hold seat-s",
                        "Sell-out (s)", "Mean wait (s)"], rows) + "\n")


def e10_matched_load(pool, seeds, md):
    """Pareto view: for the same peak gateway load, which design waits less?"""
    knobs = [2, 4, 6, 10, 15, 20, 30, 50]
    cfgs = {}
    for k in knobs:
        cfgs[("leaky_bucket", k)] = leaky_bucket(BASE, k, 15.0)
        cfgs[("virtual_queue", k)] = virtual_queue(BASE, k)
    res = run_grid(pool, cfgs, seeds)
    write_csv("E10_matched_load", res, ("policy", "knob"))
    fig, axes = plt.subplots(1, 3, figsize=(13, 3.8))
    for ax, (m, t, sc) in zip(axes, [("wait_to_confirm_mean", "Mean wait to confirmation (s)", 1),
                                     ("wait_to_confirm_p95", "P95 wait to confirmation (s)", 1),
                                     ("payment_failure_rate", "Payment failure rate (%)", 100)]):
        for pol, lab, mk in (("leaky_bucket", "Leaky bucket (vary R, T=15s)", "o"),
                             ("virtual_queue", "Virtual queue (vary G)", "s")):
            xs = [agg(res[(pol, k)], "peak_concurrent_payments")[0] for k in knobs]
            ys = [agg(res[(pol, k)], m)[0] * sc for k in knobs]
            ax.plot(xs, ys, marker=mk, color=POLICY_COLORS[pol], label=lab)
            for k, x, y in zip(knobs, xs, ys):
                if k in (2, 10, 50):
                    ax.annotate(("R=" if pol == "leaky_bucket" else "G=") + str(k), (x, y), fontsize=7,
                                color=INK2, xytext=(4, 4), textcoords="offset points")
        ax.axvline(BASE.gateway.capacity, color=INK2, ls="--", lw=1)
        ax.set_xlabel("peak concurrent payments (gateway load)")
        ax.set_title(t)
    axes[0].legend(fontsize=7.5)
    fig.suptitle("E10 - Matched-load comparison: waiting time vs. peak gateway load", fontweight="bold")
    save(fig, "E10_matched_load.png")
    rows = []
    for k in knobs:
        rows.append([k] + [fmt(*agg(res[(pol, k)], "peak_concurrent_payments")) for pol in ("leaky_bucket", "virtual_queue")]
                    + [fmt(*agg(res[(pol, k)], "wait_to_confirm_mean")) for pol in ("leaky_bucket", "virtual_queue")]
                    + [fmt(*agg(res[(pol, k)], "payment_failure_rate"), pct=True) for pol in ("leaky_bucket", "virtual_queue")])
    md.append("## E10 - Matched-load comparison (R for leaky bucket, G for virtual queue)\n\n")
    md.append(md_table(["R or G", "Peak conc. LB", "Peak conc. VQ", "Mean wait LB (s)", "Mean wait VQ (s)",
                        "Pay failure LB", "Pay failure VQ"], rows) + "\n")


def e11_latency_robustness(pool, seeds, md):
    """Open-loop vs closed-loop: what happens when the bank gets slow?"""
    lats = [10, 20, 40, 60, 90]
    cfgs = {}
    for L in lats:
        b = replace(BASE, gateway=replace(BASE.gateway, mean_latency=float(L)), hold_timeout=max(120.0, 3 * L))
        cfgs[("leaky_bucket", L)] = leaky_bucket(b, 10, 15.0)
        cfgs[("virtual_queue", L)] = virtual_queue(b, 20)
        cfgs[("hybrid", L)] = hybrid(b, 20, 15.0, 20)
    res = run_grid(pool, cfgs, seeds)
    write_csv("E11_latency_robustness", res, ("policy", "mean_latency"))
    fig, axes = plt.subplots(1, 3, figsize=(12, 3.5))
    labs = {"leaky_bucket": "Leaky bucket (R=10, T=15s)", "virtual_queue": "Virtual queue (G=20)",
            "hybrid": "Hybrid LB (R=20, T=15s, cap 20)"}
    for ax, (m, t, sc) in zip(axes, [("peak_concurrent_payments", "Peak concurrent payments", 1),
                                     ("payment_failure_rate", "Payment failure rate (%)", 100),
                                     ("wait_to_confirm_mean", "Mean wait to confirmation (s)", 1)]):
        for pol in labs:
            errline(ax, lats, [res[(pol, L)] for L in lats], m, POLICY_COLORS[pol], labs[pol], scale=sc)
        if m == "peak_concurrent_payments":
            ax.axhline(BASE.gateway.capacity, color=INK2, ls="--", lw=1)
        ax.set_xlabel("mean payment latency (s)")
        ax.set_title(t)
    axes[0].legend(fontsize=7.5)
    fig.suptitle("E11 - Robustness to a slow payment gateway (open-loop vs closed-loop)", fontweight="bold")
    save(fig, "E11_latency_robustness.png")
    rows = [[L] + [fmt(*agg(res[(pol, L)], "peak_concurrent_payments")) for pol in labs]
            + [fmt(*agg(res[(pol, L)], "payment_failure_rate"), pct=True) for pol in labs]
            + [fmt(*agg(res[(pol, L)], "wait_to_confirm_mean")) for pol in labs] for L in lats]
    md.append("## E11 - Payment latency robustness (LB R=10/T=15, VQ G=20, Hybrid R=20/T=15 + cap 20)\n\n")
    md.append(md_table(["Mean latency (s)", "Peak conc. LB", "Peak conc. VQ", "Peak conc. Hybrid",
                        "Pay failure LB", "Pay failure VQ", "Pay failure Hybrid",
                        "Mean wait LB (s)", "Mean wait VQ (s)", "Mean wait Hybrid (s)"], rows) + "\n")


def e12_congestion_collapse(pool, seeds, md):
    """A mistuned (too fast) open-loop bucket can collapse a bigger show; the cap prevents it."""
    th = replace(BASE.theatre, seats_per_row=60)                # 600 seats
    b = replace(BASE, theatre=th, arrivals=replace(BASE.arrivals, n_users=4000))
    Rs = [10, 20, 40, 80, 160]
    cfgs = {}
    for R in Rs:
        cfgs[("leaky_bucket", R)] = leaky_bucket(b, R, 15.0)
        cfgs[("hybrid", R)] = hybrid(b, R, 15.0, BASE.gateway.capacity)
    res = run_grid(pool, cfgs, seeds)
    write_csv("E12_congestion_collapse", res, ("policy", "release_size"))
    labs = {"leaky_bucket": "Leaky bucket", "hybrid": f"Hybrid (cap {BASE.gateway.capacity})"}
    rates = [R * 4 for R in Rs]
    fig, axes = plt.subplots(1, 4, figsize=(13, 3.5))
    for ax, (m, t, sc) in zip(axes, [("seat_utilization", "Seats sold (%)", 100),
                                     ("payment_failure_rate", "Payment failure rate (%)", 100),
                                     ("peak_concurrent_payments", "Peak concurrent payments", 1),
                                     ("attempts_per_booking", "Payment attempts per booking", 1)]):
        for pol in labs:
            errline(ax, rates, [res[(pol, R)] for R in Rs], m, POLICY_COLORS[pol], labs[pol], scale=sc)
        ax.set_xscale("log")
        ax.set_xticks(rates, [str(r) for r in rates])
        ax.minorticks_off()
        ax.set_xlabel("release rate (seats/min)")
        ax.set_title(t)
        if m == "peak_concurrent_payments":
            ax.axhline(BASE.gateway.capacity, color=INK2, ls="--", lw=1)
            ax.text(rates[-1], BASE.gateway.capacity + 6, "gateway capacity", color=INK2, fontsize=7.5, ha="right")
    axes[0].legend(fontsize=7.5)
    fig.suptitle("E12 - Congestion collapse of a mistuned leaky bucket (600 seats, 4000 users)",
                 fontweight="bold")
    save(fig, "E12_congestion_collapse.png")
    rows = [[R, R * 4] + [fmt(*agg(res[(pol, R)], "seat_utilization"), 1, True) for pol in labs]
            + [fmt(*agg(res[(pol, R)], "payment_failure_rate"), pct=True) for pol in labs]
            + [fmt(*agg(res[(pol, R)], "peak_concurrent_payments")) for pol in labs]
            + [fmt(*agg(res[(pol, R)], "wait_to_confirm_mean")) for pol in labs] for R in Rs]
    md.append("## E12 - Congestion collapse (600 seats, 4000 users, gateway capacity 25)\n\n")
    md.append(md_table(["R / 15s", "seats/min", "Sold LB", "Sold Hybrid", "Pay failure LB",
                        "Pay failure Hybrid", "Peak conc. LB", "Peak conc. Hybrid",
                        "Mean wait LB (s)", "Mean wait Hybrid (s)"], rows) + "\n")


def export_sample_traces():
    for name, cfg in (("leaky_bucket", leaky_bucket(BASE)), ("virtual_queue", virtual_queue(BASE)),
                      ("open_sale", open_sale(BASE))):
        users = generate_users(cfg.arrivals, 1)
        res = simulate(cfg, users)
        if name == "leaky_bucket":
            save_trace(users, os.path.join(TRACES, "arrival_trace_flash_1000_seed1.csv"))
        export_events(res, os.path.join(TRACES, f"event_log_{name}_seed1.csv"))
        export_users(res, os.path.join(TRACES, f"users_{name}_seed1.csv"))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seeds", type=int, default=20)
    ap.add_argument("--only", default="", help="comma list, e.g. E1,E2")
    args = ap.parse_args()
    for d in (RES, PLOTS, TRACES):
        os.makedirs(d, exist_ok=True)
    seeds = list(range(1, args.seeds + 1))
    md = ["# Experiment results - Leaky-bucket movie booking (auto-generated)\n\n",
          f"Seeds per configuration: {len(seeds)}. Values are mean ± 95% confidence half-width.\n\n"]
    exps = [("E1", e1_policy_comparison), ("E2", e2_release_rate), ("E3", e3_granularity),
            ("E4", e4_payment_reliability), ("E5", e5_demand), ("E6", e6_discipline),
            ("E7", e7_bucket_capacity), ("E8", e8_arrival_patterns), ("E9", e9_hold_timeout),
            ("E10", e10_matched_load), ("E11", e11_latency_robustness), ("E12", e12_congestion_collapse)]
    unknown = set(filter(None, args.only.split(","))) - {n for n, _ in exps}
    if unknown:
        ap.error(f"unknown experiment(s): {', '.join(sorted(unknown))}")
    only = set(filter(None, args.only.split(",")))
    t0 = time.time()
    with Pool() as pool:
        for name, fn in exps:
            if only and name not in only:
                continue
            t = time.time()
            fn(pool, seeds, md)
            print(f"{name} done in {time.time() - t:.1f}s", flush=True)
    export_sample_traces()
    # a partial run must not overwrite the full summary
    out = "summary.md" if not only else f"summary_{'_'.join(sorted(only))}.md"
    with open(os.path.join(RES, out), "w", encoding="utf-8") as f:
        f.write("".join(md))
    print(f"All done in {time.time() - t0:.1f}s -> {os.path.join(RES, out)}")


if __name__ == "__main__":
    main()
