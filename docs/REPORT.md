# Leaky-Bucket Based Movie Ticket Booking
### CSD Project - Theme: Booking - Sub-theme 3

> **Reproduce everything with one command:** `python run_all.py` runs all tests,
> fuzzing, the narrated demo and all 12 experiments, then checks every
> requirement against the results (scorecard: [`results/VERIFICATION.md`](../results/VERIFICATION.md)).
> A step-by-step walkthrough of one small simulation: `python -m leaky_booking.explain`.
> New to the project? Start with [`STUDY_GUIDE.md`](STUDY_GUIDE.md).
>
> **Live website:** http://10.1.75.79:3500 · **Source code:** https://github.com/ganeshkanyadara/csd-project

---

## 1. Problem and objective

When booking opens for a popular movie show, thousands of people try to buy
a few hundred seats within seconds. Opening every seat at once creates a surge
on the booking servers and the payment gateway. Payments then slow down, fail
and time out, seats get stuck on unpaid holds, and who gets a seat is mostly
luck.

**Sub-theme 3** asks for a booking system inspired by the **leaky bucket**
algorithm from computer networks:

* a **fixed number of seats is released at fixed time intervals** (R seats every T seconds);
* users are **served in queue order**;
* a released seat goes to the **first eligible user who successfully pays for it**;
* *(common requirement for sub-themes 1-3)* a seat is **confirmed only after successful payment**;
  failed or incomplete payments never produce a booking.

The goals are to **control demand over time, flatten request surges**, and
measure the resulting **waiting times, seat-allocation efficiency and fairness**.
We apply this to a movie show: 200 seats in three price categories (Recliner
₹400, Prime ₹250, Classic ₹150) with group bookings of 1-4 tickets.

Because this is a *comparative* design exercise, the leaky bucket is evaluated
against two reference designs on the same simulator, trace generator and metrics:

| Design | Description |
|---|---|
| **Leaky bucket (LB)** - *this sub-theme* | R seats every T seconds; queue order; seats held while a user pays |
| **Virtual queue (VQ)** - Sub-theme 1 | all seats open; G payment gateways; the next user moves to a gateway when one frees up |
| **Open sale (OS)** - uncontrolled baseline | all seats open; whoever happens to click first gets them; no limit on concurrent payments |
| **Hybrid LB** - *our proposed improvement* | leaky-bucket release plus a cap on concurrent payments (Section 7.4) |

---

## 2. Mapping the leaky bucket onto ticket booking

| Network leaky bucket | Booking system |
|---|---|
| Packets arriving in bursts | Users arriving in a flash crowd when booking opens |
| Bucket (finite buffer) | Virtual waiting queue, optional capacity `bucket_capacity` |
| Overflow -> packet dropped | Queue full -> user turned away immediately ("try later") |
| Constant leak rate | **R seats released every T seconds** (rate = R/T seats/s) |
| Packet leaves the bucket and is transmitted | User at the queue head is offered the released seats and starts paying |
| Smoothed output traffic | Smoothed load on the payment gateway |

The leak can be seen in two equivalent ways: seats leak out of the locked
inventory at a constant rate, and *because* each released seat pulls one user out
of the queue, users leak out of the bucket at the same constant rate.

---

## 3. System design

### 3.1 Architecture

```
            +--------------------+   R seats every T s    +--------------------------+
 users ---> |  Bucket / queue    |  <-------------------- |  Seat inventory          |
 (bursty)   |  (FIFO, optional   |                        |  LOCKED->AVAILABLE->     |
  overflow<-|   capacity)        | --- first eligible --> |  HELD->BOOKED (one lock) |
            +--------------------+     user gets a hold   +------------+-------------+
                                              |                        ^
                                              v                        | confirm only on
                                     +-----------------+   approved    | approved payment
                                     | Payment gateway |---------------+ with a live hold
                                     | (latency, fail, |   declined / timeout / abandoned
                                     |  overload)      |---> cancel hold -> seats back to
                                     +-----------------+     AVAILABLE -> next user in queue
```

### 3.2 Seat state machine (`leaky_booking/inventory.py`)

```
LOCKED --release(R)--> AVAILABLE --hold(user,k)--> HELD --confirm(approved, hold live)--> BOOKED
                           ^                         |
                           +---- cancel_hold --------+   (declined / timeout / abandoned)
```

* Every transition happens under **one re-entrant lock**, and the same class is
  used by the simulator and by the multi-threaded web server.
* `confirm()` checks that the hold **still belongs to the paying attempt**. A
  payment approved after its hold expired returns `None`, and the caller
  **refunds** it. This is how a late payment is prevented from booking a seat
  that was already given to someone else.
