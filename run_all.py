"""ONE command that simulates, tests and checks the whole project.

    python run_all.py                      # everything (~1-2 min)
    python run_all.py --skip-experiments   # reuse the CSVs already in results/
    python run_all.py --fuzz 5000          # more random fuzz configurations

Steps
  1. unit / behavioural / concurrency / API / regression tests  (tests/)
  2. randomised fuzz testing of the simulator's invariants       (tests/fuzz_harness.py)
  3. the narrated small simulation and its rule checks           (leaky_booking/explain.py)
  4. all 12 experiments x 20 seeds                                (experiments/run_experiments.py)
  5. every assignment requirement checked against the results    (this file)

It prints a PASS/FAIL scorecard and writes it to results/VERIFICATION.md.
Exit code 0 only if every check passes.
"""
from __future__ import annotations

import argparse
import csv
import glob
import os
import platform
import re
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.abspath(__file__))
RES = os.path.join(ROOT, "results")
sys.path.insert(0, ROOT)

AUDIT_COLS = ("duplicate_allocations", "bookings_without_successful_payment", "bookings_after_hold_expiry",
              "bookings_of_unreleased_seats", "seat_owner_mismatch", "booked_users_wrong_seat_count",
              "unbooked_users_with_seats", "seats_left_held", "invariant_violations")

checks: list = []          # (section, requirement, passed, evidence)


def check(section: str, requirement: str, passed: bool, evidence: str) -> None:
    checks.append((section, requirement, bool(passed), evidence))
    print(f"  [{'PASS' if passed else 'FAIL'}] {requirement}\n         {evidence}")


def run(args: list, timeout: int = 1200) -> tuple:
    t = time.time()
    p = subprocess.run([sys.executable] + args, cwd=ROOT, capture_output=True, text=True, timeout=timeout)
    return p.returncode, p.stdout + p.stderr, time.time() - t


def load(name: str, *keys: str) -> dict:
    """Summary CSV -> {key tuple (as strings): row}."""
    with open(os.path.join(RES, f"{name}_summary.csv"), newline="", encoding="utf-8") as f:
        return {tuple(r[k] for k in keys): r for r in csv.DictReader(f)}


def v(row: dict, metric: str) -> float:
    return float(row[f"{metric}_mean"])


# ---------------------------------------------------------------------------
def step_tests() -> None:
    print("\n[1/5] Unit, behavioural, concurrency, API and regression tests")
    code, out, dt = run(["-m", "unittest", "discover", "-s", "tests", "-t", "."])
    m = re.search(r"Ran (\d+) tests?", out)
    n = int(m.group(1)) if m else 0
    ok = code == 0 and re.search(r"^OK", out, re.M) is not None
    check("Testing", "All automated test cases pass", ok and n > 0,
          f"{n} tests ran in {dt:.0f}s, result: {'OK' if ok else 'FAILED'}")
    if not ok:
        print(out[-3000:])


def step_fuzz(n: int) -> None:
    print(f"\n[2/5] Fuzz testing: {n} random configurations (extreme ones included)")
    code, out, dt = run(["tests/fuzz_harness.py", str(n)])
    m = re.search(r"(\d+) random configurations, (\d+) with invariant violations", out)
    bad = int(m.group(2)) if m else -1
    check("Testing", "No invariant is ever violated on random configurations", code == 0 and bad == 0,
          f"{n} random configs, {bad} with violations ({dt:.0f}s); checks double booking, unpaid booking, "
          "booking after hold expiry, release <= R per T, concurrency cap, terminal states, ...")


def step_explain() -> None:
    print("\n[3/5] Narrated small simulation (python -m leaky_booking.explain) for every policy")
    fails = []
    for pol in ("leaky_bucket", "hybrid", "virtual_queue", "open_sale"):
        code, out, _ = run(["-m", "leaky_booking.explain", "--policy", pol])
        if code != 0 or "[FAIL]" in out or "[PASS]" not in out:
            fails.append(pol)
    check("Testing", "Step-by-step demo obeys every rule for all 4 policies", not fails,
          "rule checks all PASS" if not fails else f"failed for: {', '.join(fails)}")


def step_experiments(skip: bool) -> None:
    print("\n[4/5] Experiments E1-E12 (20 seeds each)")
    if skip:
        print("  skipped: using the CSVs already in results/")
        return
    code, out, dt = run(["experiments/run_experiments.py"])
    n_png = len(glob.glob(os.path.join(RES, "plots", "*.png")))
    check("Simulation", "All 12 experiments run and produce CSVs, plots and summary.md", code == 0,
          f"finished in {dt:.0f}s, {n_png} plots in results/plots/")
    if code != 0:
        print(out[-3000:])


