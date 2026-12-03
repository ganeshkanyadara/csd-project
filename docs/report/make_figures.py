"""Build every figure used by report.tex into docs/report/figures/.

    python docs/report/make_figures.py

* Draws the explanatory diagrams (concept, architecture, state machines).
* Runs the real simulator to draw the worked-example timeline and the
  surge-smoothing picture, so those figures always match the code.
* Copies the experiment plots from results/plots/, so this folder is
  self-contained (it can be zipped and compiled on Overleaf as is).
"""
from __future__ import annotations

import os
import shutil
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
FIG = os.path.join(HERE, "figures")
sys.path.insert(0, ROOT)

import matplotlib  # noqa: E402
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
from matplotlib.patches import FancyArrowPatch, FancyBboxPatch, Polygon  # noqa: E402

from leaky_booking import explain  # noqa: E402
from leaky_booking.config import SimConfig, leaky_bucket, open_sale  # noqa: E402
from leaky_booking.engine import simulate  # noqa: E402

# same palette as the experiment plots
BLUE, ORANGE, AQUA, YELLOW = "#2a78d6", "#eb6834", "#1baf7a", "#eda100"
RED, GREY, INK, INK2, LIGHT = "#d03b3b", "#9a9893", "#0b0b0b", "#52514e", "#f1f0ec"
plt.rcParams.update({"font.size": 10, "font.family": "DejaVu Sans", "savefig.bbox": "tight",
                     "savefig.pad_inches": 0.05, "figure.facecolor": "white"})


def box(ax, x, y, w, h, text, fc=LIGHT, ec=INK2, fs=10, bold=False, tc=INK):
    ax.add_patch(FancyBboxPatch((x - w / 2, y - h / 2), w, h, boxstyle="round,pad=0.02,rounding_size=0.08",
                                fc=fc, ec=ec, lw=1.3))
    ax.text(x, y, text, ha="center", va="center", fontsize=fs, color=tc,
            fontweight="bold" if bold else "normal", linespacing=1.25)


def arrow(ax, p, q, text="", color=INK2, rad=0.0, fs=8.5, off=(0, 0), ls="-", ha="center"):
    ax.add_patch(FancyArrowPatch(p, q, arrowstyle="-|>", mutation_scale=13, lw=1.3, color=color,
                                 connectionstyle=f"arc3,rad={rad}", linestyle=ls, shrinkA=2, shrinkB=2))
    if text:
        mx, my = (p[0] + q[0]) / 2 + off[0], (p[1] + q[1]) / 2 + off[1]
        ax.text(mx, my, text, ha=ha, va="center", fontsize=fs, color=color,
                bbox=dict(fc="white", ec="none", pad=1.0))


def canvas(w, h, xlim, ylim):
    fig, ax = plt.subplots(figsize=(w, h))
    ax.set_xlim(*xlim)
    ax.set_ylim(*ylim)
    ax.axis("off")
    return fig, ax


def save(fig, name):
    fig.savefig(os.path.join(FIG, name))
    plt.close(fig)
    print("  wrote", name)