* `check_invariants()` checks: no seat in the booking log twice, no seat held by
  two attempts, every BOOKED seat has a payment reference, and the state counters
  agree with the actual seat states.
* Group requests get **adjacent seats in one row** when possible, otherwise the
  best-ranked individual seats.

### 3.3 User life-cycle

```
arrive --(bucket full)--> OVERFLOW
   |
   v
WAITING --(patience runs out)--> ABANDONED
   |  ^
   |  +---- payment failed, retries left -> back of the queue
   v
PAYING --(approved)--> BOOKED
   |--(failed, no retries left)--> PAYMENT_FAILED
   +--(no seats can ever satisfy the request)--> SOLD_OUT
```

### 3.4 Allocation algorithm (one dispatch round)

```
on RELEASE (every T seconds):   inventory.release(R); dispatch()
on ARRIVAL:                     reject if sold out / bucket full; else enqueue; dispatch()
on PAYMENT result / HOLD expiry:
    approved & hold live -> confirm seats (BOOKED)
    otherwise            -> cancel hold (seats back to AVAILABLE),
                            requeue user if retries remain
    dispatch()

dispatch():
    drop waiting users whose group can no longer fit in the unbooked seats (SOLD_OUT)
    while queue not empty and AVAILABLE seats > 0 and (no cap or active payments < cap):
        i = select(queue, available)          # discipline, see below
        if i is None: break
        hold seats for queue[i]; start payment; schedule PAY_DONE or HOLD_EXPIRE
```

**Who is the "first eligible user"?** A released batch may be smaller than a
group's request (e.g. 2 seats left, head of the queue wants 4). We implemented
and compared four disciplines:

| Discipline | Rule | Problem |
|---|---|---|
| `fifo` | only the head of the queue may be served | head-of-line blocking: released seats sit idle while the head waits for enough seats |
| `first_eligible` | first user in queue order whose request fits | **starves large groups**: single-ticket users always fit first |
| **`fair_eligible`** (default) | like `first_eligible`, but once a user has been bypassed `max_bypass`=3 times, seats are **held back** until that user fits | none significant (see E6) |
| `random` | random eligible user (models the open-sale scramble) | ignores arrival order |

### 3.5 Payment gateway model (`leaky_booking/payment.py`)

* Payment time is log-normal: mean 25 s, coefficient of variation 0.5. This covers the user typing card or UPI details plus the bank.
* Approval probability is 0.85; 5% of users abandon the payment page, which is an incomplete payment.
* Capacity is 25 concurrent payments. Above that, with load ρ = active/capacity, latency is multiplied by ρ and the approval probability by `max(0.05, 1 − 0.25(ρ−1))`. This is a simple congestion model: overload makes payments both **slower** and **more likely to fail**.
* Seat hold timeout is 120 s. A payment slower than the hold times out, and if the bank later approves it, it is **refunded**.

### 3.6 Demand model (`leaky_booking/arrivals.py`)

* **Flash crowd** (default): 1000 users, 70% arriving in an exponential burst
  (mean 45 s) right after booking opens, the rest spread uniformly over 10 minutes.
* Also **Poisson** (steady), **waves** (two surges), and **trace replay** from CSV.
* Group sizes are 1/2/3/4 tickets with probabilities 35/45/10/10%.
* User patience is exponential with mean 15 minutes; an impatient user leaves the queue.

### 3.7 Metrics (`leaky_booking/metrics.py`)

| Category | Metrics |
|---|---|
| Waiting | wait to confirmation (mean, median, p95, max); wait to first offer; **time until a rejected user learns they lost** |
| Allocation efficiency | seats sold / utilisation, sell-out time, payment attempts per booking, payment failure rate, wasted hold seat-seconds, **idle released seat-seconds while users wait** |
| Surge control | peak concurrent payments, share of payments started while the gateway was overloaded, peak payment starts per 10 s, coefficient of variation of the payment rate |
| Fairness | **Kendall τ** between arrival order and booking order (1 = perfect FIFO), number of overtakes, **Jain index** of waiting times, success probability by arrival decile and by group size |
| Consistency | duplicate allocations, bookings without a successful payment, booked users with the wrong seat count, invariant violations (all must be 0) |

Every experiment is run with **20 independent seeds**; tables report the mean ± 95% confidence half-width.
Full tables: [`results/summary.md`](../results/summary.md); raw data: `results/E*_raw.csv`.

---

## 4. Implementation summary

