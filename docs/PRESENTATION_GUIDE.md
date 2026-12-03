# Presentation guide: demo + viva preparation

Everything you need to present this project to the professor and panel:
what to prepare, what to say slide by slide, the live demo script with exact
clicks, and a bank of likely questions with strong answers.

Total plan: **about 15 minutes of talk + demo, then questions.**

---

## Part 1. Before the day

### 1.1 Fix these first (once)
- [ ] Put your real names, course and institute at the top of `docs/report/report.tex`
      (`\teamnames`, `\coursename`, `\institute`). They are still placeholders.
      Then rebuild the PDF:
      ```bash
      cd docs/report && pdflatex report.tex && pdflatex report.tex
      ```
- [ ] Print or keep open the **cheat card** (Part 6) and the **numbers to remember**.
- [ ] Rehearse the full talk + demo **at least twice, with a timer**.

### 1.2 Thirty minutes before presenting
Run these from the project folder and check each one:

```bash
source .venv/bin/activate
```
```bash
python run_all.py --skip-experiments
```
Expected: `13 / 13 checks passed` (about 25 s). (The full `python run_all.py`
gives 14 / 14 and takes about 1 minute.)

```bash
python -m leaky_booking.explain
```
Expected: the narrated story ending with all `[PASS]`.

```bash
python app/server.py
```
Open http://127.0.0.1:5000 and click **Reset show with these settings**, so
the show starts fresh. Leave the server running.

### 1.3 Arrange your screen
Have these open, in this order, so you never search during the talk:
1. Your slides (or `docs/report/report.pdf` if you present from the report).
2. A terminal with **large font** (Ctrl + several times), in the project folder,
   venv activated.
3. Browser **tab 1**: http://127.0.0.1:5000 (customer "Professor").
4. Browser **tab 2**: http://127.0.0.1:5000 (a second customer).
5. Image viewer with `results/plots/E1_policy_bars.png` and
   `results/plots/E12_congestion_collapse.png`.

**No internet is needed.** Everything runs on your laptop.

### 1.4 Backup plan (if something fails live)
| If this fails | Do this |
|---|---|
| Website won't start | Show the terminal demo (`python -m leaky_booking.explain`); it shows the same rules |
| Terminal commands fail | Show `docs/report/report.pdf`: Chapter 6 (worked example) and Chapter 8 (results) |
| Laptop fails | Keep the PDF and the plots on a USB stick / phone |

Calm sentence to use: *"While that restarts, let me show you the same thing in
the step-by-step simulation."*

---

## Part 2. Talk structure, slide by slide (about 10 minutes)

If you make slides, use this outline: one idea per slide, a picture on most.
Figures are in `docs/report/figures/` and `results/plots/`.

### Slide 1: Title (15 s)
- "Leaky-Bucket Based Movie Ticket Booking", Sub-theme 3, your names.
- Picture: `docs/report/figures/concept.pdf`.
- **Say:** *"We built and evaluated a booking system that controls the rush when
  a blockbuster opens for booking, using the leaky-bucket idea from networks."*

### Slide 2: The problem (1 min)
- First-day show: **1000 fans, 200 seats, booking opens at 10:00**.
- The bank can safely process **25 payments at a time**.
- Open everything at once → ~100 payments at once → slow, failing payments,
  seats stuck, random winners.
- **Say:** *"The crowd itself is not the problem. The problem is how many
  people hit the payment system at the same moment."*

### Slide 3: The idea (1 min)
- Fans wait in a **queue** (the bucket); **R seats released every T seconds**
  (the leak).
- Seats go to the **first eligible fan** in the queue; the seat is **held**
  while they pay; **booked only after payment succeeds**.
- Picture: `concept.pdf`.
- **Say (hospital token analogy):** *"Like tokens in a hospital: 100 patients in
  the waiting room, but the doctor sees one at a time. The waiting room puts no
  load on the doctor; only the patients being seen do."*

