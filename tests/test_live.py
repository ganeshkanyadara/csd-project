"""Tests for the real-time service (deterministic fake clock, instant gateway)."""
import threading
import unittest

from leaky_booking.live import LiveBookingService
from leaky_booking.payment import MockPaymentGateway


class FakeClock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


def make(**kw):
    clock = FakeClock()
    svc = LiveBookingService(clock=clock, gateway=MockPaymentGateway(0, 0), **kw)
    return svc, clock


class LiveServiceTests(unittest.TestCase):
    def test_release_schedule(self):
        svc, clock = make(release_size=5, release_interval=10)
        svc.tick()
        self.assertEqual(svc.inv.available_count(), 5)        # first leak at t=0
        clock.t = 9.9; svc.tick()
        self.assertEqual(svc.inv.available_count(), 5)
        clock.t = 30.0; svc.tick()                            # catches up: t=10,20,30
        self.assertEqual(svc.inv.available_count(), 20)

    def test_join_hold_pay_book(self):
        svc, clock = make(release_size=4, release_interval=10)
        svc.tick()
        tok = svc.join("Asha", 2)
        st = svc.status(tok)
        self.assertEqual(st["state"], "PAYING")
        self.assertEqual(len(st["hold_seats"]), 2)
        r = svc.pay(tok, True)
        self.assertTrue(r["ok"])
        self.assertEqual(svc.status(tok)["state"], "BOOKED")
        self.assertEqual(svc.inv.booked_count(), 2)

    def test_decline_passes_seats_to_next_user(self):
        svc, clock = make(release_size=1, release_interval=100, max_retries=0)
        svc.tick()
        a = svc.join("A", 1)
        b = svc.join("B", 1)
        seat = svc.status(a)["hold_seats"]
        self.assertEqual(svc.status(b)["state"], "WAITING")
        svc.pay(a, False)
        self.assertEqual(svc.status(a)["state"], "FAILED")
        self.assertEqual(svc.status(b)["hold_seats"], seat)     # same seat, next in line
        self.assertEqual(svc.inv.booked_count(), 0)

    def test_expired_hold_is_never_booked(self):
        svc, clock = make(release_size=1, release_interval=100, hold_timeout=30, max_retries=0)
        svc.tick()
        a = svc.join("A", 1)
        clock.t = 31; svc.tick()
        self.assertEqual(svc.status(a)["state"], "FAILED")
        self.assertEqual(svc.inv.available_count(), 1)          # seat back in the pool
        r = svc.pay(a, True)
        self.assertFalse(r["ok"])
        self.assertEqual(svc.inv.booked_count(), 0)

    def test_payment_racing_expiry_gets_refunded(self):
        clock = FakeClock()

        class SlowGateway(MockPaymentGateway):
            def charge(self, amount, approve):
                clock.t += 100            # bank takes longer than the hold
                svc.tick()                # expiry runs while bank is processing
                return super().charge(amount, approve)

        svc = LiveBookingService(clock=clock, gateway=SlowGateway(0, 0), release_size=1,
                                 release_interval=1000, hold_timeout=30)
        svc.tick()
        a = svc.join("A", 1)
        r = svc.pay(a, True)
        self.assertFalse(r["ok"])
        self.assertEqual(svc.inv.booked_count(), 0)
        self.assertEqual(svc.stats["late_refunds"], 1)
        self.assertEqual([l[2] for l in svc.gateway.ledger], ["CAPTURED", "REFUNDED"])

    def test_many_concurrent_customers_consistent(self):
        svc, clock = make(release_size=200, release_interval=1)
        svc.tick()
        tokens = [svc.join(f"U{i}", 1 + i % 4) for i in range(150)]

        def customer(tok, i):
            for _ in range(5):
                st = svc.status(tok)
                if st["state"] == "PAYING":
                    svc.pay(tok, i % 3 != 0)
                elif st["state"] in ("BOOKED", "FAILED", "SOLD_OUT"):
                    return

        threads = [threading.Thread(target=customer, args=(t, i)) for i, t in enumerate(tokens)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(svc.inv.check_invariants(), [])
        booked = [s for t in tokens for s in svc.status(t)["seats"]]
        self.assertEqual(len(booked), len(set(booked)))
        self.assertEqual(len(booked), svc.inv.booked_count())
        self.assertEqual(svc.stats["payments_ok"], sum(1 for t in tokens if svc.status(t)["state"] == "BOOKED"))


if __name__ == "__main__":
    unittest.main()
