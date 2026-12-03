"""Payment gateway models.

* ``PaymentGatewayModel`` - stochastic model used by the simulator (latency,
  approval probability, overload behaviour, abandoned payments).
* ``MockPaymentGateway`` - tiny stand-in used by the live web prototype.  It
  never handles card data; the UI just chooses "approve" or "decline".
"""
from __future__ import annotations

import math
import random
import threading
import time
import uuid
from typing import Tuple

from .config import GatewayConfig


class PaymentGatewayModel:
    def __init__(self, cfg: GatewayConfig, rng: random.Random):
        self.cfg = cfg
        self.rng = rng
        cv = max(cfg.latency_cv, 1e-9)
        self._sigma = math.sqrt(math.log(1 + cv * cv))
        self._mu = math.log(cfg.mean_latency) - self._sigma ** 2 / 2

    def load_factor(self, active: int) -> float:
        return active / self.cfg.capacity if self.cfg.capacity else 0.0

    def attempt(self, active_including_this: int) -> Tuple[float, str]:
        """Return (latency_seconds, outcome) for a new payment attempt.

        outcome is one of ``success``, ``declined`` or ``abandoned``.
        """
        c = self.cfg
        latency = self.rng.lognormvariate(self._mu, self._sigma)
        p = c.success_prob
        rho = self.load_factor(active_including_this)
        if rho > 1.0:
            latency *= rho
            p *= max(0.05, 1.0 - c.overload_fail_slope * (rho - 1.0))
        if self.rng.random() < c.abandon_prob:
            return latency, "abandoned"
        return latency, ("success" if self.rng.random() < p else "declined")


class MockPaymentGateway:
    """Simulated bank used by the live prototype (no real money, no card data)."""

    def __init__(self, min_latency: float = 0.4, max_latency: float = 1.2):
        self.min_latency, self.max_latency = min_latency, max_latency
        self._lock = threading.Lock()
        self.ledger = []          # (ref, amount, status)

    def charge(self, amount: float, approve: bool) -> Tuple[bool, str]:
        time.sleep(random.uniform(self.min_latency, self.max_latency))
        ref = "PAY-" + uuid.uuid4().hex[:10].upper()
        with self._lock:
            self.ledger.append((ref, amount, "CAPTURED" if approve else "DECLINED"))
        return approve, ref

    def refund(self, ref: str, amount: float) -> None:
        with self._lock:
            self.ledger.append((ref, -amount, "REFUNDED"))