# ---------------------------------------------------------------------------
def fig_concept():
    """Bursty arrivals -> bucket -> constant leak -> smooth load on the bank."""
    fig, ax = canvas(10, 3.6, (0, 10), (0, 3.6))
    rng = np.random.default_rng(3)
    # bursty input
    ax.text(1.1, 3.35, "1. Bursty demand", ha="center", fontweight="bold")
    xs = np.concatenate([rng.normal(0.6, 0.12, 22), rng.normal(1.6, 0.1, 9)])
    ys = rng.uniform(1.0, 2.9, len(xs))
    ax.scatter(xs, ys, s=22, color=ORANGE, zorder=3)
    ax.text(1.1, 0.65, "1000 people click\nin the first minute", ha="center", fontsize=8.5, color=INK2)
    arrow(ax, (2.15, 1.95), (2.9, 1.95))
    # bucket
    ax.text(4.0, 3.35, "2. Bucket = queue", ha="center", fontweight="bold")
    ax.add_patch(Polygon([(3.1, 2.95), (3.35, 0.95), (4.65, 0.95), (4.9, 2.95)], closed=False,
                         fill=False, ec=INK, lw=2))
    ax.add_patch(Polygon([(3.17, 2.45), (3.35, 0.97), (4.65, 0.97), (4.83, 2.45)], fc=BLUE, alpha=0.25, ec="none"))
    for i in range(5):
        for j in range(4):
            ax.scatter(3.55 + j * 0.3, 1.15 + i * 0.27, s=18, color=BLUE, zorder=3)
    ax.text(4.0, 0.55, "users wait in arrival order\n(optional capacity -> overflow)",
            ha="center", fontsize=8.5, color=INK2)
    ax.annotate("", (4.0, 0.3), (4.0, 0.95), arrowprops=dict(arrowstyle="-", color="white"))
    # the leak
    arrow(ax, (4.95, 1.95), (5.9, 1.95), "leak:\nR seats\nevery T s", color=BLUE, off=(0, 0.55))
    ax.text(7.2, 3.35, "3. Constant release", ha="center", fontweight="bold")
    for k in range(5):
        ax.add_patch(FancyBboxPatch((6.05 + k * 0.5, 1.6), 0.36, 0.7, boxstyle="round,pad=0.01",
                                    fc=AQUA, ec="none"))
    ax.text(7.2, 1.2, "batch of R seats is offered to the\nfirst user(s) in the queue whose group fits",
            ha="center", fontsize=8.5, color=INK2)
    arrow(ax, (8.55, 1.95), (9.0, 1.95))
    ax.text(9.45, 3.35, "4. Bank", ha="center", fontweight="bold")
    box(ax, 9.45, 1.95, 0.85, 1.1, "payment\ngateway", fs=8.5)
    ax.text(9.45, 0.9, "steady,\nsafe load", ha="center", fontsize=8.5, color=AQUA, fontweight="bold")
    save(fig, "concept.pdf")


def fig_architecture():
    fig, ax = canvas(10, 5.0, (0, 10), (0, 5))
    box(ax, 1.0, 3.6, 1.5, 0.9, "Users\n(bursty arrivals)", fc="#fde7dc")
    box(ax, 3.7, 3.6, 2.2, 1.1, "Bucket / queue\nFIFO order\noptional capacity", fc="#dbe8f8")
    box(ax, 7.6, 3.6, 2.9, 1.3, "Seat inventory\nLOCKED -> AVAILABLE ->\nHELD -> BOOKED\n(one lock)", fc="#d7f1e6")
    box(ax, 3.7, 1.2, 2.3, 1.1, "Dispatcher\nselect(): first eligible\nuser, fair_eligible", fc=LIGHT)
    box(ax, 7.6, 1.2, 2.5, 1.1, "Payment gateway\nlatency, approvals,\noverload", fc="#fdf1d4")
    box(ax, 7.6, 4.85, 2.3, 0.4, "Release timer: every T s", fc="white", fs=8.5)
    arrow(ax, (1.75, 3.6), (2.6, 3.6), "join")
    ax.text(1.0, 2.75, "bucket full ->\nOVERFLOW", ha="center", fontsize=8, color=RED)
    arrow(ax, (7.6, 4.65), (7.6, 4.27), color=BLUE)
    ax.text(8.95, 4.45, "release(R)", fontsize=8.5, color=BLUE)
    arrow(ax, (3.7, 3.05), (3.7, 1.75), "waiting\nusers", off=(-0.45, 0))
    arrow(ax, (6.15, 3.9), (4.85, 1.75), "AVAILABLE\ncount", off=(-0.05, 0.1))
    arrow(ax, (4.85, 1.2), (6.35, 1.2), "hold(seats)\n+ start payment", off=(0, 0.42))
    arrow(ax, (8.4, 1.75), (8.4, 2.95), "approved & hold live\n-> confirm() = BOOKED", color=AQUA,
          off=(0.95, 0), fs=8)
    arrow(ax, (6.8, 1.75), (6.8, 2.95), "declined / timeout /\nabandoned -> cancel_hold()", color=RED,
          off=(-0.08, -0.22), fs=8, ha="right")
    ax.text(5.6, 0.25, "after every event the dispatcher runs again: freed seats go to the next eligible user",
            ha="center", fontsize=8.5, color=INK2, style="italic")
    save(fig, "architecture.pdf")


