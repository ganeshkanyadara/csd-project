"""Real-time, multi-threaded leaky-bucket booking service (used by the web app).

Same rules as the simulator, but driven by the wall clock and by real HTTP
requests running concurrently:

* every ``release_interval`` seconds ``release_size`` seats leak from LOCKED to
  AVAILABLE;
* AVAILABLE seats are offered to waiting users in queue order (fair_eligible);
* an offered user holds the seats for ``hold_timeout`` seconds while paying;
* only an approved payment on a still-live hold books the seats; a decline,
  timeout or abandoned payment returns them to the pool for the next user;
* an approval that arrives after the hold expired is refunded, never booked.
"""
from __future__ import annotations

import itertools
import random
import threading
import time
import uuid
from collections import deque
from dataclasses import dataclass, field
from typing import Dict, List, Optional

from .config import Theatre
from .inventory import SeatInventory
from .payment import MockPaymentGateway

# Attempt ids are unique for the whole process lifetime (never reset), so a
# payment that started before a show reset can never match a hold in the new show.
_ATTEMPT_IDS = itertools.count(1)


@dataclass
class LiveUser:
    token: str
    uid: int
    name: str
    tickets: int
    joined_at: float
    is_bot: bool = False
    state: str = "WAITING"           # WAITING | PAYING | BOOKED | FAILED | SOLD_OUT | LEFT
    hold_attempt: Optional[int] = None
    hold_seats: List[str] = field(default_factory=list)
    hold_deadline: Optional[float] = None
    paying_attempt: Optional[int] = None   # attempt currently being processed by the bank
    seats: List[str] = field(default_factory=list)
    payment_ref: Optional[str] = None
    attempts: int = 0
    bypassed: int = 0
    first_offer_at: Optional[float] = None
    booked_at: Optional[float] = None
    message: str = ""


