"""Regression tests for bugs found during the deep-testing pass."""
import contextlib
import os
import io
import math
import threading
import time
import unittest
from dataclasses import replace

from leaky_booking import live
from leaky_booking.cli import main as cli_main
from leaky_booking.config import (ArrivalConfig, GatewayConfig, SimConfig, Theatre, leaky_bucket,
                                  open_sale, virtual_queue)
from leaky_booking.engine import simulate
from leaky_booking.inventory import SeatInventory
from leaky_booking.live import LiveBookingService
from leaky_booking.metrics import consistency_audit
from leaky_booking.models import SeatState, UserState
from leaky_booking.payment import MockPaymentGateway


class FakeClock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


class EngineRegressions(unittest.TestCase):
    def test_horizon_aborts_in_flight_payments(self):
        """Bug: hitting max_time left users PAYING and seats HELD forever."""
        gw = GatewayConfig(success_prob=0.0, abandon_prob=1.0, capacity=1000)
        cfg = replace(open_sale(SimConfig(gateway=gw, arrivals=ArrivalConfig(n_users=300))),
                      hold_timeout=1000.0, max_time=1500.0)
        res = simulate(cfg)
        self.assertTrue(res.horizon_hit)
        self.assertEqual(res.inventory.held_count(), 0)
        self.assertFalse(any(u.state in (UserState.PAYING, UserState.WAITING) for u in res.users.values()))
        self.assertTrue(all(a.result is not None for a in res.attempts))
        self.assertTrue(all(v == 0 for v in consistency_audit(res).values()))

    def test_audit_has_strengthened_checks(self):
        audit = consistency_audit(simulate(leaky_bucket(SimConfig())))
        for key in ("bookings_after_hold_expiry", "bookings_of_unreleased_seats",
                    "seat_owner_mismatch", "seats_left_held"):
            self.assertEqual(audit[key], 0)


class ConfigRegressions(unittest.TestCase):
    def test_invalid_values_raise_value_error(self):
        base = SimConfig()
        bad = [lambda: leaky_bucket(base, 0, 15), lambda: leaky_bucket(base, 10, 0),
               lambda: virtual_queue(base, 0),
               lambda: leaky_bucket(replace(base, gateway=replace(base.gateway, success_prob=1.5))),
               lambda: leaky_bucket(replace(base, arrivals=replace(base.arrivals, n_users=-1))),
               lambda: leaky_bucket(replace(base, bucket_capacity=0)),
               lambda: leaky_bucket(replace(base, arrivals=replace(base.arrivals, ticket_dist=((0, 1.0),))))]
        for make in bad:
            with self.assertRaises(ValueError):
                make()

    def test_ticket_weights_need_not_sum_to_one(self):
        arr = ArrivalConfig(n_users=400, ticket_dist=((1, 3), (2, 1)))
        res = simulate(leaky_bucket(SimConfig(arrivals=arr)))
        ones = sum(u.tickets == 1 for u in res.users.values())
        self.assertTrue(250 < ones < 350)           # ~75% singles

    def test_cli_rejects_bad_arguments_cleanly(self):
        for args in (["--release-size", "0"], ["--interval", "0"], ["--success-prob", "1.5"],
                     ["--policy", "virtual_queue", "--gateways", "0"], ["--trace", "no_such_file.csv"]):
            err = io.StringIO()
            with contextlib.redirect_stderr(err), self.assertRaises(SystemExit) as cm:
                cli_main(args)
            self.assertEqual(cm.exception.code, 2, args)
            self.assertIn("error:", err.getvalue())
            self.assertNotIn("Traceback", err.getvalue())


class InventoryRegressions(unittest.TestCase):
    def test_groups_do_not_straddle_an_aisle(self):
        th = Theatre()                               # aisles after seats 4 and 16
        inv = SeatInventory(th)
        inv.release(th.total_seats, 0)
        # hold every released seat except A3..A7, so only those five remain free
        keep = {f"A{n}" for n in (3, 4, 5, 6, 7)}
        for aid, sid in enumerate(sorted(set(inv.seats) - keep), start=1):
            inv._available.discard(sid)
        block = inv.hold(1, 3, attempt_id=999, now=0)
        nums = sorted(inv.seats[s].number for s in block)
        self.assertEqual(nums, [5, 6, 7])           # 3-4-5 would cross the aisle

    def test_front_to_back_uses_row_center(self):
        th = Theatre(seats_per_row=8)
        seq = SeatInventory(th, "front_to_back").release(2, 0)
        self.assertEqual(sorted(int(s[1:]) for s in seq), [4, 5])   # centre of an 8-seat row