| Component | File | Notes |
|---|---|---|
| Discrete-event simulator | `engine.py` | heap of events; same-time order: payment results, then releases, then arrivals |
| Seat inventory | `inventory.py` | thread-safe; shared by the simulator and the live server |
| Live service | `live.py` | wall-clock ticker; bank calls run **outside** the lock so many users pay at once; late approvals are refunded |
| Web prototype | `app/server.py`, `app/templates/index.html` | live seat map, queue position, hold countdown, mock pay/fail buttons, bot surges, live consistency check |
| Narrated demo | `explain.py` | 8 seats, 10 named customers; every event printed as a sentence with a seat picture, then the rule checks |
| Experiments | `experiments/run_experiments.py` | 12 experiments, multiprocessing, CSV + PNG + Markdown output |
| Tests | `tests/` | 60 tests + randomised fuzz harness (see Section 9) |
| One-command verification | `run_all.py` | tests + fuzz + demo + experiments + requirement checks → `results/VERIFICATION.md` |

---

## 5. Results

### E1 - Leaky bucket vs. baselines (and the hybrid) under a flash crowd

![E1](../results/plots/E1_policy_bars.png)
![E1 time series](../results/plots/E1_timeseries.png)

| Metric | Leaky bucket (R=10, T=15 s) | Virtual queue (G=10) | Open sale | Hybrid (R=20, T=15 s, cap 20) |
|---|---|---|---|---|
| Mean wait to confirmation (s) | 177.0 ± 2.5 | 193.9 ± 9.4 | 98.1 ± 6.1 | 110.7 ± 4.6 |
| P95 wait to confirmation (s) | 314.9 ± 7.9 | 362.5 ± 18.2 | 226.4 ± 14.3 | 204.2 ± 13.1 |
| Sell-out time (s) | 447 | 473 | 383 | 327 |
| Seat utilisation | 100% | 100% | 100% | 100% |
| Payment failure rate | **18.3%** | 18.4% | 44.9% | 18.4% |
| Payment attempts per booking | **1.23** | 1.23 | 1.83 | 1.23 |
| Peak concurrent payments (capacity 25) | **19.4** | 10.0 | 102.2 | 20.0 |
| Payments started while gateway overloaded | **0%** | 0% | 82.4% | 0% |
| Late payments refunded | 0.05 | 0.05 | 5.2 | 0.05 |
| Wasted hold (seat-s) | 2 466 | 2 441 | 12 141 | 2 419 |
| Idle released seat-s while users wait | **45** | 31 685 | 0 | 1 836 |
| Kendall τ (arrival vs booking order) | 0.911 | 0.937 | 0.617 | 0.878 |
| Jain index of waiting times | **0.782** | 0.751 | 0.662 | 0.764 |
| Duplicate allocations / unpaid bookings | **0 / 0** | 0 / 0 | 0 / 0 | 0 / 0 |

**Observations**
* The **leaky bucket keeps the gateway below capacity** during the surge (peak
  19.4 vs. 102 for the open sale). As a result, payment failures stay at the
  natural 18% instead of 45%, and late-payment refunds almost disappear.
* The open sale has the shortest wait *for the users who win*, but its winners
  are largely random (τ = 0.62 vs. 0.91), each booking needs 1.8 payment
  attempts, and seats spend 5× longer stuck on doomed holds. In a real system
  this level of overload would also cause server errors and crashes, which the
  model does not include.
* Against the virtual queue at R=10 / G=10, the leaky bucket has slightly lower
  waits, because it lets more payments run at once (19 vs. 10). This is **not**
  a like-for-like comparison: E10 compares the two at equal load.
* With all designs, every seat is sold and **no seat is ever booked twice
  or without a payment**.
* The **hybrid** (our proposal, Section 7.4) leaks twice as fast (R=20) but never
  lets more than 20 payments run at once. It cuts the mean wait from 177 s to
  111 s and the P95 wait from 315 s to 204 s, keeps the 18% failure rate, and
  stays below gateway capacity. The cost is a small drop in order fairness
  (τ 0.88 vs. 0.91) and some released seats waiting for a free payment slot.

![E1 fairness](../results/plots/E1_fairness_deciles.png)

The decile chart shows *who* gets seats. Under both queue-based designs the
earliest 10-20% of arrivals get essentially all the seats, and later arrivals
get none. Under the open sale, seats are spread across arrival times by luck.

### E2 - How fast should the bucket leak? (T = 15 s, R varied)

![E2](../results/plots/E2_release_rate.png)

| R | seats/min | Mean wait (s) | Time to rejection (s) | Payment failure | Peak concurrent | Sell-out (s) |
|---|---|---|---|---|---|---|
| 2 | 8 | 764.8 | 1350.8 | 18.1% | 6.3 | 1561 |
| 6 | 24 | 273.7 | 422.7 | 18.4% | 13.2 | 616 |
| 10 | 40 | 177.0 | 264.0 | 18.3% | 19.4 | 447 |
| **15** | **60** | **125.7** | **196.4** | **18.6%** | **25.4** | **351** |
| 20 | 80 | 102.9 | 182.2 | 19.0% | 33.0 | 327 |
| 30 | 120 | 88.7 | 155.9 | 24.1% | 48.4 | 289 |
| 50 | 200 | 87.4 | 161.3 | 33.1% | 73.0 | 299 |
| 200 | 800 | 92.9 | 181.9 | 42.3% | 102.2 | 326 |