class LiveBookingService:
    def __init__(self, theatre: Theatre = Theatre(), release_size: int = 10,
                 release_interval: float = 10.0, hold_timeout: float = 45.0,
                 max_retries: int = 1, max_concurrent: Optional[int] = None,
                 max_bypass: int = 3, clock=time.monotonic,
                 gateway: Optional[MockPaymentGateway] = None, payment_grace: float = 15.0):
        self._lock = threading.RLock()
        self.clock = clock
        self.theatre = theatre
        self.gateway = gateway or MockPaymentGateway()
        # Extra time a hold survives while the bank is *already processing* its
        # payment (user clicked Pay just before the deadline). Beyond this the
        # hold expires and a late approval is refunded.
        self.payment_grace = max(0.0, float(payment_grace))
        self.reset(release_size, release_interval, hold_timeout, max_retries, max_concurrent, max_bypass)

    # ------------------------------------------------------------- control
    def reset(self, release_size: int = 10, release_interval: float = 10.0, hold_timeout: float = 45.0,
              max_retries: int = 1, max_concurrent: Optional[int] = None, max_bypass: int = 3) -> None:
        with self._lock:
            self.release_size = max(1, int(release_size))
            self.release_interval = max(1.0, float(release_interval))
            self.hold_timeout = max(5.0, float(hold_timeout))
            self.max_retries = max(0, int(max_retries))
            self.max_concurrent = int(max_concurrent) if max_concurrent else None
            self.max_bypass = max(0, int(max_bypass))
            self.inv = SeatInventory(self.theatre)
            self.users: Dict[str, LiveUser] = {}
            self.queue: List[str] = []
            self._uid = itertools.count(1)
            self.started_at = self.clock()
            self.next_release_at = self.started_at          # first release immediately
            self.events: deque = deque(maxlen=60)
            self.stats = {"payments_ok": 0, "payments_declined": 0, "holds_expired": 0,
                          "late_refunds": 0, "peak_paying": 0, "releases": 0}
            self.epoch = uuid.uuid4().hex[:8]               # bots of an old epoch stop
            self._log("System reset: R=%d seats every %gs, hold %gs" %
                      (self.release_size, self.release_interval, self.hold_timeout))

    def _log(self, msg: str) -> None:
        self.events.appendleft({"t": round(self.clock() - self.started_at, 1), "msg": msg})

    # --------------------------------------------------------------- users
    def join(self, name: str, tickets: int, is_bot: bool = False) -> str:
        tickets = max(1, min(int(tickets), 4))
        with self._lock:
            token = uuid.uuid4().hex
            u = LiveUser(token, next(self._uid), (name or "Guest").strip()[:24], tickets,
                         self.clock(), is_bot)
            self.users[token] = u
            if tickets > self.inv.unbooked_count():
                u.state, u.message = "SOLD_OUT", "Sorry - not enough seats left."
            else:
                self.queue.append(token)
                u.message = "You are in the queue. Seats are released in batches."
                if not is_bot:
                    self._log(f"{u.name} joined the queue for {tickets} ticket(s)")
            self._dispatch()
            return token

    def leave(self, token: str) -> None:
        with self._lock:
            u = self.users.get(token)
            if not u:
                return
            if u.state == "WAITING":
                self.queue.remove(token)
            elif u.state == "PAYING" and u.paying_attempt is None:
                self.inv.cancel_hold(u.hold_attempt, self.clock())
            else:
                return
            u.state, u.message = "LEFT", "You left the queue."
            self._dispatch()

    # ---------------------------------------------------------------- tick
    def tick(self) -> None:
        """Release seats on schedule, expire stale holds, hand out seats."""
        with self._lock:
            now = self.clock()
            while now >= self.next_release_at and self.inv.locked_count() > 0:
                out = self.inv.release(self.release_size, now)
                self.stats["releases"] += 1
                self._log(f"Leak #{self.stats['releases']}: released {len(out)} seats "
                          f"({', '.join(out[:6])}{'...' if len(out) > 6 else ''})")
                self.next_release_at += self.release_interval
            for u in list(self.users.values()):
                grace = self.payment_grace if self._processing(u) else 0.0
                if u.state == "PAYING" and u.hold_deadline is not None and now > u.hold_deadline + grace:
                    self.inv.cancel_hold(u.hold_attempt, now)
                    self.stats["holds_expired"] += 1
                    self._log(f"Hold expired for {u.name}: seats {' '.join(u.hold_seats)} back in pool")
                    self._failure(u, "Your seat hold expired before payment completed.")
            self._dispatch()

    # ---------------------------------------------------------------- pay
    def pay(self, token: str, approve: bool) -> dict:
        with self._lock:
            u = self.users.get(token)
            if not u or u.state != "PAYING":
                return {"ok": False, "error": "No active seat hold to pay for."}
            if u.paying_attempt is not None:
                return {"ok": False, "error": "A payment is already being processed."}
            if self.clock() > u.hold_deadline:
                return {"ok": False, "error": "Hold already expired."}
            aid, amount = u.hold_attempt, self._amount(u.hold_seats)
            u.paying_attempt = aid
            inv, epoch = self.inv, self.epoch
        # the bank call happens OUTSIDE the lock: many users pay concurrently
        approved, ref = self.gateway.charge(amount, approve)
        with self._lock:
            if u.paying_attempt == aid:
                u.paying_attempt = None
            if self.epoch != epoch:          # show was reset while the bank was working
                if approved:
                    self.gateway.refund(ref, amount)
                return {"ok": False, "state": "RESET",
                        "message": "The show was reset during payment; any charge was refunded."}
            now = self.clock()
            if approved:
                seats = inv.confirm(aid, ref, now)
                if seats:
                    u.state, u.seats, u.payment_ref, u.booked_at = "BOOKED", seats, ref, now
                    u.hold_attempt = None
                    u.message = f"Booked! Seats {' '.join(seats)} - payment ref {ref}"
                    self.stats["payments_ok"] += 1
                    self._log(f"{u.name} booked {' '.join(seats)} (Rs {amount:.0f}, {ref})")
                    if self.inv.unbooked_count() == 0:
                        self._sell_out()
                else:   # hold expired while the bank was processing -> refund
                    self.gateway.refund(ref, amount)
                    self.stats["late_refunds"] += 1
                    u.message = "Payment arrived after your hold expired - it has been refunded."
                    self._log(f"Late payment from {u.name} refunded ({ref})")
            else:
                self.stats["payments_declined"] += 1
                if inv.active_hold(aid):
                    inv.cancel_hold(aid, now)
                    self._log(f"Payment declined for {u.name}: seats back in pool")
                    self._failure(u, "Payment declined.")
            self._dispatch()
            return {"ok": approved and u.state == "BOOKED", "state": u.state, "message": u.message}

    # ------------------------------------------------------------- helpers
    @staticmethod
    def _processing(u: LiveUser) -> bool:
        return u.paying_attempt is not None and u.paying_attempt == u.hold_attempt

    def _amount(self, seats: List[str]) -> float:
        return sum(self.inv.seats[s].price for s in seats)

    def _failure(self, u: LiveUser, why: str) -> None:
        u.hold_attempt, u.hold_seats, u.hold_deadline = None, [], None
        if u.tickets > self.inv.unbooked_count():
            u.state, u.message = "SOLD_OUT", why + " No seats left now."
        elif u.attempts <= self.max_retries:
            u.state = "WAITING"
            u.message = why + " You were moved to the back of the queue for one more try."
            self.queue.append(u.token)
        else:
            u.state, u.message = "FAILED", why + " No retries left."

    def _sell_out(self) -> None:
        self._log("SOLD OUT - all seats booked")
        for t in self.queue:
            u = self.users[t]
            u.state, u.message = "SOLD_OUT", "The show is sold out."
        self.queue.clear()

    def _select(self, avail: int) -> Optional[int]:
        for i, t in enumerate(self.queue):
            u = self.users[t]
            if u.tickets <= avail:
                for j in range(i):
                    self.users[self.queue[j]].bypassed += 1
                return i
            if u.bypassed >= self.max_bypass:
                return None
        return None

    def _paying_count(self) -> int:
        return sum(1 for u in self.users.values() if u.state == "PAYING")

    def _dispatch(self) -> None:
        now = self.clock()
        remaining = self.inv.unbooked_count()
        for t in list(self.queue):                      # drop impossible requests
            u = self.users[t]
            if u.tickets > remaining:
                self.queue.remove(t)
                u.state, u.message = "SOLD_OUT", "Not enough seats left for your group."
        while self.queue:
            if self.max_concurrent and self._paying_count() >= self.max_concurrent:
                break
            avail = self.inv.available_count()
            if avail == 0:
                break
            idx = self._select(avail)
            if idx is None:
                break
            token = self.queue.pop(idx)
            u = self.users[token]
            aid = next(_ATTEMPT_IDS)
            seats = self.inv.hold(u.uid, u.tickets, aid, now)
            u.state, u.hold_attempt, u.hold_seats = "PAYING", aid, seats
            u.hold_deadline = now + self.hold_timeout
            u.attempts += 1
            u.first_offer_at = u.first_offer_at or now
            u.message = f"Seats {' '.join(seats)} are held for you - pay within {self.hold_timeout:.0f}s."
            if not u.is_bot:
                self._log(f"Offered {' '.join(seats)} to {u.name}")
        self.stats["peak_paying"] = max(self.stats["peak_paying"], self._paying_count())

    # -------------------------------------------------------------- views
    def status(self, token: str) -> Optional[dict]:
        with self._lock:
            u = self.users.get(token)
            if not u:
                return None
            now = self.clock()
            pos = self.queue.index(token) + 1 if token in self.queue else None
            # Honest chance estimate: seats wanted by people ahead vs seats still unsold.
            seats_ahead = (sum(self.users[t].tickets for t in self.queue[:pos - 1]) if pos else 0)
            remaining = self.inv.unbooked_count() - self.inv.held_count()
            return {"name": u.name, "tickets": u.tickets, "state": u.state, "position": pos,
                    "queue_length": len(self.queue), "message": u.message,
                    "hold_seats": u.hold_seats, "seats": u.seats, "payment_ref": u.payment_ref,
                    "amount": self._amount(u.hold_seats or u.seats),
                    "hold_remaining": max(0.0, u.hold_deadline - now) if u.hold_deadline else None,
                    "hold_timeout": self.hold_timeout, "paying_now": self._processing(u),
                    "hold_id": u.hold_attempt,
                    "seats_ahead": seats_ahead, "seats_unclaimed": max(0, remaining),
                    "seats_in_payment": self.inv.held_count(),
                    "attempts": u.attempts, "uid": u.uid,
                    "next_release_in": max(0.0, self.next_release_at - now) if self.inv.locked_count() else None}

    def snapshot(self) -> dict:
        with self._lock:
            now = self.clock()
            booked = [u for u in self.users.values() if u.state == "BOOKED"]
            waits = [u.booked_at - u.joined_at for u in booked]
            ledger = self.gateway.ledger
            th = self.theatre
            return {
                "show": {"movie": th.movie, "screen": th.screen, "showtime": th.showtime,
                         "rows": list(th.rows_front_to_back), "per_row": th.seats_per_row,
                         "aisles": list(th.aisles_after),
                         "categories": [{"name": c.name, "price": c.price, "rows": list(c.rows)}
                                        for c in th.categories]},
                "config": {"release_size": self.release_size, "release_interval": self.release_interval,
                           "hold_timeout": self.hold_timeout, "max_concurrent": self.max_concurrent,
                           "max_retries": self.max_retries},
                "seats": self.inv.snapshot(),
                "counts": {"locked": self.inv.locked_count(), "available": self.inv.available_count(),
                           "held": self.inv.held_count(), "booked": self.inv.booked_count(),
                           "total": self.inv.total},
                "queue_length": len(self.queue),
                "queue_preview": [{"uid": self.users[t].uid, "name": self.users[t].name,
                                   "tickets": self.users[t].tickets, "bot": self.users[t].is_bot}
                                  for t in self.queue[:12]],
                "paying": self._paying_count(),
                "users_total": len(self.users),
                "users_booked": len(booked),
                "users_failed": sum(u.state in ("FAILED", "SOLD_OUT") for u in self.users.values()),
                "avg_wait": sum(waits) / len(waits) if waits else None,
                "revenue": sum(s.price for s in self.inv.seats.values() if s.booked_by is not None),
                "next_release_in": max(0.0, self.next_release_at - now) if self.inv.locked_count() else None,
                "elapsed": now - self.started_at,
                "stats": dict(self.stats),
                "ledger": {"captured": sum(1 for l in ledger if l[2] == "CAPTURED"),
                           "declined": sum(1 for l in ledger if l[2] == "DECLINED"),
                           "refunded": sum(1 for l in ledger if l[2] == "REFUNDED")},
                "invariants": self.inv.check_invariants(),
                "events": list(self.events)[:25],
                "epoch": self.epoch,
            }


def run_bot(service: LiveBookingService, epoch: str, success_prob: float = 0.8,
            abandon_prob: float = 0.1, think_max: float = 20.0) -> None:
    """A simulated customer: joins, waits, then pays (or not) after thinking."""
    rng = random.Random()
    tickets = rng.choices([1, 2, 3, 4], weights=[35, 45, 10, 10])[0]
    token = service.join(f"Bot-{rng.randint(100, 999)}", tickets, is_bot=True)
    handled = set()                       # hold ids this bot already acted on
    while service.epoch == epoch:
        st = service.status(token)
        if st is None or st["state"] in ("BOOKED", "FAILED", "SOLD_OUT", "LEFT"):
            return
        if st["state"] == "PAYING" and st["hold_id"] not in handled and not st["paying_now"]:
            handled.add(st["hold_id"])
            if rng.random() < abandon_prob:
                continue                              # never pays -> hold will time out
            time.sleep(rng.uniform(1.0, think_max))
            if service.epoch != epoch:
                return
            service.pay(token, rng.random() < success_prob)
        time.sleep(0.4)