def step_requirements() -> None:
    print("\n[5/5] Assignment requirements checked against the simulation results")
    from leaky_booking.config import SimConfig, leaky_bucket
    from leaky_booking.engine import simulate
    from leaky_booking.metrics import summarize

    base = SimConfig()
    cap = base.gateway.capacity

    # R1 - fixed release schedule
    res = simulate(leaky_bucket(base, 10, 15.0), log_events=False)
    gaps = [b[0] - a[0] for a, b in zip(res.releases, res.releases[1:])]
    ok = all(n <= 10 for _, n in res.releases) and all(abs(g - 15.0) < 1e-9 for g in gaps)
    check("Requirement", "R1  Release a fixed R seats every T seconds",
          ok, f"R=10, T=15s: {len(res.releases)} releases, sizes {sorted({n for _, n in res.releases})}, "
              f"gaps {min(gaps):g}-{max(gaps):g}s, {sum(n for _, n in res.releases)} seats in total")

    # R2 - confirmed only after successful payment, over EVERY simulated run
    runs = bad = 0
    for path in sorted(glob.glob(os.path.join(RES, "E*_raw.csv"))):
        with open(path, newline="", encoding="utf-8") as f:
            for r in csv.DictReader(f):
                runs += 1
                bad += sum(int(float(r[c])) for c in AUDIT_COLS if r.get(c) not in (None, ""))
    check("Requirement", "R2  A seat is booked only after successful payment; failed/incomplete payments never book",
          runs > 0 and bad == 0,
          f"audited {runs} simulation runs from all experiments: {bad} duplicate / unpaid / "
          f"after-expiry / unreleased-seat bookings")

    e1 = load("E1_policy_comparison", "policy")
    lb, vq, os_, hy = (e1[(p,)] for p in ("leaky_bucket", "virtual_queue", "open_sale", "hybrid"))

    # R3 - queue order
    check("Requirement", "R3  Users are served in queue order (first eligible user)",
          v(lb, "kendall_tau_arrival_vs_booking") >= 0.85 > v(os_, "kendall_tau_arrival_vs_booking"),
          f"Kendall tau (1 = perfect arrival order): leaky bucket {v(lb, 'kendall_tau_arrival_vs_booking'):.3f}, "
          f"open sale {v(os_, 'kendall_tau_arrival_vs_booking'):.3f}")

    # G1 - surge control
    check("Goal", "G1  Controls demand over time and reduces surges",
          v(lb, "peak_concurrent_payments") <= cap < v(os_, "peak_concurrent_payments")
          and v(lb, "overloaded_attempt_share") == 0,
          f"peak concurrent payments: leaky bucket {v(lb, 'peak_concurrent_payments'):.1f} vs open sale "
          f"{v(os_, 'peak_concurrent_payments'):.1f} (bank capacity {cap}); payment failures "
          f"{v(lb, 'payment_failure_rate'):.1%} vs {v(os_, 'payment_failure_rate'):.1%}")

    # G2 - waiting time evaluated
    check("Goal", "G2  Waiting times are measured and compared",
          all(v(r, "wait_to_confirm_mean") > 0 for r in (lb, vq, os_, hy)),
          f"mean wait to confirmation: leaky bucket {v(lb, 'wait_to_confirm_mean'):.0f}s, virtual queue "
          f"{v(vq, 'wait_to_confirm_mean'):.0f}s, open sale {v(os_, 'wait_to_confirm_mean'):.0f}s, "
          f"hybrid {v(hy, 'wait_to_confirm_mean'):.0f}s (P95 also in results/summary.md)")

    # G3 - allocation efficiency
    check("Goal", "G3  Seat-allocation efficiency: every seat is sold",
          v(lb, "seat_utilization") >= 0.999,
          f"seat utilisation {v(lb, 'seat_utilization'):.1%}; idle released seat-seconds while users "
          f"wait {v(lb, 'idle_seat_seconds_with_demand'):.0f} (virtual queue {v(vq, 'idle_seat_seconds_with_demand'):.0f})")

    # G4 - fairness
    e6 = load("E6_discipline", "discipline")
    fair = [v(e6[("fair_eligible",)], f"success_rate_group_{g}") for g in (1, 2, 3, 4)]
    first4 = v(e6[("first_eligible",)], "success_rate_group_4")
    check("Goal", "G4  Fairness: order is respected and no group size is starved",
          min(fair) > 0.05 and first4 < min(fair),
          f"success by group size 1-4 with fair_eligible: {', '.join(f'{x:.1%}' for x in fair)}; "
          f"plain first-eligible gives groups of 4 only {first4:.1%}; Jain index {v(lb, 'jain_wait_to_confirm'):.3f}")

    # Improvement - hybrid
    check("Analysis", "A1  Proposed hybrid improves on the plain leaky bucket",
          v(hy, "wait_to_confirm_mean") < v(lb, "wait_to_confirm_mean")
          and v(hy, "peak_concurrent_payments") <= cap
          and v(hy, "payment_failure_rate") <= v(vq, "payment_failure_rate") + 0.02,
          f"hybrid wait {v(hy, 'wait_to_confirm_mean'):.0f}s vs {v(lb, 'wait_to_confirm_mean'):.0f}s, "
          f"peak {v(hy, 'peak_concurrent_payments'):.0f} <= {cap}, failures {v(hy, 'payment_failure_rate'):.1%}")

    # Limitation - collapse of a mistuned bucket, fixed by the hybrid
    e12 = load("E12_congestion_collapse", "policy", "release_size")
    rs = sorted({int(k[1]) for k in e12})
    lb_fast = v(e12[("leaky_bucket", str(rs[-1]))], "seat_utilization")
    hy_min = min(v(e12[("hybrid", str(r))], "seat_utilization") for r in rs)
    check("Analysis", "A2  Limitation demonstrated: a too-fast bucket collapses, the hybrid does not",
          lb_fast < 0.6 and hy_min >= 0.99,
          f"R={rs[-1]}/15s: leaky bucket sells {lb_fast:.0%} of seats, hybrid sells >= {hy_min:.0%} at every R")

    # Reproducibility
    a = summarize(simulate(leaky_bucket(base, 10, 15.0), log_events=False))
    b = summarize(simulate(leaky_bucket(base, 10, 15.0), log_events=False))
    check("Testing", "Simulations are reproducible (same seed gives the same result)", a == b,
          f"two runs with seed 1: {'identical' if a == b else 'DIFFERENT'} metrics ({len(a)} values)")