class LiveRegressions(unittest.TestCase):
    def test_reset_during_payment_cannot_book_new_show(self):
        """Bug: an old payment finishing after reset booked a seat held by a new user."""
        clock = FakeClock()
        entered, release = threading.Event(), threading.Event()

        class SlowGW(MockPaymentGateway):
            def charge(self, amount, approve):
                entered.set()
                release.wait(5)
                return super().charge(amount, approve)

        svc = LiveBookingService(clock=clock, gateway=SlowGW(0, 0), release_size=5, release_interval=100)
        svc.tick()
        old = svc.join("Old", 1)
        result = {}
        th = threading.Thread(target=lambda: result.update(svc.pay(old, True)))
        th.start()
        entered.wait(2)
        svc.reset(release_size=5, release_interval=100)
        svc.tick()
        new = svc.join("New", 1)
        release.set()
        th.join()
        self.assertFalse(result["ok"])
        self.assertEqual(svc.inv.booked_count(), 0)
        self.assertEqual(svc.status(new)["state"], "PAYING")
        self.assertEqual(svc.gateway.ledger[-1][2], "REFUNDED")
        self.assertEqual(svc.inv.check_invariants(), [])

    def test_bot_pays_again_when_reoffered_same_seats(self):
        """Bug: a bot re-offered identical seats never paid the second hold."""
        svc = LiveBookingService(gateway=MockPaymentGateway(0, 0), release_size=4,
                                 release_interval=1000, hold_timeout=6, max_retries=3)
        svc.tick()
        calls = []
        orig = svc.pay

        def pay(tok, approve):
            calls.append(1)
            return orig(tok, len(calls) > 1)         # first declined, then approved
        svc.pay = pay
        t = threading.Thread(target=live.run_bot, args=(svc, svc.epoch, 1.0, 0.0, 0.5), daemon=True)
        t.start()
        deadline = time.time() + 10
        tok = None
        while time.time() < deadline:
            svc.tick()
            tok = next(iter(svc.users), None)
            if tok and svc.status(tok)["state"] in ("BOOKED", "FAILED", "SOLD_OUT"):
                break
            time.sleep(0.1)
        self.assertEqual(svc.status(tok)["state"], "BOOKED")
        self.assertEqual(len(calls), 2)
        self.assertEqual(svc.stats["holds_expired"], 0)

    def test_payment_in_progress_gets_grace_not_refund(self):
        clock = FakeClock()

        class GW(MockPaymentGateway):
            def charge(self, amount, approve):
                clock.t += 10                        # bank takes 10 s
                svc.tick()
                return super().charge(amount, approve)

        svc = LiveBookingService(clock=clock, gateway=GW(0, 0), release_size=1, release_interval=1000,
                                 hold_timeout=30, payment_grace=15)
        svc.tick()
        a = svc.join("A", 1)
        clock.t = 25                                 # clicks Pay 5 s before the deadline
        r = svc.pay(a, True)
        self.assertTrue(r["ok"])
        self.assertEqual(svc.stats["late_refunds"], 0)

    def test_second_pay_click_is_rejected_while_processing(self):
        entered, release = threading.Event(), threading.Event()

        class SlowGW(MockPaymentGateway):
            def charge(self, amount, approve):
                entered.set()
                release.wait(5)
                return super().charge(amount, approve)

        svc = LiveBookingService(gateway=SlowGW(0, 0), release_size=2, release_interval=1000)
        svc.tick()
        a = svc.join("A", 1)
        th = threading.Thread(target=svc.pay, args=(a, True))
        th.start()
        entered.wait(2)
        self.assertFalse(svc.pay(a, True)["ok"])     # double click
        release.set()
        th.join()
        self.assertEqual(svc.inv.booked_count(), 1)
        self.assertEqual(sum(1 for l in svc.gateway.ledger if l[2] == "CAPTURED"), 1)


class TraceValidationRegressions(unittest.TestCase):
    """Bug: 0-ticket rows crashed, duplicate ids silently dropped users, bad rows were accepted."""

    def _trace(self, text):
        import tempfile
        fd, path = tempfile.mkstemp(suffix=".csv")
        with os.fdopen(fd, "w", newline="") as f:
            f.write(text)
        self.addCleanup(os.remove, path)
        return path

    def test_bad_rows_raise_clear_errors(self):
        from leaky_booking.arrivals import load_trace
        bad = {"tickets must be >= 1": "user_id,arrival_time,tickets\n1,0.5,0\n",
               "arrival_time must be": "user_id,arrival_time\n1,-3\n",
               "duplicate user_id": "user_id,arrival_time\n1,0.5\n1,0.7\n",
               "missing column": "uid,time\n1,0.5\n",
               "line 2": "user_id,arrival_time\n1,abc\n"}
        for needle, text in bad.items():
            with self.assertRaises(ValueError) as cm:
                load_trace(self._trace(text))
            self.assertIn(needle, str(cm.exception))

    def test_optional_columns_default(self):
        from leaky_booking.arrivals import load_trace
        users = load_trace(self._trace("user_id,arrival_time\n2,1.0\n1,0.5\n"))
        self.assertEqual([u.uid for u in users], [1, 2])          # sorted by arrival
        self.assertTrue(all(u.tickets == 1 and math.isinf(u.patience) for u in users))

    def test_engine_rejects_invalid_users(self):
        from leaky_booking.models import User
        cfg = leaky_bucket(SimConfig())
        for users in ([User(1, 0.0, 0)], [User(1, 0.0, 1), User(1, 1.0, 1)], [User(1, -1.0, 1)]):
            with self.assertRaises(ValueError):
                simulate(cfg, users)


class FuzzSmoke(unittest.TestCase):
    def test_random_configurations_hold_all_invariants(self):
        from tests.fuzz_harness import main as fuzz
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(fuzz(250, seed=777), 0)


if __name__ == "__main__":
    unittest.main()