The release rate is **the** design parameter, and the trade-off is clear:

* **Too slow** (R ≤ 6): the gateway is mostly idle, waits are long, and users
  who will not get a seat wait up to 20 minutes to find out.
* **Too fast** (R ≥ 30): the bucket stops smoothing anything and behaves like
  an open sale. Concurrency exceeds capacity and payment failures double. Waits
  stop improving because the extra seats are wasted on failing payments.
* **Sweet spot**: R ≈ 15-20 per 15 s, where the peak gateway load is just at
  capacity. A useful rule of thumb from Little's law:
  *mean concurrent payments ≈ (R/T ÷ mean seats per user) × mean payment time × attempts per booking*.
  Choose R/T so that the **peak**, which sits well above the mean because seats
  arrive in batches, stays at or below gateway capacity. Here that means R/T ≈ 1 seat/s.

### E3 - Burst granularity at the same average rate (40 seats/min)

![E3](../results/plots/E3_granularity.png)

| R / T | Peak concurrent | Peak starts / 10 s | Rate CV | Mean wait (s) | Payment failure |
|---|---|---|---|---|---|
| 1 / 1.5 s | 18.0 | 7.3 | 0.65 | 181.0 | 18.3% |
| 5 / 7.5 s | 18.1 | 7.9 | 0.66 | 178.9 | 18.2% |
| 10 / 15 s | 19.4 | 8.7 | 0.95 | 177.0 | 18.3% |
| 40 / 60 s | 26.9 | 23.6 | 2.04 | 153.8 | 18.5% |
| 100 / 150 s | 54.4 | 53.4 | 2.91 | 120.9 | 24.9% |

Small, frequent batches give the smoothest load. Large, rare batches recreate
a mini flash crowd at every release: peak starts rise from 7 to 53 per 10 s and
the gateway overloads. Large batches look better on mean wait only because they
hand out seats early in big chunks, and they pay for it in failures. Guideline:
**keep T at or below the mean payment time** (about 25 s here).

### E4 - Unreliable payments

![E4](../results/plots/E4_payment_reliability.png)

When payments fail more often, the leaky bucket and the virtual queue need the
same number of attempts per booking (2.08 at p = 0.5). The leaky bucket sells
out faster at low reliability (539 s vs. 788 s at p = 0.5). A failed payment
immediately frees a seat to the next user, and the bucket keeps adding seats on
schedule, whereas the virtual queue's throughput is limited by its fixed number
of gateways. The open sale suffers most: 5.6 attempts per booking and the
slowest sell-out (938 s at p = 0.5), because failures cascade under overload.

### E5 - Scaling with demand

![E5](../results/plots/E5_demand.png)

Once demand exceeds supply (≥ 200 users), the leaky bucket's mean wait
**levels off at about 175 s no matter how many more people arrive**. The bucket
caps the service rate, so extra users only make the queue longer and are told
"sold out", without hurting the users being served. The same is true for the
virtual queue. Under-subscribed shows (100 users) reach 91% utilisation, the
same as the baselines.

### E6 - Queue discipline with group bookings (R = 3, T = 6 s)

![E6](../results/plots/E6_discipline.png)

| Discipline | 1 ticket | 2 tickets | 3 tickets | 4 tickets | Kendall τ | Idle seat-s while users wait |
|---|---|---|---|---|---|---|
| fifo | 11.0% | 10.1% | 10.1% | 10.1% | 0.944 | 320 |
| first_eligible | 16.3% | 12.0% | 11.7% | **0.0%** | 0.844 | 0 |
| **fair_eligible** | 11.2% | 10.0% | 10.1% | **10.1%** | 0.921 | 209 |
| random | 25.3% | 10.2% | 6.5% | 0.0% | 0.270 | 0 |

This was the most important design finding. With small batches, a literal
"first eligible user" rule **completely starves families of four**: a single
seat is always given to a solo buyer first. Strict FIFO is fair but leaves
released seats idle. Our **fair_eligible** rule (bypass limit 3) gives every
group size the same chance and keeps ordering close to FIFO, with 35% less idle
time than strict FIFO. It is the default for all other experiments.

### E7 - Finite bucket (queue capacity)

![E7](../results/plots/E7_bucket_capacity.png)

