# Study guide: understand and defend this project in 2 days

This guide is the fastest route through the project. Read it in order: each
step builds on the one before. `docs/REPORT.md` is the full reference; this
guide tells you **what to read, what to run, and what to say**.

| When | Goal | Time |
|---|---|---|
| Day 1, morning | The idea, the vocabulary, and one simulation you can follow by eye | 3 h |
| Day 1, afternoon | The code, in reading order | 4 h |
| Day 2, morning | The experiments and what each one proves | 3 h |
| Day 2, afternoon | Testing, the evaluation demo, and viva questions | 3 h |

Setup once (from the project folder):
```bash
python -m venv .venv
```
```bash
source .venv/bin/activate
```
```bash
pip install -r requirements.txt
```
(On Windows: `.venv\Scripts\activate`.)

---

## DAY 1, MORNING: the idea

### 1. The problem in one paragraph

A blockbuster opens for booking. 1000 people want 200 seats, and most of them
click in the first minute. If every seat is put on sale at once (an **open
sale**), 100+ people try to pay at the same time, the payment gateway is
overloaded, almost half the payments fail, and who gets a seat is mostly luck.

### 2. The solution in one paragraph

Borrow the **leaky bucket** from computer networks. People who arrive go into a
queue (the *bucket*). Seats are not all sold at once: **R seats are released
every T seconds** (the *leak*). Each released seat is offered to the **first
person in the queue whose group fits**. That person's seats are **held** while
they pay. **Only a successful payment books the seat.** If the payment fails or
times out, the seat goes straight back and is offered to the next person.

Because only a few seats are released at a time, only a few people pay at a
time, so the bank is never overloaded, no matter how big the crowd is.

### 3. Vocabulary (learn these exactly)

| Term | Meaning in this project |
|---|---|
| **R** (release size) | seats released per leak, e.g. 10 |
| **T** (release interval) | seconds between leaks, e.g. 15 s. Leak rate = R/T |
| **Bucket / queue** | users waiting in arrival order. Can have a capacity; extra users *overflow* ("try later") |
| **Seat states** | `LOCKED` (not released) → `AVAILABLE` (released) → `HELD` (someone is paying) → `BOOKED` (paid) |
| **Hold timeout** | how long a user may take to pay before the hold expires (120 s in experiments) |
| **Gateway capacity** | payments the bank handles at once without slowing down (25) |
| **Overload** | more payments than capacity → each payment is slower and more likely to fail |
| **Discipline** | rule for *which* waiting user gets released seats. Ours: `fair_eligible` |
| **fair_eligible** | first user in queue whose group fits; but a user skipped 3 times gets seats reserved for them |
| **Late payment** | bank approves *after* the hold expired → **refunded, never booked** |
| **Virtual queue (VQ)** | Sub-theme 1 baseline: all seats open, only G people may pay at once |
| **Open sale (OS)** | no control: all seats open, anyone may pay, random winners |
| **Hybrid** | our improvement: leaky-bucket release **plus** a cap on concurrent payments |
| **Kendall τ** | 1 = seats went exactly in arrival order, 0 = random. Measures order fairness |
| **Jain index** | 1 = everyone waited equally long. Measures equality of waiting times |
| **95% CI** | each number is a mean over 20 random seeds; "± x" is the 95% confidence half-width |

### 4. Watch one simulation (the most important hour)

```bash
python -m leaky_booking.explain
```

This runs the real simulator on a tiny show: **8 seats, 10 customers, R = 2
seats every T = 10 s**, bank answers in ~6 s and approves 75%. Every event is
printed as a sentence with a picture of the seat row:

```
seats [###..###]   # locked   . available   h held (paying)   B booked
```

Read the output top to bottom and find each of these moments. They are the
whole algorithm:

