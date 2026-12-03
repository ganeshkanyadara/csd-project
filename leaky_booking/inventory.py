"""Thread-safe seat inventory with the LOCKED -> AVAILABLE -> HELD -> BOOKED
state machine.

This class is the single source of truth for seats in both the discrete-event
simulator and the live (multi-threaded) web prototype.  Every mutation happens
under one re-entrant lock, and ``confirm`` re-validates that the hold still
belongs to the paying attempt, so a seat can never be allocated twice and can
never be booked without a successful payment on a *live* hold.
"""
from __future__ import annotations

import random
import threading
from collections import defaultdict
from typing import Dict, List, Optional, Tuple

from .config import Theatre
from .models import Seat, SeatState


class DoubleBookingError(RuntimeError):
    pass


class SeatInventory:
    def __init__(self, theatre: Theatre, release_order: str = "best_first",
                 rng: Optional[random.Random] = None):
        self._lock = threading.RLock()
        self.theatre = theatre
        self.seats: Dict[str, Seat] = {}
        self._build(theatre)
        self._release_seq: List[str] = self._release_sequence(release_order, rng or random.Random(0))
        self._release_ptr = 0
        self._available: set = set()
        self._holds: Dict[int, Tuple[int, List[str]]] = {}
        self.booking_log: List[dict] = []
        self._counts = {s: 0 for s in SeatState}
        self._counts[SeatState.LOCKED] = len(self.seats)

    # ------------------------------------------------------------------ build
    def _build(self, th: Theatre) -> None:
        center = (th.seats_per_row + 1) / 2
        raw = []
        for cat in th.categories:
            for row_pref, row in enumerate(cat.rows):
                for n in range(1, th.seats_per_row + 1):
                    key = (-cat.price, abs(n - center), row_pref, n)
                    raw.append((key, row, n, cat))
        raw.sort(key=lambda x: x[0])
        for rank, (_, row, n, cat) in enumerate(raw):
            sid = f"{row}{n}"
            self.seats[sid] = Seat(sid, row, n, cat.name, cat.price, rank)

    def _release_sequence(self, order: str, rng: random.Random) -> List[str]:
        by_rank = sorted(self.seats, key=lambda s: self.seats[s].rank)
        if order == "best_first":
            return by_rank
        if order == "front_to_back":
            center = (self.theatre.seats_per_row + 1) / 2
            return sorted(self.seats, key=lambda s: (self.seats[s].row, abs(self.seats[s].number - center)))
        if order == "random":
            seq = by_rank[:]
            rng.shuffle(seq)
            return seq
        if order == "interleaved":   # round-robin over categories, best seats of each first
            buckets = defaultdict(list)
            for sid in by_rank:
                buckets[self.seats[sid].category].append(sid)
            cats = [c.name for c in self.theatre.categories]
            seq, i = [], 0
            while any(buckets[c] for c in cats):
                c = cats[i % len(cats)]
                if buckets[c]:
                    seq.append(buckets[c].pop(0))
                i += 1
            return seq
        raise ValueError(order)

    # ---------------------------------------------------------------- helpers
    def _set_state(self, seat: Seat, new: SeatState) -> None:
        self._counts[seat.state] -= 1
        seat.state = new
        self._counts[new] += 1

    @property
    def total(self) -> int:
        return len(self.seats)

    def count(self, state: SeatState) -> int:
        with self._lock:
            return self._counts[state]

    def locked_count(self) -> int: return self.count(SeatState.LOCKED)
    def available_count(self) -> int: return self.count(SeatState.AVAILABLE)
    def held_count(self) -> int: return self.count(SeatState.HELD)
    def booked_count(self) -> int: return self.count(SeatState.BOOKED)

    def unbooked_count(self) -> int:
        with self._lock:
            return self.total - self._counts[SeatState.BOOKED]

    def active_hold(self, attempt_id: int) -> Optional[Tuple[int, List[str]]]:
        with self._lock:
            return self._holds.get(attempt_id)

    # --------------------------------------------------------------- release
    def release(self, n: int, now: float) -> List[str]:
        """Leak `n` more seats from LOCKED into the AVAILABLE pool."""
        out = []
        with self._lock:
            while len(out) < n and self._release_ptr < len(self._release_seq):
                sid = self._release_seq[self._release_ptr]
                self._release_ptr += 1
                seat = self.seats[sid]
                if seat.state is SeatState.LOCKED:
                    self._set_state(seat, SeatState.AVAILABLE)
                    seat.released_at = now
                    self._available.add(sid)
                    out.append(sid)
        return out

    # ------------------------------------------------------------------ hold
    def _pick(self, k: int) -> Optional[List[str]]:
        avail = sorted(self._available, key=lambda s: self.seats[s].rank)
        if len(avail) < k:
            return None
        if k == 1:
            return [avail[0]]
        by_row = defaultdict(list)
        for sid in avail:
            by_row[self.seats[sid].row].append(self.seats[sid].number)
        best = None
        aisles = set(self.theatre.aisles_after)
        for row, nums in by_row.items():
            nums.sort()
            for i in range(len(nums) - k + 1):
                # k adjacent seats that do not straddle an aisle
                if nums[i + k - 1] - nums[i] == k - 1 and not any(n in aisles for n in nums[i:i + k - 1]):
                    block = [f"{row}{n}" for n in nums[i:i + k]]
                    score = sum(self.seats[s].rank for s in block) / k
                    if best is None or score < best[0]:
                        best = (score, block)
        return best[1] if best else avail[:k]

    def hold(self, user_id: int, k: int, attempt_id: int, now: float) -> Optional[List[str]]:
        """Atomically reserve k released seats for a payment attempt."""
        if k < 1:
            raise ValueError("a hold must be for at least one seat")
        with self._lock:
            if attempt_id in self._holds:
                raise ValueError(f"attempt {attempt_id} already holds seats")
            picked = self._pick(k)
            if picked is None:
                return None
            for sid in picked:
                seat = self.seats[sid]
                assert seat.state is SeatState.AVAILABLE
                self._set_state(seat, SeatState.HELD)
                seat.holder, seat.attempt = user_id, attempt_id
                self._available.discard(sid)
            self._holds[attempt_id] = (user_id, picked)
            return list(picked)

    # --------------------------------------------------------------- confirm
    def confirm(self, attempt_id: int, payment_ref: str, now: float) -> Optional[List[str]]:
        """Book the held seats. Only succeeds while the hold is still live.

        Returns None if the hold expired or was cancelled (the caller must then
        refund the payment); never books a seat twice.
        """
        with self._lock:
            hold = self._holds.get(attempt_id)
            if hold is None:
                return None
            uid, sids = hold
            for sid in sids:
                seat = self.seats[sid]
                if seat.state is SeatState.BOOKED:
                    raise DoubleBookingError(sid)
                if seat.state is not SeatState.HELD or seat.attempt != attempt_id:
                    raise RuntimeError(f"inconsistent hold for {sid}")
            for sid in sids:
                seat = self.seats[sid]
                self._set_state(seat, SeatState.BOOKED)
                seat.booked_by, seat.payment_ref, seat.booked_at = uid, payment_ref, now
                seat.holder = seat.attempt = None
                self.booking_log.append({"seat": sid, "user": uid, "attempt": attempt_id,
                                         "payment_ref": payment_ref, "time": now})
            del self._holds[attempt_id]
            return list(sids)

    def cancel_hold(self, attempt_id: int, now: float) -> List[str]:
        """Payment failed / timed out: seats go straight back to the pool."""
        with self._lock:
            hold = self._holds.pop(attempt_id, None)
            if hold is None:
                return []
            _, sids = hold
            for sid in sids:
                seat = self.seats[sid]
                self._set_state(seat, SeatState.AVAILABLE)
                seat.holder = seat.attempt = None
                self._available.add(sid)
            return list(sids)

    # ------------------------------------------------------------- integrity
    def check_invariants(self) -> List[str]:
        """Return a list of violated invariants (empty = consistent)."""
        errs = []
        with self._lock:
            booked_seats = [b["seat"] for b in self.booking_log]
            if len(booked_seats) != len(set(booked_seats)):
                errs.append("a seat appears twice in the booking log")
            held = [s for _, ss in self._holds.values() for s in ss]
            if len(held) != len(set(held)):
                errs.append("a seat is held by two attempts")
            for sid, seat in self.seats.items():
                if seat.state is SeatState.BOOKED and (seat.booked_by is None or seat.payment_ref is None):
                    errs.append(f"{sid} booked without payment reference")
                if seat.state is SeatState.HELD and sid not in held:
                    errs.append(f"{sid} HELD but no hold record")
                if seat.state is SeatState.AVAILABLE and sid not in self._available:
                    errs.append(f"{sid} AVAILABLE but not in pool")
            for s in SeatState:
                actual = sum(1 for x in self.seats.values() if x.state is s)
                if actual != self._counts[s]:
                    errs.append(f"count mismatch for {s}")
        return errs

    def snapshot(self) -> List[dict]:
        with self._lock:
            return [{"id": s.seat_id, "row": s.row, "n": s.number, "cat": s.category,
                     "price": s.price, "state": s.state.value, "holder": s.holder,
                     "booked_by": s.booked_by}
                    for s in self.seats.values()]