A bounded bucket, as in real leaky buckets, **does not change who gets the
seats** (≈104 users booked at every capacity). It changes how rejected users
are treated. With capacity 50, 720 of the 1000 users are told "full, try later"
immediately, and rejected users learn the outcome in 64 s instead of 264 s,
with far fewer abandonments (22 vs. 253). An unbounded bucket wastes the time
of hundreds of people who never had a chance. A capacity of 2-3× the number of
seats is a reasonable default.

### E8 - Arrival patterns

![E8](../results/plots/E8_arrival_patterns.png)

The leaky bucket's peak gateway load is **the same for steady, flash and
two-wave demand** (≈19). Its output does not depend on the input burstiness,
which is exactly what a leaky bucket is meant to do. The open sale's peak load
rises from 65 (steady) to 102 (flash crowd).

### E9 - Seat hold timeout (15% of users abandon the payment page)

![E9](../results/plots/E9_hold_timeout.png)

| Hold (s) | Payment failure | Late refunds | Wasted hold seat-s | Sell-out (s) |
|---|---|---|---|---|
| 30 | 46.5% | 37.5 | 4 892 | 418 |
| **60** | **28.5%** | 2.3 | **3 682** | **415** |
| 120 | 27.0% | 0.05 | 5 759 | 510 |
| 480 | 27.3% | 0 | 20 383 | 1213 |

A hold that is too short times out honest payers (46% failures and many
refunds). A hold that is too long lets abandoned sessions lock seats for minutes
(sell-out takes 3× longer). The best value is about **2-3× the mean payment time**.

### E10 - Matched-load comparison: leaky bucket vs. virtual queue

![E10](../results/plots/E10_matched_load.png)

Plotting mean wait against **peak gateway load** for every R (leaky bucket) and
G (virtual queue) shows that, for the same peak load, the **virtual queue waits
less**. For example, LB R=6 peaks at 13 concurrent payments with a 274 s mean
wait, while VQ G=15 peaks at 15 with a 131 s wait. The leaky bucket is
*open-loop*: it releases on a timer and cannot react when a payment finishes
early, so to stay safe at its peaks it must run below capacity on average. The
virtual queue is *closed-loop* (self-clocking, like TCP's ACK clocking): a new
user starts as soon as a gateway frees up.

### E11 - What if the bank becomes slow? (open loop vs. closed loop)

![E11](../results/plots/E11_latency_robustness.png)

| Mean payment time | Peak conc. LB | Peak conc. VQ | Peak conc. Hybrid | Pay fail LB | Pay fail Hybrid | Wait LB | Wait VQ | Wait Hybrid |
|---|---|---|---|---|---|---|---|---|
| 10 s | 12.5 | 20 | 18.7 | 18.2% | 18.5% | 158 s | 43 s | 84 s |
| 40 s | 25.8 | 20 | 20 | 18.5% | 18.7% | 194 s | 154 s | 160 s |
| 90 s | **55.0** | 20 | 20 | **30.4%** | 18.6% | 333 s | 353 s | 357 s |

A pure leaky bucket is tuned for **one assumed payment time**. If the bank is
faster than expected, capacity goes unused (158 s vs. 43 s wait). If the bank is
slower, concurrency grows by Little's law and the gateway overloads (55
concurrent, 30% failures), even though the release schedule never changed.

**The hybrid design** (release R=20 every 15 s, and never more than 20 payments
at once) keeps the predictable time-based release of the leaky bucket, gets
most of the virtual queue's speed when the bank is fast, and never exceeds
capacity when the bank is slow.

### E12 - Congestion collapse of a mistuned bucket (600 seats, 4000 users)

![E12](../results/plots/E12_congestion_collapse.png)

| Release rate | Sold (LB) | Sold (Hybrid) | Pay failure LB | Pay failure Hybrid | Peak conc. LB | Peak conc. Hybrid |
|---|---|---|---|---|---|---|
| 40 seats/min | 100% | 100% | 19.2% | 19.2% | 21 | 21 |
| 80 seats/min | 100% | 100% | 24.2% | 19.2% | 47 | 25 |
| 160 seats/min | **47.5%** | 100% | **95.0%** | 19.2% | 203 | 25 |
| 640 seats/min | **24.2%** | 100% | **97.8%** | 19.2% | 273 | 25 |

This failure mode was found during deep testing. When the release rate is far
above what the gateway can handle, the open-loop bucket does more than slow
down: it **collapses**. Payments slow until they exceed the seat hold, so they
time out. Each timed-out seat is offered straight to the next user, which adds
even more load. Almost every payment fails, and impatient customers leave
before the show sells out, so more than half of the seats go **unsold**. The
hybrid's concurrency cap removes the feedback loop entirely, and sells 100% at
every rate with the normal 19% failure rate. The size of the collapse depends
on the gateway overload model, but the mechanism (retries amplifying overload)
is a well-known real-world failure pattern. It is the strongest argument for
adding a concurrency cap to a leaky-bucket deployment.