| Moment in the output | Rule it shows |
|---|---|
| `t=0.0 LEAK: the bucket releases 2 seat(s)` | R seats every T seconds |
| `t=1.0 Chen ... (skips Ben: not enough seats for their group yet)` | *first eligible* user: Ben wants 2, only 1 seat is free, so Chen (1) goes first |
| `t=10.0 Ben is first in line ... A3 A6 HELD` | next leak, Ben now fits |
| `t=15.0 Asha's hold EXPIRED (closed the payment page)` | incomplete payment → **no booking**, seat goes back |
| `Asha gets one retry and goes to the BACK of the queue` | retry policy |
| `t=33.6 Gopal's payment #7 is DECLINED` | failed payment → seat to next user (Asha) |
| `t=57.0 Hana's bank approved payment #9 after the hold expired -> REFUNDED` | late approval never books |
| `t=65.7 SOLD OUT` | everyone left is told immediately |

At the end it prints the outcome and **rule checks**: no duplicate booking, no
booking without payment, no booking after hold expiry, etc. All are `PASS`.

Now compare with the uncontrolled design and the virtual queue:
```bash
python -m leaky_booking.explain --policy open_sale
```
```bash
python -m leaky_booking.explain --policy virtual_queue
```
In the open sale, all 8 seats are available at t = 0 and the "peak payments in
progress" line shows **6 payments at once against a bank capacity of 3**. That
is the surge the leaky bucket prevents (it stays at 3). This is the whole
project in miniature.

### 5. Then read
`docs/REPORT.md` sections 1-3 (about 30 min). The diagrams there are the same
rules you just watched.

---

## DAY 1, AFTERNOON: the code, in reading order

About 1 900 lines of Python in total. Read in this order; for each file, the
"must understand" functions are listed, everything else can be skimmed.

| # | File | Must understand | What to remember |
|---|---|---|---|
| 1 | [`models.py`](../leaky_booking/models.py) | `SeatState`, `UserState` | the 4 seat states and the user's final states |
| 2 | [`config.py`](../leaky_booking/config.py) | `SimConfig` fields; `leaky_bucket()`, `hybrid()`, `virtual_queue()`, `open_sale()` at the bottom | the **4 designs differ only in configuration**, they share one engine |
| 3 | [`inventory.py`](../leaky_booking/inventory.py) | `release` (line 107), `hold` (145), `confirm` (165), `cancel_hold` (192) | every change happens **under one lock**; `confirm` refuses if the hold is gone → that is *the* guarantee |
| 4 | [`payment.py`](../leaky_booking/payment.py) | `PaymentGatewayModel.attempt` (31) | log-normal payment time; above capacity: slower × ρ and less likely to succeed |
| 5 | [`engine.py`](../leaky_booking/engine.py) | `run` (115), `_dispatch` (291), `_select` (269), `_on_pay_done` (192), `_on_hold_expire` (219), `_handle_failure` (234) | the simulator (next section) |
| 6 | [`metrics.py`](../leaky_booking/metrics.py) | `consistency_audit` (44), skim `summarize` (77) | how "0 unpaid bookings" is *checked*, not just claimed |
| 7 | [`arrivals.py`](../leaky_booking/arrivals.py) | `generate_users` (33) | flash crowd: 70% arrive in a burst; group sizes 1-4 |
| 8 | [`explain.py`](../leaky_booking/explain.py) | skim | the demo you ran this morning |
| 9 | [`live.py`](../leaky_booking/live.py) + [`app/server.py`](../app/server.py) | `tick` (131), `pay` (151), `_dispatch` (238) | the same rules in real time with threads (the web prototype) |

### How the simulator works (engine.py)

It is a **discrete-event simulation**: instead of ticking a clock every
millisecond, it keeps a priority queue (heap) of future events and jumps from
one event to the next. Six event types:

```
ARRIVAL      a user joins the queue                      -> _on_arrival
RELEASE      the leak: R seats LOCKED -> AVAILABLE       -> _on_release, schedules the next RELEASE at now + T
PAY_DONE     the bank answers (approved or declined)     -> _on_pay_done
HOLD_EXPIRE  the user took longer than the hold timeout  -> _on_hold_expire
ABANDON      a waiting user runs out of patience         -> _on_abandon
LATE_PAYMENT bank approved after the hold expired        -> logged as refunded
```

