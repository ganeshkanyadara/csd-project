"""Domain objects: seats, users and payment attempts."""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from enum import Enum
from typing import List, Optional


class SeatState(str, Enum):
    LOCKED = "LOCKED"          # not yet released by the leaky bucket
    AVAILABLE = "AVAILABLE"    # released, free to be offered
    HELD = "HELD"              # temporarily reserved for a user who is paying
    BOOKED = "BOOKED"          # confirmed after successful payment


@dataclass
class Seat:
    seat_id: str
    row: str
    number: int
    category: str
    price: float
    rank: int                  # 0 = best seat in the house
    state: SeatState = SeatState.LOCKED
    holder: Optional[int] = None
    attempt: Optional[int] = None
    booked_by: Optional[int] = None
    payment_ref: Optional[str] = None
    released_at: Optional[float] = None
    booked_at: Optional[float] = None


class UserState(str, Enum):
    NOT_ARRIVED = "NOT_ARRIVED"
    WAITING = "WAITING"            # in the bucket / queue
    PAYING = "PAYING"              # holding seats, payment in progress
    BOOKED = "BOOKED"              # terminal: success
    SOLD_OUT = "SOLD_OUT"          # terminal: no seats left for this request
    OVERFLOW = "OVERFLOW"          # terminal: bucket full on arrival
    ABANDONED = "ABANDONED"        # terminal: ran out of patience in queue
    PAYMENT_FAILED = "PAYMENT_FAILED"  # terminal: failed and no retries left
    UNSERVED = "UNSERVED"          # terminal: simulation horizon reached


TERMINAL = {UserState.BOOKED, UserState.SOLD_OUT, UserState.OVERFLOW,
            UserState.ABANDONED, UserState.PAYMENT_FAILED, UserState.UNSERVED}


@dataclass
class User:
    uid: int
    arrival: float
    tickets: int = 1
    patience: float = math.inf
    state: UserState = UserState.NOT_ARRIVED
    enqueued_at: Optional[float] = None
    first_offer_at: Optional[float] = None
    booked_at: Optional[float] = None
    finished_at: Optional[float] = None
    attempts: int = 0
    seats: List[str] = field(default_factory=list)
    overtaken_by_count: int = 0   # (computed later) how many later arrivals were served first
    skipped_ahead: int = 0        # earlier arrivals still waiting when this user got an offer
    bypassed: int = 0             # times a later user was served while this one could not fit
    failures: List[str] = field(default_factory=list)

    @property
    def deadline(self) -> float:
        return self.arrival + self.patience


@dataclass
class PaymentAttempt:
    aid: int
    uid: int
    seats: List[str]
    amount: float
    start: float
    planned_latency: float
    planned_outcome: str           # success | declined | abandoned
    load_at_start: int
    end: Optional[float] = None
    result: Optional[str] = None   # success | declined | timeout | abandoned
    late_success_refunded: bool = False