---

## 6. Live prototype

`python app/server.py` serves a single-page box office at http://127.0.0.1:5000:

* **Live seat map**: grey = not yet released, green = released, amber = held while someone pays, dark = booked, blue = yours.
* **Bucket panel**: countdown to the next release, current leak rate, queue length, held/booked/paying counts, average wait, revenue, payment statistics.
* **Your booking**: queue position, hold countdown bar, *Pay (simulate approval)* / *Simulate failure* buttons, and an e-ticket with the payment reference. No card data is ever requested.
* **Honest chance estimate** (motivated by E7): a waiting user sees how many seats the people ahead of them want, compared with the seats still unsold or in payment, with a *good / possible / unlikely* verdict. Users far back in the queue learn immediately instead of after minutes of waiting.
* **Payment grace period**: if the bank is already processing a payment when the hold timer runs out, the hold survives up to 15 s longer. A user who clicks Pay in the last second is not refunded needlessly. Beyond the grace period, a late approval is still refunded, never booked.
* **Demo controls**: spawn up to 500 bot customers (each in its own thread, paying concurrently), and reset the show with new R, T, hold time and payment cap.
* **Live consistency banner**: runs the inventory invariant check every refresh and shows the payment ledger (captured / declined / refunded).

In a recorded test run with a human customer plus 150 bots, the ledger showed
30 captured payments for exactly 30 confirmed bookings, 9 declines whose seats
went back to the pool, a peak of 20 concurrent payers, and zero invariant
violations.

---

## 7. Analysis

### 7.1 Advantages of the leaky-bucket design

1. **Surge smoothing that does not depend on demand.** The load on the payment
   system depends on R/T, not on how many users show up or how bursty they are
   (E5, E8). The gateway never saw overload at the recommended settings.
2. **Strong consistency is easy to guarantee.** Only a small, known number of
   seats is in play at any moment. Combined with hold-then-confirm under a
   lock, this gave **zero duplicate or unpaid bookings across all experiments
   and concurrency tests**.