After every event that could free seats or add users, `_dispatch()` runs:

```
while there are waiting users and AVAILABLE seats (and, for VQ/hybrid, fewer than the cap are paying):
    i = _select()                      # fair_eligible: first user whose group fits
    hold seats for user i              # AVAILABLE -> HELD
    ask the gateway model how long the payment takes and whether it succeeds
    schedule PAY_DONE at now + latency  (or HOLD_EXPIRE if it is too slow / abandoned)
```

When the payment result arrives, `_on_pay_done` calls `inventory.confirm()`
(HELD → BOOKED) on success, or `cancel_hold()` (HELD → AVAILABLE) on failure,
and the user is re-queued if they have a retry left.

**Why events at the same time are ordered** (line 34): payment results come
before releases, which come before arrivals. A freed seat is offered to people
already waiting before a brand-new arrival can grab it.

**Why it is reproducible**: all randomness comes from `random.Random(seed)`, so
the same seed always gives exactly the same run (tested).

---

## DAY 2, MORNING: the experiments

```bash
python experiments/run_experiments.py
```
(about 30 s.) It runs 12 experiments, each with 20 seeds, and writes
`results/summary.md` (tables), `results/plots/*.png` and raw CSVs.
Default scenario: 1000 users, 200 seats, bank capacity 25, payments ~25 s.

Learn **one sentence per experiment**; the numbers are in `results/summary.md`.

| Exp | Question | One-sentence answer |
|---|---|---|
| **E1** | Leaky bucket vs. virtual queue vs. open sale vs. hybrid | LB keeps peak load at 19 (capacity 25) vs. 102 for the open sale, so payment failures stay at 18% instead of 45%; order fairness τ = 0.91 vs. 0.62; the hybrid cuts LB's wait from 177 s to 111 s at the same failure rate |
| **E2** | How fast should it leak? | R ≈ 15-20 seats per 15 s, where peak load just reaches capacity; slower = long waits, faster = it becomes an open sale |
| **E3** | Many small batches or few big ones? | small, frequent batches are smoothest; keep T ≤ the mean payment time |
| **E4** | What if payments are unreliable? | a failed payment's seat goes straight to the next user, so LB sells out faster than VQ when payments fail often |
| **E5** | More demand? | wait levels off at ~175 s however many people come: extra users only lengthen the queue |
| **E6** | Which queue rule? | literal "first eligible" gives groups of 4 **0%** chance; our fair_eligible gives every group size ~10% |
| **E7** | Should the bucket have a size limit? | yes (2-3× seats): losers learn in ~60 s instead of ~260 s, same bookings |
| **E8** | Does arrival pattern matter? | no: LB peak load is ~19 for steady, flash and two-wave demand. Output does not depend on input burstiness |
| **E9** | Hold timeout? | 2-3× mean payment time (~60 s). Shorter times out honest payers; longer lets abandoned holds block seats |
| **E10** | LB vs. VQ at equal load | VQ waits less: it is closed-loop (starts the next payer as soon as one finishes), LB is open-loop (timer) |
| **E11** | Bank becomes slow | LB overloads (55 concurrent, 30% failures at 90 s payments); VQ and hybrid stay at the cap |
| **E12** | Badly tuned LB | collapses: at 160+ seats/min only 24-48% of seats sell, 95%+ payments fail; hybrid sells 100% at every rate |

**The story to tell** (memorise this order): the leaky bucket **solves the
surge** (E1, E8) and is **fair** (E1, E6) → it must be **tuned** (E2, E3, E9)
→ its weakness is that it is **open-loop** (E10, E11, E12) → so we propose the
**hybrid**, which keeps the timed release and adds a concurrency cap (E1, E11, E12).