### Slide 4: Requirements and how we meet them (45 s)
| Requirement | How |
|---|---|
| R seats every T seconds | release timer |
| Queue order, first eligible user | `fair_eligible` rule |
| Booked only after payment | hold → confirm only on approval; late approvals refunded |
| Reduce surges; measure wait, efficiency, fairness | 12 experiments × 20 seeds |

### Slide 5: Design (1 min)
- Picture: `docs/report/figures/seat_states.pdf`
  (LOCKED → AVAILABLE → HELD → BOOKED).
- **Say:** *"There is only one path to BOOKED: an approved payment for a hold
  that is still yours. If the payment fails or is too slow, the seat goes
  straight to the next person in line."*

### Slide 6: What we built (45 s)
- **Simulator** (1000 fans in milliseconds; 4 designs on one engine),
  **live website**, **12 experiments**, **60 tests + fuzz testing**,
  one-command verification.
- **Say:** *"All four designs run on the same engine, so any difference in
  results comes from the policy, not from different code."*

### Slides 7–8: LIVE DEMO (4 min) → see Part 3

### Slide 9: Main result (1.5 min)
- Picture: `results/plots/E1_policy_bars.png`.

| | Leaky bucket | Virtual queue | Open sale | Hybrid |
|---|---|---|---|---|
| Paying at once (limit 25) | **19** | 10 | **102** | 20 |
| Payment failures | **18%** | 18% | **45%** | 18% |
| Mean wait | 177 s | 194 s | 98 s | **111 s** |
| Fairness (Kendall τ) | **0.91** | 0.94 | 0.62 | 0.88 |
| Double / unpaid bookings | 0 | 0 | 0 | 0 |

- **Say:** *"The leaky bucket keeps the bank under its limit, so failures stay
  at the natural 18% instead of 45%, and seats go out in arrival order."*
- **Pre-empt the obvious question:** *"The open sale's wait looks shorter, but
  that average only counts the lucky winners; almost half its payments fail."*

### Slide 10: Key design findings (1 min)
- **Release rate (E2):** sweet spot 15–20 seats per 15 s.
- **Fairness to families (E6):** plain "first eligible" gave groups of 4
  **0%** of seats; our `fair_eligible` gives every group size ~10%.
- **Hold time (E9):** ~60 s (2–3× a normal payment).

### Slide 11: Limitation → our improvement (1.5 min) ★ this impresses panels
- Picture: `results/plots/E12_congestion_collapse.png`.
- The leaky bucket is **open-loop**: it releases on a timer and can't see the
  bank. Bank slows down → overload (E11). Set too fast → **collapse**: only
  24–48% of seats sold, 95%+ payments fail (E12).
- **Hybrid** = leaky bucket + "never more than 20 paying at once":
  mean wait 177 → **111 s**, and **100% sold** in every stress test.
- **Say:** *"We didn't stop at showing it works. We looked for where it breaks,
  found congestion collapse, and fixed it."*

### Slide 12: Verification (45 s)
- 60 tests (including 60 threads racing for 50 seats), fuzz testing on
  thousands of random configurations, 2,460 experiment runs audited:
  **0 double bookings, 0 bookings without payment**.
- Testing found **11 real bugs**, all fixed with a regression test each.
- `python run_all.py` → **14/14 PASS**.

### Slide 13: Conclusion (30 s)
- Leaky bucket: **smooths the rush, fair, provably correct**, but needs tuning
  and is open-loop.
- **Recommended:** R = 15–20 every 15 s, hold 60 s, `fair_eligible`, plus a
  payment cap (the hybrid).
- **Closing line:** *"Whether 1,000 or 100,000 fans arrive, the bank only ever
  sees a small, steady flow, and no seat is ever sold twice or without
  payment. Thank you; we're happy to take questions."*

---

## Part 3. Live demo script (about 4 minutes)