def write_report(elapsed: float) -> str:
    passed = sum(c[2] for c in checks)
    lines = ["# Verification scorecard (auto-generated by `python run_all.py`)\n",
             f"Generated {time.strftime('%Y-%m-%d %H:%M')} on {platform.system()} / Python "
             f"{platform.python_version()} in {elapsed:.0f}s.\n",
             f"**{passed} / {len(checks)} checks passed.**\n",
             "| # | Area | Check | Result | Evidence |", "|---|---|---|---|---|"]
    for i, (sec, req, ok, ev) in enumerate(checks, 1):
        lines.append(f"| {i} | {sec} | {req} | {'PASS' if ok else '**FAIL**'} | {ev.replace('|', '/')} |")
    lines += ["", "Where to look next:",
              "- `results/summary.md`: every experiment table (mean ± 95% CI over 20 seeds)",
              "- `results/plots/`: the figures; `results/traces/`: raw event logs of single runs",
              "- `docs/REPORT.md`: design, results and analysis; `docs/STUDY_GUIDE.md`: how it all works", ""]
    path = os.path.join(RES, "VERIFICATION.md")
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))
    return path


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--skip-experiments", action="store_true", help="reuse existing results/ CSVs")
    ap.add_argument("--fuzz", type=int, default=2000, help="number of random fuzz configurations")
    a = ap.parse_args()
    t0 = time.time()
    print("Leaky-bucket movie booking: full simulation + test run")
    step_tests()
    step_fuzz(a.fuzz)
    step_explain()
    step_experiments(a.skip_experiments)
    if not glob.glob(os.path.join(RES, "E1_policy_comparison_summary.csv")):
        check("Simulation", "Experiment results exist", False, "run without --skip-experiments first")
    else:
        step_requirements()
    path = write_report(time.time() - t0)
    passed = sum(c[2] for c in checks)
    print(f"\n{'=' * 70}\n  {passed} / {len(checks)} checks passed in {time.time() - t0:.0f}s"
          f"\n  scorecard written to {os.path.relpath(path, ROOT)}\n{'=' * 70}")
    return 0 if passed == len(checks) else 1


if __name__ == "__main__":
    sys.exit(main())