Spend the rest of the morning looking at `docs/REPORT.md` section 5 (each
experiment with its plot) and section 7 (advantages, limitations, when to use
which design).

---

## DAY 2, AFTERNOON: testing and the evaluation

### 1. The one command for the TA

```bash
python run_all.py
```
In about a minute it runs: all unit tests, 2000 random fuzz configurations,
the narrated demo for all 4 policies, all 12 experiments, and then checks every
assignment requirement against the results. It prints a PASS/FAIL scorecard and
saves it as [`results/VERIFICATION.md`](../results/VERIFICATION.md).
Expected: **14 / 14 checks passed**.

### 2. How the system is tested (know these 5 layers)

| Layer | What | Where |
|---|---|---|
| Unit tests | each seat transition; 60 threads racing for 50 seats never double-book | `tests/test_inventory.py` |
| Behavioural tests | release every T, queue order, failed payment → next user, late payment refunded, etc. | `tests/test_engine.py` |
| Live / API tests | the web prototype with real threads and HTTP calls, malformed input | `tests/test_live.py`, `tests/test_api.py` |
| Regression tests | one per bug found and fixed (REPORT §9.2) | `tests/test_regressions.py` |
| Fuzz testing | thousands of random configs (0 users, 1 seat, bank always fails, ...) checked against every invariant (REPORT §9.1) | `tests/fuzz_harness.py` |

Key point for the viva: we do not just *claim* "no booking without payment".
`metrics.consistency_audit` checks it on **every one of the 2460 experiment
runs** and the fuzz harness checks it on thousands more. The count is always 0.

### 3. A 7-minute evaluation demo

1. (1 min) The problem and the idea: sections 1-2 above.
2. (2 min) `python -m leaky_booking.explain`: scroll through the story, point out a leak, a decline going to the next user, the late refund, and the PASS checks.
3. (1 min) `python app/server.py`, open http://127.0.0.1:5000, click **Spawn booking surge**: seats leak out in batches, amber = paying, dark = booked; the consistency banner stays green.
4. (2 min) Open `results/plots/E1_policy_bars.png` and `E12_congestion_collapse.png`: surge control, fairness, the limitation and the hybrid fix.
5. (1 min) `python run_all.py --skip-experiments` and show 14 / 14 PASS.

### 4. Viva questions and answers

**Q1. Why a leaky bucket?** It turns a bursty input (flash crowd) into a smooth,
constant output (R/T seats per second), so the payment gateway sees a steady
load no matter how many people arrive (E5, E8).

**Q2. How do you guarantee a seat is never booked twice?** All seat changes go
through one `SeatInventory` under one lock. A seat must be HELD by a specific
payment attempt, and `confirm()` checks that this exact attempt still owns the
hold. Tested with 60 racing threads and audited on every simulation run.

**Q3. What if the bank approves after the hold expired?** `confirm()` finds no
live hold and returns `None`; the payment is **refunded**, never booked. The seat
may already belong to someone else (`test_late_payment_is_refunded_not_booked`).

**Q4. What happens to a seat when a payment fails?** `cancel_hold()` puts it
back to AVAILABLE and `_dispatch()` immediately offers it to the next eligible
user in the queue. The failed user may retry once, from the back of the queue.

**Q5. How did you choose R and T?** E2: choose R/T so the *peak* number of
payments in progress is at or just below gateway capacity. By Little's law,
concurrent payments ≈ rate of payment starts × mean payment time. Here that is
R = 15-20 every T = 15 s. E3: keep T ≤ mean payment time so batches stay small.

**Q6. Why not strict FIFO?** Head-of-line blocking: if the first person wants 4
seats and only 2 are free, nobody is served and released seats sit idle.

**Q7. Why not plain "first eligible"?** It starves groups: a single seat always
fits a solo buyer first. In E6, groups of 4 got 0% of seats. `fair_eligible`
lets someone be skipped at most 3 times, then holds seats for them.