Do the demo in this order. **Bold** = what you click/type; *italic* = what you say.

### Demo A: the step-by-step simulation (1.5 min)
1. In the terminal: **`python -m leaky_booking.explain`**
2. Scroll to the top and point at:
   - `LEAK: the bucket releases 2 seat(s)` → *"R = 2 seats every T = 10 seconds."*
   - `Chen ... (skips Ben: not enough seats for their group yet)` →
     *"First eligible: Ben wants 2, only 1 is free, so Chen goes first. Ben
     can't be skipped more than 3 times."*
   - `Asha's hold EXPIRED (closed the payment page)` →
     *"Incomplete payment: no booking, the seat goes to the next person."*
   - `Hana's bank approved ... after the hold expired -> REFUNDED, not booked` →
     *"The trickiest case: a late approval is refunded, never booked."*
   - Bottom: `RULE CHECKS ... [PASS]` → *"The program re-checks every rule on
     this run."*
3. Contrast: **`python -m leaky_booking.explain --policy open_sale`**, scroll to
   the end: `peak payments in progress at once: 6 (bank capacity 3)` →
   *"Same crowd, no control: double the bank's capacity. That's the surge."*

### Demo B: the live website (2 min)
1. **Tab 1**: name **Professor**, tickets **2**, click **Join the queue**.
   Point at the queue position and the countdown in **Leaky bucket**
   ("Next seat release in ...").
2. When seats arrive: the hold countdown appears under **Your booking**;
   seats turn **amber** on the map. Click **Pay (simulate approval)** →
   e-ticket with seat numbers and payment reference.
   *"The seat became dark (booked) only after the payment was approved."*
