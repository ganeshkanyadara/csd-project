# Leaky-Bucket Movie Ticket Booking (CSD Booking theme, Sub-theme 3)

A booking system for a movie show where **seats are not sold all at once**. A
*leaky bucket* releases a fixed batch of **R seats every T seconds**. Users wait
in queue order, the released seats are offered to the first eligible user, and
a seat is **confirmed only after a successful payment**. If a payment fails,
times out or is abandoned, the seat goes back into the pool for the next user.

The project has three parts:

| Part | What it is | Where |
|---|---|---|
| **Simulator** | Discrete-event simulator of the leaky bucket plus two baselines (virtual queue = Sub-theme 1, uncontrolled open sale) and a proposed hybrid design | `leaky_booking/` |
| **Experiments** | 12 experiments × 20 seeds, with CSVs, plots and a Markdown summary | `experiments/`, `results/` |
| **Live prototype** | Multi-threaded Flask web app: real seat map, queue, holds, mock payments, bot surges | `app/`, `leaky_booking/live.py` |

**Live website:** http://10.1.75.79:3500 (running on the course server) ·
**Source code:** https://github.com/ganeshkanyadara/csd-project

## For the evaluator: check the whole project in 3 commands

First time only: install the 3 dependencies into a project venv (see
[Setup](#setup-windows--powershell-or-bash) below), then run:

```bash
python run_all.py
```
Runs the 60 tests, 2000 random fuzz configurations, the narrated demo, all 12
experiments (20 seeds each), then checks every assignment requirement against
the simulation results. Prints a PASS/FAIL scorecard (expected **14 / 14**)
and saves it to [`results/VERIFICATION.md`](results/VERIFICATION.md). About 1 minute.

```bash
python -m leaky_booking.explain
```
One small simulation (8 seats, 10 customers, R = 2 seats every 10 s) narrated
event by event with a picture of the seats, so the algorithm can be followed
by eye. Add `--policy open_sale` to see the uncontrolled surge for comparison.

```bash
python app/server.py
```
The live web prototype at http://127.0.0.1:5000 (click **Spawn booking surge**).

| Assignment item | Where |
|---|---|
| Working prototype / simulator | `leaky_booking/` (simulator), `app/` (web prototype) |
| Test cases | `tests/` (60 tests + fuzz harness), list in [REPORT §9.3](docs/REPORT.md) |
| Performance measurements | [`results/summary.md`](results/summary.md), `results/plots/`, [REPORT §5](docs/REPORT.md) |
| Advantages and limitations | [REPORT §7](docs/REPORT.md) |
| Requirement-by-requirement evidence | [`results/VERIFICATION.md`](results/VERIFICATION.md), [REPORT §8](docs/REPORT.md) |

**Reading order:** [docs/report/report.pdf](docs/report/report.pdf) (the full
44-page LaTeX report, readable without the code) or
[docs/STUDY_GUIDE.md](docs/STUDY_GUIDE.md) (a 2-day guided tour with viva Q&A)
→ [docs/REPORT.md](docs/REPORT.md) (the same results in Markdown) → the code.

The LaTeX source is [docs/report/report.tex](docs/report/report.tex). Rebuild with
`python docs/report/make_figures.py`, then run `pdflatex report.tex` twice inside
`docs/report/`. It uses only standard LaTeX packages, so the `docs/report/`
folder also compiles on Overleaf as is. Put your names at the top of `report.tex`.

## Headline results (1000 users, 200 seats, gateway capacity 25, 20 seeds)

| | Leaky bucket | Virtual queue | Open sale | **Hybrid (proposed)** |
|---|---|---|---|---|
| Peak concurrent payments | 19 | 10 | 102 | 20 |
| Payment failure rate | 18% | 18% | 45% | 18% |
| Mean wait to confirmation | 177 s | 194 s | 98 s | 111 s |
| Order fairness (Kendall τ) | 0.91 | 0.94 | 0.62 | 0.88 |
| Duplicate / unpaid bookings | 0 / 0 | 0 / 0 | 0 / 0 | 0 / 0 |

## Setup (Windows / PowerShell or bash)

Requirements: Python 3.10+ with `numpy`, `matplotlib` and `flask`. Keep the
installs inside the project folder:

```bash
python -m venv .venv
```
```bash
.venv\Scripts\python -m pip install -r requirements.txt
```
On Linux/macOS use `.venv/bin/python` instead of `.venv\Scripts\python`
(the project is tested on both Windows/Python 3.12 and Linux/Python 3.14).
Activate the venv (`source .venv/bin/activate`) so the plain `python`
commands below use it.

### 1. Run one simulation
```bash
python -m leaky_booking.cli
```
```bash
python -m leaky_booking.cli --policy virtual_queue --gateways 10
```
```bash
python -m leaky_booking.cli --release-size 20 --interval 30 --users 2000 --pattern waves --out results/run1
```
`--out` writes the arrival trace, the full event log and per-user outcomes as
CSV files. `--trace file.csv` replays a recorded trace with columns
`user_id,arrival_time,tickets[,patience]`, so traces from Sub-theme 5 can be
replayed here. Run `python -m leaky_booking.cli -h` for all options.

### 2. Run all experiments (≈30-40 s)
```bash
python experiments/run_experiments.py
```
This regenerates `results/*.csv`, `results/plots/*.png`, `results/summary.md`
and sample traces in `results/traces/`.

### 3. Run the tests (60 tests)
```bash
python -m unittest discover -s tests -t . -v
```
Randomised invariant fuzzing over thousands of random configurations:
```bash
python tests/fuzz_harness.py 5000
```
(The tests use the standard-library `unittest`, so no test framework needs to
be installed; `pytest` also runs them. Test temp files go to `<project>/.tmp`.)

### 4. Start the live web prototype
```bash
python app/server.py
```
Open http://127.0.0.1:5000. Each browser tab is a separate customer. Join the
queue, watch batches of seats leak out, then pay or simulate a failure before
the hold expires. Use **Spawn booking surge** to send 150 bot customers at once,
and **Reset** to change R, T, the hold time, or the payment-concurrency cap.

## Project layout
```
leaky_booking/
  config.py      theatre, gateway, demand & policy configuration + presets
  models.py      Seat / User / PaymentAttempt and their state enums
  inventory.py   thread-safe seat state machine (LOCKED->AVAILABLE->HELD->BOOKED)
  payment.py     stochastic gateway model (latency, failures, overload) + mock gateway
  arrivals.py    flash-crowd / Poisson / waves generators, trace CSV import/export
  engine.py      discrete-event simulator (leaky bucket, hybrid, virtual queue, open sale)
  metrics.py     waiting time, efficiency, surge, fairness & consistency metrics
  live.py        real-time multi-threaded booking service + bot customers
  cli.py         command-line simulator
  explain.py     narrated step-by-step demo of one small simulation
run_all.py       one command: tests + fuzz + demo + experiments + requirement scorecard
experiments/run_experiments.py   E1-E12 parameter studies
tests/           unit, behavioural, concurrency, live-service, HTTP API, regression tests + fuzz harness
app/             Flask server + single-page UI
results/         generated CSVs, plots, traces, summary.md, VERIFICATION.md
docs/REPORT.md   design & analysis report
docs/STUDY_GUIDE.md  2-day reading plan, code tour, demo script, viva Q&A
docs/PRESENTATION_GUIDE.md  presentation outline, live demo script, 45 panel Q&As, cheat card
docs/report/     LaTeX report (report.tex, report.pdf) + make_figures.py + figures/
```