def fig_seat_states():
    fig, ax = canvas(10, 2.9, (0, 10), (0, 2.9))
    pts = {"LOCKED": (1.0, 1.5), "AVAILABLE": (3.8, 1.5), "HELD": (6.4, 1.5), "BOOKED": (9.0, 1.5)}
    cols = {"LOCKED": "#e6e5e1", "AVAILABLE": "#c9eedf", "HELD": "#fbe3b0", "BOOKED": "#c8d9f2"}
    for s, (x, y) in pts.items():
        box(ax, x, y, 1.55, 0.62, s, fc=cols[s], bold=True, fs=9.5)
    arrow(ax, (1.8, 1.5), (3.0, 1.5), "release(R)\nevery T s", off=(0, 0.45))
    arrow(ax, (4.6, 1.55), (5.6, 1.55), "hold()\nuser chosen", off=(0, 0.45))
    arrow(ax, (7.2, 1.5), (8.2, 1.5), "confirm()\napproved +\nhold live", off=(0, 0.7), color=AQUA)
    arrow(ax, (6.2, 1.15), (4.0, 1.15), "cancel_hold(): declined, timed out, abandoned",
          rad=-0.35, color=RED, off=(0, -0.62))
    ax.text(9.0, 0.78, "terminal:\nnever undone", ha="center", fontsize=8, color=INK2)
    save(fig, "seat_states.pdf")


def fig_user_states():
    fig, ax = canvas(10, 4.0, (0, 10), (0, 4.0))
    box(ax, 0.9, 2.5, 1.3, 0.55, "arrives", fc="white")
    box(ax, 3.3, 2.5, 1.5, 0.6, "WAITING", fc="#dbe8f8", bold=True)
    box(ax, 6.3, 2.5, 1.4, 0.6, "PAYING", fc="#fbe3b0", bold=True)
    box(ax, 9.0, 2.5, 1.4, 0.6, "BOOKED", fc="#c8d9f2", bold=True)
    box(ax, 0.9, 0.7, 1.4, 0.55, "OVERFLOW", fc="#f6d6d6", fs=9)
    box(ax, 3.3, 0.7, 1.5, 0.55, "ABANDONED", fc="#f6d6d6", fs=9)
    box(ax, 6.3, 0.7, 1.9, 0.55, "PAYMENT_FAILED", fc="#f6d6d6", fs=9)
    box(ax, 9.0, 0.7, 1.4, 0.55, "SOLD_OUT", fc="#f6d6d6", fs=9)
    arrow(ax, (1.55, 2.5), (2.55, 2.5), "queue has room", off=(0, 0.3), fs=8)
    arrow(ax, (0.9, 2.2), (0.9, 1.0), "bucket\nfull", off=(-0.45, 0), fs=8)
    arrow(ax, (4.05, 2.5), (5.6, 2.5), "selected:\nseats HELD", off=(0, 0.3), fs=8)
    arrow(ax, (7.0, 2.5), (8.3, 2.5), "payment\napproved", off=(0, 0.38), fs=8, color=AQUA)
    arrow(ax, (3.3, 2.2), (3.3, 1.0), "patience\nruns out", off=(-0.5, 0), fs=8)
    arrow(ax, (6.3, 2.2), (6.3, 1.0), "failed, no\nretry left", off=(0.6, 0.15), fs=8, color=RED)
    arrow(ax, (5.75, 2.8), (3.9, 2.8), "failed, 1 retry left -> back of queue", rad=0.45, off=(0, 0.5),
          fs=8, color=RED)
    arrow(ax, (3.9, 2.25), (8.4, 0.95), "show sold out /\ngroup can no longer fit", rad=-0.05,
          off=(2.45, 0.05), fs=8, ls="--")
    save(fig, "user_states.pdf")