3. Click **Spawn booking surge** (150 bots).
   *"150 fans arrive at once, like 10:00 AM. Watch the seat map: seats are
   released in batches of 10, amber while paying, dark when booked. The queue
   is long, but only a few are paying at any moment."* Point at the
   **Event log** ("Leak #3: released 10 seats", "Payment declined ... seats
   back in pool") and the green consistency banner.
4. **Tab 2**: join with 1 ticket. When the hold appears, click
   **Simulate failure**. *"Declined: the seat goes straight back and the event
   log shows it given to the next person."*
5. (Optional, 30 s) Set **Pay cap (0=off)** to **5**, click
   **Reset show with these settings**, spawn a surge: *"This is the hybrid:
   never more than 5 people paying at once."*

Note: the website's demo settings are R = 10 seats every T = 10 s, hold 45 s
(faster than the experiments so the demo is lively). The website's mock bank
does not slow down under load; overload effects are shown by the simulator and
the experiments.

### Demo C: proof (30 s, optional; start it before you talk about results)
**`python run_all.py --skip-experiments`** → *"Every requirement checked
against the results: all PASS."*

---

## Part 4. Question bank (with answers)

Answer pattern: **one-sentence answer → evidence (experiment / test) → stop.**
Don't over-talk.

### A. The concept
**1. What is a leaky bucket?**
A queue that is drained at a constant rate. Bursty input, smooth output. In
networks it shapes packet traffic; here it shapes the flow of people into the
payment system.

**2. Why does it reduce overload if 1000 people still compete for 15 seats?**
They don't compete. The system hands released seats to the first people in the
queue; everyone else just waits. Only people *paying* load the bank, and that
stays around 20, whatever the crowd size (E5, E8).

**3. Leaky bucket vs token bucket?**
A token bucket allows an initial burst up to the bucket size, then a steady
rate. A leaky bucket allows no burst. We chose strict pacing because the
opening burst is exactly what overloads the bank. A token-bucket variant is in
our future work.

**4. Where else is this useful?**
Tatkal train tickets, concert / IPL tickets, vaccine and government
appointment slots, temple darshan quotas, flash sales: anywhere with a spike
at a fixed opening time, demand ≫ supply, and a fixed-capacity bottleneck.

### B. Design
**5. How do you choose R and T?**
So that the *peak* number of payments in progress stays at or just below the
bank's capacity (E2). By Little's law, payments in progress ≈ start rate ×
payment time. Here that gives R = 15–20 every 15 s. Also keep T ≤ the mean
payment time so batches stay small (E3).

**6. What does "first eligible user" mean?**
The first user in queue order whose group fits the free seats. If the front
person wants 4 and 2 are free, the next person wanting 1 or 2 is served.

**7. Why not strict FIFO?**
Head-of-line blocking: one large group at the front leaves released seats idle
for everyone (E6: 320 idle seat-seconds vs 209 for ours).

**8. Why not plain first-eligible?**
It starves large groups: a single free seat always fits a solo buyer first. In
E6 groups of 4 got **0%**. `fair_eligible` lets a user be skipped at most 3
times, then holds seats for them: ~10% for every group size.

**9. Can a user be starved forever with fair_eligible?**
No. After 3 skips, seats are held back until that user's group fits. Seats
keep being released or freed, so they are eventually served, or told "sold
out" if their group can no longer fit in the remaining seats.

**10. Why can a failed user retry only once, and at the back?**
A second chance is fair to them, and the back of the queue is fair to people
who waited honestly. Unlimited retries at the front would let one failing user
block others.

**11. Why does the user not choose their seats?**
The system assigns the best available adjacent seats (like "Best Available").
Free seat choice by many users at once recreates the conflict we're avoiding.
It can be added safely: the user whose turn it is picks among the released
seats during their hold.

**12. Why a hold timeout? How long?**
Without it, someone who closes the page blocks a seat forever. Too short times
out honest payers (46% failures at 30 s); too long wastes seats (sell-out 3×
slower at 480 s). Best ≈ 60 s, 2–3× the mean payment time (E9).

**13. What is the hybrid exactly?**
Leaky-bucket release plus a cap: never more than C payments at once (C ≈ the
bank's capacity). Timer for predictability, cap for safety.

### C. Correctness and concurrency
**14. How do you guarantee no seat is booked twice?**
All seat changes go through one class (`SeatInventory`) under one lock. A seat
must be HELD by a specific payment attempt, and `confirm()` books it only if
that same attempt still owns the hold. Tested with 60 threads racing for 50
seats; audited in every experiment run.

**15. What if the bank approves after the hold expired?**
`confirm()` finds no live hold and refuses; the money is refunded. The seat may
already belong to someone else. Test: `test_late_payment_is_refunded_not_booked`.

**16. What if a payment fails?**
`cancel_hold()` returns the seats to AVAILABLE and the dispatcher immediately
offers them to the next eligible user.

**17. Two requests at the exact same time: who gets the earlier queue position?**
Requests are handled one at a time under a lock; they're microseconds apart
anyway. Whoever gets the lock first is numbered first; no two users ever share
a position.

**18. In the website, the bank call is slow. Doesn't the lock block everyone?**
No. The bank call runs **outside** the lock, so many users pay at once. Only
the short "apply the result" step takes the lock, with the same `confirm()`
check.

**19. What if the admin resets the show while someone is paying?**
Payment attempt ids are unique for the whole process lifetime, so an old
payment can't match a hold in the new show; it's refunded. (This was a real
bug we found and fixed.)

**20. Why a re-entrant lock (RLock)?**
Locked methods call other locked methods (e.g. dispatch inside tick); a
re-entrant lock lets the same thread take it again without deadlocking.

### D. Simulation method
**21. Why simulate instead of only building the website?**
We can run 1000 users × 20 seeds × hundreds of settings in seconds,
reproducibly, with confidence intervals. The website shows the same rules work
in real time with real threads.

**22. What is a discrete-event simulation?**
A sorted list of future events; take the earliest, update the state, schedule
new events. Time jumps from event to event, so 10 minutes of booking takes
milliseconds.

**23. How do you know your simulator is right?**
(1) 60 tests check each rule on hand-designed cases; (2) the fuzz tester
checks invariants on thousands of random configurations; (3) it agrees with
theory: Little's law predicts roughly 10 payments in progress for R = 10,
T = 15; the simulator measures about 9 on average (peaks of 19, because seats
arrive in batches); (4) the narrated demo lets you check each event by hand.

**24. Why 20 seeds? What does "±" mean?**
Each run is random. 20 repeats give tight 95% confidence intervals (e.g.
177 ± 2.5 s). Differences bigger than the intervals are real, not luck.

**25. Why 1.96 and not a t-distribution with 20 samples?**
Good catch. The t value for 19 degrees of freedom is 2.09, so intervals would
be about 7% wider. None of our conclusions change: the differences we report
are many times larger than the intervals.

**26. Is it deterministic? Then is it realistic?**
It uses seeded pseudo-random numbers: realistic randomness, but the same seed
gives the same run, so anyone can reproduce our numbers.

**27. How is the payment gateway modelled?**
Payment time is log-normal (mean 25 s); 85% approval; 5% of users abandon the
page. Above capacity (load ρ > 1): time × ρ, approval × max(0.05, 1 − 0.25(ρ−1)).
Overloaded banks get slower and fail more.

**28. Isn't the overload model just made up?**
It's simplified, and we say so. It decides the *size* of the E11/E12 effects,
not whether they exist. The direction (overload → slower → more failures) is
standard. We also swept payment speed and reliability (E4, E11), and the
simulator can replay real arrival traces.

### E. Results
**29. The open sale has the lowest wait (98 s). Isn't it better?**
That average counts only the lucky winners. 45% of its payments fail, the bank
runs at 4× capacity (in reality: errors and crashes), each ticket needs 1.8
attempts, and winners are random (τ = 0.62).

**30. The open sale lets more people book (128.6 vs 104.7). Why?**
Its random scramble favours single-ticket buyers (22% success vs 6% for groups
of 4), so the same 200 seats go to more, smaller bookings (1.55 seats per
booking vs 1.93). It is not more efficient: all designs sell 100% of seats.
It is unfair to families.

**31. The virtual queue has a higher τ (0.94 vs 0.91). Is it fairer?**
Slightly, in order. The leaky bucket's batches and group skipping reorder a
few users. But the leaky bucket has the better Jain index (0.78 vs 0.75):
waiting times are more equal.

**32. Then why not just use the virtual queue?**
At equal load the virtual queue waits less (E10), because it's closed-loop.
The leaky bucket's advantages: a predictable, announceable schedule ("next 10
seats in 8 s") and no feedback needed from a third-party bank. The hybrid
gives both.

**33. Does the leaky bucket sell more tickets?**
No: every design sells all 200 seats. It changes *how* they're sold: fewer
failures, less overload, fairer order.

**34. What happens with 3000 users instead of 1000?**
Mean wait levels off (~178 s at 3200 users vs 177 s at 1000). Extra users only
lengthen the queue and are told "sold out" (E5).

**35. What is congestion collapse?**
Overload makes payments slower than the hold, so they time out; each timeout
hands the seat to another user, adding more load. Almost every payment fails,
and impatient users leave before seats sell: only 24–48% sold (E12).

### F. Limitations and real world
**36. Main weakness?**
Open-loop control: it can't see the bank's load. Wasteful when payments are
fast, overloaded when slow (E11), collapse when mistuned (E12). Fixed by the
hybrid.

**37. What if one person opens 10 tabs to get 10 queue positions?**
Our prototype doesn't prevent it. In production: one queue position per
logged-in account / phone number, CAPTCHA at entry. Bots and fairness against
multiple accounts are the focus of other sub-themes.

**38. What if the server crashes? The queue is in memory.**
In the prototype the queue would be lost. Production would keep seats and the
queue in a database / Redis with transactions, so a restart resumes safely.

**39. How would this scale to millions and many servers?**
Same rules, shared state: seats in a database with transactional hold/confirm
(row locks or conditional updates), a shared queue (Redis), payment callbacks
made idempotent by attempt id, and a CDN-served waiting page so waiting users
cost almost nothing.

**40. Time complexity?**
Each event costs O(log n) for the heap. Dispatch can scan the queue to find the
first eligible user, O(queue length) in the worst case. 4000 users × 20 seeds
run in a few seconds, so it's fine at this scale.

**41. Security issues?**
The admin buttons (bots, reset) have no authentication. Fine for a local demo
bound to 127.0.0.1; documented as a limitation. No real card data is ever
collected.

**42. What would you do next?**
An adaptive leak rate: raise R when payments are fast, lower it when slow
(AIMD, like TCP), making the bucket closed-loop. Also a token-bucket variant
and replaying real booking traces.

### G. About your work
**43. What was the hardest part?**
Correctness under concurrency: e.g. a payment approved after its hold expired,
or after a show reset. We found these with targeted race tests and fixed them.

**44. What did testing find?**
11 real bugs, including the reset race, users stuck when the time limit hit,
duplicate trace ids silently dropping users, and a phone layout overflow. Each
now has a regression test.

**45. What did you learn?**
Smoothing the input protects the bottleneck; open-loop control needs a safety
cap; and fairness rules need testing with group bookings, because the obvious
rule starved families.

---

## Part 5. How to handle questions

1. **Pause, repeat the question in one line.** It buys thinking time and shows
   you understood.
2. **Answer in one sentence first**, then give evidence: *"Yes. Experiment E6
   shows..."*.
3. **Point to proof**: an experiment number, a test name, or the demo.
4. **If you don't know, don't bluff:** *"We didn't measure that directly. Our
   closest result is E11, which shows... I'd test it by..."*. Panels respect
   honesty much more than guessing.
5. **Turn weaknesses into strengths:** *"That's exactly the limitation we found
   in E12, and the reason we proposed the hybrid."*
6. **Team:** decide in advance who answers which area (e.g. one person design +
   concept, one person code + testing, one person experiments + results).

---

## Part 6. Cheat card (print this)

**One-line pitch:** queue + R seats every T seconds + booked only after
payment → the bank sees a small steady flow, not the rush.

| Number | Value |
|---|---|
| Scenario | 1000 fans, 200 seats, bank limit 25, payment ~25 s |
| Leaky bucket setting | R = 10 every T = 15 s (recommended 15–20) |
| Paying at once | LB 19, VQ 10, open sale 102, hybrid 20 |
| Payment failures | LB 18%, open sale 45% |
| Mean wait | LB 177 s, VQ 194 s, open sale 98 s, hybrid 111 s |
| Fairness τ | LB 0.91, VQ 0.94, open sale 0.62, hybrid 0.88 |
| Groups of 4 (E6) | first-eligible 0%, fair_eligible 10% |
| Best hold (E9) | ~60 s |
| Collapse (E12) | too-fast LB sells 24–48%, hybrid 100% |
| Bank slow 90 s (E11) | LB 55 paying, 30% fail; hybrid 20, 19% fail |
| Testing | 60 tests, fuzz, 2,460 runs audited, 0 violations, 11 bugs fixed, 14/14 PASS |

**Experiment one-liners:** E1 compare designs · E2 release speed · E3 batch
size · E4 unreliable payments · E5 more demand · E6 fairness to groups ·
E7 queue limit · E8 arrival patterns · E9 hold time · E10 equal-load vs VQ ·
E11 slow bank · E12 collapse.

**Five commands:**
```bash
python -m leaky_booking.explain
```
```bash
python -m leaky_booking.explain --policy open_sale
```
```bash
python app/server.py
```
```bash
python run_all.py --skip-experiments
```
```bash
python -m leaky_booking.cli --policy hybrid
```