**Q8. The open sale has the lowest mean wait. Isn't it better?** Its winners
are random (τ = 0.62), 45% of payments fail, the gateway runs at 4× capacity
(which in reality causes crashes), and each booking needs 1.8 attempts. Its
mean wait is low only because it counts the lucky winners.

**Q9. What is the main weakness of the leaky bucket?** It is open-loop: it
releases on a timer and does not know how busy the bank is. If the bank slows
down, payments pile up (E11), and if R is far too high it collapses (E12).

**Q10. What is congestion collapse (E12)?** Overload makes payments slower, so
they exceed the hold and time out. Each timeout gives the seat to another user,
which adds more load. Almost all payments fail and impatient users leave before
seats are sold.

**Q11. What is your improvement?** The hybrid: leaky-bucket release *plus*
never more than C payments at once (C ≈ gateway capacity). It keeps a
predictable release schedule and cannot overload: 111 s wait vs. 177 s for the
plain bucket in E1, and 100% sold in every E12 scenario.

**Q12. How does this compare with Sub-theme 1 (virtual queue)?** Same
correctness. At equal peak load the virtual queue waits less because it is
closed-loop (E10). The leaky bucket's advantages are a predictable, announceable
schedule and no need for feedback from the bank. The hybrid combines both.

**Q13. Why simulate instead of only building the web app?** A simulation can
run 1000 users × 20 seeds × hundreds of configurations in seconds, reproducibly,
with confidence intervals. The live web prototype shows the same rules work in
real time with real threads.

**Q14. Why 20 seeds and what does "± x" mean?** Each run is random (arrivals,
payment times, failures). We repeat with 20 seeds and report the mean ± the 95%
confidence half-width, so differences larger than the intervals are real, not
luck.

**Q15. What do Kendall τ and the Jain index measure?** τ compares the arrival
order with the booking order (1 = exactly first-come-first-served). Jain's index
is (Σx)² / (n·Σx²) over waiting times (1 = everyone waited equally).

**Q16. How is the payment gateway modelled? Is it realistic?** Log-normal
payment time (mean 25 s), 85% approval, 5% abandon the page. Above capacity
with load ρ: time × ρ, approval × max(0.05, 1 − 0.25(ρ − 1)). It is simplified;
the exact size of E11/E12 depends on it, but the direction (overload → slower
and more failures) is standard.

**Q17. Why does the bucket have a capacity (E7)?** Like a network buffer,
overflow is rejected immediately. With capacity 2-3× seats the same people get
seats, but the rest learn in ~60 s instead of waiting ~4 minutes for nothing.

**Q18. How would you run this in production?** Store seats in a database and
make hold/confirm a transaction with row locks (or a conditional update);
treat payment callbacks as idempotent with the attempt id; keep the queue in
Redis; add authentication for admin actions. The design and rules stay the same.

**Q19. How do you know your tests actually catch bugs?** They did: the deep
test pass found 11 real bugs (REPORT §9.2), e.g. a payment from before a show
reset booking a seat in the new show. Each now has a regression test.

**Q20. What would you do next?** Make the leak adaptive (raise R when payments
are fast, lower it when slow, like TCP's AIMD), which turns the open-loop bucket
into a closed-loop one.

### 5. Cheat sheet (numbers to remember)

| | Leaky bucket | Virtual queue | Open sale | Hybrid |
|---|---|---|---|---|
| Peak concurrent payments (capacity 25) | 19 | 10 | 102 | 20 |
| Payment failure rate | 18% | 18% | 45% | 18% |
| Mean wait to confirmation | 177 s | 194 s | 98 s | 111 s |
| Order fairness (Kendall τ) | 0.91 | 0.94 | 0.62 | 0.88 |
| Duplicate / unpaid bookings | 0 / 0 | 0 / 0 | 0 / 0 | 0 / 0 |

Recommended setting: R = 15-20 every T = 15 s, hold 60 s, fair_eligible,
bucket 2-3× seats, plus a concurrency cap (hybrid).