3. **Fair, predictable ordering.** Kendall τ ≈ 0.9 and the best Jain index of
   the three designs. Users can be told *when* the next batch drops ("next 10
   seats in 8 s"), which is easy to communicate and audit.
4. **Simple to operate.** Two parameters (R, T) with a clear meaning. No
   feedback from the payment provider is needed, which matters when the
   gateway is a third party.
5. **Failures are absorbed locally.** A failed payment's seat goes to the next
   user straight away, so sell-out time degrades gracefully as payments become
   less reliable (E4).

### 7.2 Limitations

1. **Open-loop control.** It cannot adapt to payment speed: it is wasteful when
   payments are fast and overloads when they are slow (E10, E11). At equal peak
   load, the virtual queue has shorter waits. Badly mistuned, it can
   **collapse** and leave over half the seats unsold (E12).
2. **R and T must be tuned** to the gateway capacity and payment time (E2, E3,
   E9). A bad choice gives either an idle system or an open sale in disguise.
3. **Group bookings need care.** The naive "first eligible user" rule starves
   large groups, and strict FIFO idles seats (E6). The anti-starvation rule
   fixes this at a small cost in idle seats.
4. **Long, pointless waits** for the majority who will not get a seat, unless
   the bucket is bounded (E7) or the expected position-to-seat ratio is shown
   to users.
5. **Arrival order decides the winners.** The design is fair with respect to
   *order*, but users with faster networks or who arrive earlier dominate. This
   is the topic of Sub-themes 4 and 6.
6. **Model assumptions.** The gateway overload model, patience distribution and
   synthetic traces are simplified. The simulator accepts real traces
   (`--trace`) so this can be checked against Sub-theme 5 data.
7. **Prototype scope.** The web prototype is a single-process demo bound to
   127.0.0.1. Its admin endpoints (bots, reset) have no authentication, and
   state lives in memory. A production version would need persistent storage
   and access control.

### 7.3 When to use which design

| Situation | Best choice | Why |
|---|---|---|
| Payment time well known and stable; staged drops wanted ("tickets go live in batches") | **Leaky bucket** | simple, predictable, easy to communicate |
| Payment time unknown or variable; maximum throughput needed | **Virtual queue** | closed loop, never overloads, lowest wait at a given load |
| Third-party gateway with a hard concurrency limit *and* a wish for scheduled releases | **Hybrid LB + cap** | timed release plus a safety cap |
| Low demand (under-subscribed shows) | any; open sale is fine | no surge to control |
| Blockbuster flash crowd | never open sale | 4× overload, 45% payment failures, random winners |

### 7.4 Recommended configuration (200-seat screen, 25-concurrent gateway, ~25 s payments)

* Release **R = 15-20 seats every T = 15 s** (60-80 seats/min). Keep T ≤ mean payment time.
* **Hold timeout ≈ 60 s** (2-3× mean payment time).
* **fair_eligible** discipline with a bypass limit of 3.
* **Bucket capacity ≈ 2-3× the seat count**, with an honest "show full" message for overflow.
* Add a **payment concurrency cap** equal to the gateway capacity (the hybrid design) to stay robust when the bank slows down and to rule out congestion collapse (E11, E12).

---

## 8. Answering the sub-theme objectives

| Objective | Result |
|---|---|
| Fixed number of seats released at fixed intervals | `release(R)` every T s, verified by `test_release_rate_is_respected` and E2/E3 |
| Users served in queue order | FIFO-based disciplines; τ ≈ 0.9; `test_perfect_world_serves_in_arrival_order` |
| Seat goes to the first eligible user who successfully pays | failed holds return to the pool and go to the next user, verified by `test_seat_goes_to_next_user_after_failure` |
| Confirm only after successful payment; failed/incomplete never confirmed | `confirm()` requires an approved payment and a live hold; late approvals are refunded; 0 violations in every run |
| Control demand over time, reduce surges | peak gateway load 19 vs. 102 for the open sale, independent of arrival pattern |
| Evaluate waiting times, allocation efficiency and fairness | E1-E12, 20 seeds each, with confidence intervals |

---

## 9. Verification

### 9.1 How the system was tested

| Layer | Method | Scale |
|---|---|---|
| Seat inventory | unit tests + 60-thread race test | every state transition |
| Simulator | behavioural tests + **randomised invariant fuzzing** (`tests/fuzz_harness.py`) | 5 000 random configurations: 0, 1 or 800 users; 1-200 seats; gateways that always or never approve; zero patience; groups of 8 |
| Live service | fake-clock tests, race tests with a blocked bank, 400-bot stress run | 0 invariant violations; snapshot ≤ 1 ms, tick ≤ 0.5 ms under load |
| HTTP API | Flask test client: full flow, malformed input, bot surge | every endpoint |
| CLI | every option, plus invalid values and malformed trace files | all policies, disciplines, release orders, patterns |
| Web UI | real browser at desktop and 375 px phone width | console errors, layout overflow, double-click, error display |
| Experiments | the same experiment run twice compared byte for byte | reproducible |
| Requirements | `run_all.py` re-checks every assignment requirement against the experiment results (14 checks) | audits all 2 460 experiment runs for unpaid/duplicate bookings |

The fuzzer checks, for every run: all users end in a final state; no duplicate
or unpaid booking; no booking after its hold expired or of an unreleased seat;
booked seats equal the sum of booked users' tickets, and every seat belongs to
its booker; no seat left HELD; releases never exceed R or come faster than
every T; the concurrency cap is never exceeded; offer and booking times never
precede arrival; the retry limit holds; and **no user is told "sold out" while
enough seats remain**.

### 9.2 Bugs found by this testing and fixed

| # | Bug | Found by | Fix |
|---|---|---|---|
| 1 | Hitting the simulation time limit left users stuck in PAYING and seats HELD | fuzzer | in-flight payments aborted cleanly at the time limit, never confirmed |
| 2 | **A payment finishing after a show reset booked a seat held by a different customer in the new show** (attempt ids restarted at 1) | targeted race test | attempt ids are unique for the process lifetime; a reset during payment refunds it |
| 3 | A bot re-offered the *same* seats after a failure never paid again | targeted test | bots track holds by hold id, not by seat list |
| 4 | Malformed API input (e.g. `tickets: "abc"`) crashed the server with HTTP 500 | API probing | validated fields return HTTP 400 with a message; paying without a hold returns 409 |
| 5 | Invalid settings (`R=0`, `success_prob=1.5`, `gateways=0`) crashed or were silently accepted | CLI matrix | full config validation with readable `error:` messages |
| 6 | A trace row with 0 tickets crashed; **duplicate user ids silently dropped users**; negative times were accepted | malformed-trace tests | trace loader validates every row and reports the line number |
| 7 | Group seats could straddle an aisle; front-to-back release assumed 20 seats per row | review | aisle-aware block search; row centre computed from the layout |
| 8 | Any network blip made the web page forget the user's booking | review | the booking is forgotten only on a real 404 |
| 9 | Join could be double-clicked, creating two customers | browser test | button disabled while the request runs |
| 10 | The page was 602 px wide on a 375 px phone (seat map pushed the layout) | browser test | grid `min-width: 0`, compact seats on small screens; the whole theatre fits |
| 11 | `run_experiments.py --only` overwrote the full results summary | review | partial runs write `summary_<names>.md` |

None of these fixes changed the published experiment numbers. E1 and E6 were
regenerated after the fixes and match exactly.

### 9.3 Test cases (`tests/`, 60 tests, `python -m unittest discover -s tests -t .`)

| # | Test | Verifies |
|---|---|---|
| 1 | `test_all_seats_start_locked` | nothing is sellable before the first leak |
| 2 | `test_release_is_bounded_and_ordered` | a release never exceeds R or the remaining seats; best seats first |
| 3 | `test_cannot_hold_unreleased_seats` | locked seats cannot be offered |
| 4 | `test_group_gets_adjacent_seats` | group seating in one row |
| 5 | `test_hold_confirm_flow` | AVAILABLE → HELD → BOOKED |
| 6 | `test_failed_payment_returns_seats_to_pool` | cancel → seats AVAILABLE again; an expired hold cannot be confirmed |
| 7 | `test_double_confirm_is_impossible` | idempotent confirm |
| 8 | `test_release_orders` | best-first, front-to-back, interleaved, random release orders |
| 9 | `test_concurrent_threads_never_double_book` | 60 threads racing for 50 seats: no seat booked twice |
| 10 | `test_every_user_ends_in_terminal_state` | no user is lost |
| 11 | `test_consistency_under_failures` | 0 duplicates / unpaid bookings for all policies under a bad gateway |
| 12 | `test_failed_payments_never_book` | gateway that always declines → 0 bookings |
| 13 | `test_late_payment_is_refunded_not_booked` | approval after hold expiry → refunded |
| 14 | `test_release_rate_is_respected` | exactly every T seconds, ≤ R seats, offers ≤ released |
| 15 | `test_perfect_world_serves_in_arrival_order` | FIFO offers, 0 overtakes |
| 16 | `test_oversubscribed_sells_out_and_rejects_rest` | sell-out and SOLD_OUT for the rest |
| 17 | `test_seat_goes_to_next_user_after_failure` | a released seat moves along the queue until someone pays |
| 18 | `test_bucket_overflow` | finite bucket rejects overflow; queue ≤ capacity |
| 19 | `test_patience_abandonment` | impatient users leave |
| 20 | `test_retry_limit` | attempts ≤ retries + 1 |
| 21 | `test_deterministic_given_seed` | reproducible experiments |
| 22 | `test_strict_fifo_blocks_but_first_eligible_does_not` | discipline semantics |
| 23 | `test_fair_eligible_prevents_group_starvation` | groups of 4 get seats |
| 24 | `test_fair_eligible_reserves_after_max_bypass` | seats held back after K bypasses |
| 25 | `test_virtual_queue_respects_gateway_limit` | VQ baseline correctness |
| 26 | `test_open_sale_releases_everything_immediately` | open-sale baseline correctness |
| 27 | `test_leaky_bucket_reduces_peak_load_vs_open_sale` | headline claim |
| 28 | `test_trace_roundtrip` | trace CSV export / import / replay |
| 29-34 | `test_live.py` | live service: release schedule, hold-pay-book, decline goes to next user, expired hold never books, **payment racing hold expiry is refunded**, 150 concurrent customers stay consistent |
| 35-42 | `test_api.py` | HTTP: index page, full booking flow, decline then leave, **malformed input → 400 not 500**, non-JSON bodies, pay without hold → 409, HTML in names returned as data, 60-bot surge stays consistent (booked users = captured − refunded) |
| 43-57 | `test_regressions.py` | one test per fixed bug in 9.2 (time-limit cleanup, reset race, bot re-offer, grace period, double-click pay, validation, CLI errors, trace validation, aisles, release centre), strengthened audit, and a 250-configuration fuzz run |
| 58-60 | `test_explain.py` | narrated demo: rule checks pass for all 4 policies, the default story shows every case (leak, skip, decline, expiry, late refund, sell-out), and the narrated seat row always ends identical to the real inventory |

---

## 10. Possible extensions

* **Adaptive leak rate**: adjust R using the measured payment time or current concurrency (an AIMD-style controller), turning the open-loop bucket into a closed-loop one.
* **Token-bucket variant**: allow a controlled initial burst (bucket depth) and then a steady rate.
* **Real traces**: replay library or college booking logs from Sub-theme 5 with `--trace`.
* **User-facing estimates**: show "your chance of getting a seat" from queue position ÷ remaining seats (links to Sub-theme 6).