# ---------------------------------------------------------------------------
def fig_demo_timeline():
    """Gantt chart of the worked example (python -m leaky_booking.explain, seed 4)."""
    cfg = explain.demo_config()
    res = simulate(cfg, explain.demo_users())
    users = res.users
    holds, waiting_from, ends = {}, {}, {}
    marks = []
    for e in res.events:
        t, k, u = e["t"], e["event"], e.get("user")
        if k == "JOIN":
            waiting_from[u] = t
        elif k == "REQUEUE":
            waiting_from[u] = t
            marks.append((u, t, "retry"))
        elif k == "HOLD":
            if u in waiting_from:
                holds.setdefault(u, []).append(("wait", waiting_from.pop(u), t))
            holds.setdefault(u, []).append(("pay", t, None))
        elif k in ("PAYMENT_DECLINED", "HOLD_EXPIRED"):
            kind, s, _ = holds[u][-1]
            holds[u][-1] = (kind, s, t)
            marks.append((u, t, "declined" if k == "PAYMENT_DECLINED" else "expired"))
        elif k == "LATE_PAYMENT_REFUNDED":
            marks.append((u, t, "refund"))
        elif k == "BOOKED":
            kind, s, _ = holds[u][-1]
            holds[u][-1] = (kind, s, t)
            marks.append((u, t, "booked"))
        elif u is not None and k in ("SOLD_OUT", "PAYMENT_FAILED", "ABANDONED"):
            if u in waiting_from:
                holds.setdefault(u, []).append(("wait", waiting_from.pop(u), t))
            marks.append((u, t, "out"))
    fig, ax = plt.subplots(figsize=(10, 4.4))
    order = sorted(users, key=lambda uid: users[uid].arrival)
    ypos = {uid: len(order) - 1 - i for i, uid in enumerate(order)}
    for uid, segs in holds.items():
        for kind, s, e in segs:
            e = e if e is not None else res.end_time
            ax.barh(ypos[uid], e - s, left=s, height=0.5, color=GREY if kind == "wait" else YELLOW,
                    alpha=0.55 if kind == "wait" else 0.95, ec="none")
    style = {"booked": ("*", BLUE, 150), "declined": ("x", RED, 60), "expired": ("X", RED, 60),
             "refund": ("$R$", RED, 90), "retry": ("<", INK2, 30), "out": ("|", INK, 120)}
    for uid, t, kind in marks:
        m, c, s = style[kind]
        ax.scatter(t, ypos[uid], marker=m, color=c, s=s, zorder=4, lw=1.6)
    for t, n in res.releases:
        ax.axvline(t, color=AQUA, lw=1.1, ls=":", zorder=1)
        ax.text(t + 0.4, len(order) - 0.35, f"+{n}", color=AQUA, fontsize=8)
    ax.set_yticks(list(ypos.values()),
                  [f"{explain.name(uid)} ({users[uid].tickets})" for uid in ypos])
    ax.set_xlabel("time (s)   -   dotted lines = a leak of R = 2 seats every T = 10 s")
    ax.set_xlim(-1, res.end_time + 3)
    for s in ("top", "right"):
        ax.spines[s].set_visible(False)
    from matplotlib.lines import Line2D
    from matplotlib.patches import Patch
    ax.legend(handles=[Patch(color=GREY, alpha=0.55, label="waiting in queue"),
                       Patch(color=YELLOW, label="seats held, paying"),
                       Line2D([], [], marker="*", color=BLUE, ls="", ms=11, label="booked"),
                       Line2D([], [], marker="x", color=RED, ls="", ms=7, label="declined"),
                       Line2D([], [], marker="X", color=RED, ls="", ms=7, label="hold expired"),
                       Line2D([], [], marker="$R$", color=RED, ls="", ms=8, label="late approval refunded"),
                       Line2D([], [], marker="|", color=INK, ls="", ms=10, label="leaves (sold out / failed)")],
              loc="upper center", bbox_to_anchor=(0.5, -0.17), ncol=4, frameon=False, fontsize=8.5)
    save(fig, "demo_timeline.pdf")


def fig_smoothing():
    """Arrivals vs. payment starts per 10 s: leaky bucket vs. open sale (seed 1)."""
    base = SimConfig()
    fig, axes = plt.subplots(1, 2, figsize=(10, 3.3), sharey=False)
    bins = np.arange(0, 610, 10)
    for ax, (cfg, title, col) in zip(axes, [(open_sale(base), "Open sale", AQUA),
                                            (leaky_bucket(base, 10, 15.0), "Leaky bucket R=10, T=15 s", BLUE)]):
        res = simulate(cfg, log_events=False)
        arr = [u.arrival for u in res.users.values()]
        starts = [a.start for a in res.attempts]
        ax.hist(arr, bins=bins, color=ORANGE, alpha=0.35, label="users arriving")
        ax.hist(starts, bins=bins, color=col, alpha=0.95, histtype="step", lw=2,
                label="payments started")
        ax.set_title(title, fontweight="bold")
        ax.set_xlabel("time since booking opened (s)")
        ax.set_xlim(0, 600)
        for s in ("top", "right"):
            ax.spines[s].set_visible(False)
        ax.legend(frameon=False, fontsize=8.5)
    axes[0].set_ylabel("count per 10 s")
    save(fig, "smoothing.pdf")


def copy_plots():
    src = os.path.join(ROOT, "results", "plots")
    for f in sorted(os.listdir(src)):
        if f.endswith(".png"):
            shutil.copy2(os.path.join(src, f), os.path.join(FIG, f))
    print("  copied experiment plots from results/plots/")


def main():
    os.makedirs(FIG, exist_ok=True)
    fig_concept()
    fig_architecture()
    fig_seat_states()
    fig_user_states()
    fig_demo_timeline()
    fig_smoothing()
    copy_plots()


if __name__ == "__main__":
    main()
