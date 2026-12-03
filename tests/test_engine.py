"""Behavioural tests for the leaky-bucket simulator and the baselines."""
import math
import unittest
from dataclasses import replace

from leaky_booking.arrivals import generate_users, load_trace, save_trace
from leaky_booking.config import (ArrivalConfig, GatewayConfig, SimConfig, leaky_bucket,
                                  open_sale, virtual_queue)
from leaky_booking.engine import simulate
from leaky_booking.metrics import consistency_audit, summarize
from leaky_booking.models import TERMINAL, User, UserState

PERFECT_GW = GatewayConfig(capacity=10_000, success_prob=1.0, mean_latency=5.0,
                           latency_cv=0.1, abandon_prob=0.0)
SINGLE = ((1, 1.0),)


def cfg(**kw):
    arrivals = kw.pop("arrivals", ArrivalConfig(n_users=300, pattern="flash"))
    gateway = kw.pop("gateway", GatewayConfig())
    return SimConfig(arrivals=arrivals, gateway=gateway, **kw)


class LeakyBucketTests(unittest.TestCase):
    def test_every_user_ends_in_terminal_state(self):
        res = simulate(leaky_bucket(cfg(seed=3)))
        for u in res.users.values():
            self.assertIn(u.state, TERMINAL)

    def test_consistency_under_failures(self):
        """Common requirement: no duplicate seat, no booking without payment."""
        bad_gw = GatewayConfig(success_prob=0.5, abandon_prob=0.2, mean_latency=60,
                               latency_cv=1.0, capacity=5)
        for seed in range(1, 6):
            for c in (leaky_bucket(cfg(gateway=bad_gw, seed=seed)),
                      virtual_queue(cfg(gateway=bad_gw, seed=seed)),
                      open_sale(cfg(gateway=bad_gw, seed=seed))):
                res = simulate(c)
                audit = consistency_audit(res)
                self.assertTrue(all(v == 0 for v in audit.values()), (c.policy, seed, audit))

    def test_failed_payments_never_book(self):
        never = replace(PERFECT_GW, success_prob=0.0)
        res = simulate(leaky_bucket(cfg(gateway=never)))
        self.assertEqual(res.inventory.booked_count(), 0)
        self.assertTrue(all(u.state is not UserState.BOOKED for u in res.users.values()))

    def test_late_payment_is_refunded_not_booked(self):
        slow = replace(PERFECT_GW, mean_latency=500.0)   # always slower than the hold
        res = simulate(leaky_bucket(cfg(gateway=slow, hold_timeout=60.0)))
        self.assertEqual(res.inventory.booked_count(), 0)
        self.assertTrue(any(a.late_success_refunded for a in res.attempts))
        self.assertTrue(all(a.result == "timeout" for a in res.attempts))

    def test_release_rate_is_respected(self):
        c = leaky_bucket(cfg(gateway=PERFECT_GW), release_size=7, release_interval=20.0)
        res = simulate(c)
        for t, n in res.releases:
            self.assertLessEqual(n, 7)
        times = [t for t, _ in res.releases]
        for a, b in zip(times, times[1:]):
            self.assertAlmostEqual(b - a, 20.0)
        # seats offered by time t never exceed seats released by time t
        for a in res.attempts:
            released_by = sum(n for t, n in res.releases if t <= a.start + 1e-9)
            self.assertLessEqual(sum(len(x.seats) for x in res.attempts
                                     if x.start <= a.start and x.result == "success"), released_by)

    def test_perfect_world_serves_in_arrival_order(self):
        arr = ArrivalConfig(n_users=150, pattern="poisson", duration=100,
                            ticket_dist=SINGLE, mean_patience=math.inf)
        res = simulate(leaky_bucket(cfg(arrivals=arr, gateway=PERFECT_GW), discipline="fifo"))
        booked = sorted((u for u in res.users.values() if u.state is UserState.BOOKED),
                        key=lambda u: u.booked_at)
        self.assertEqual(len(booked), 150)                # under-subscribed: everyone served
        offers = [u.first_offer_at for u in sorted(booked, key=lambda u: u.arrival)]
        self.assertEqual(offers, sorted(offers))          # FIFO offers
        m = summarize(res)
        self.assertEqual(m["total_overtakes"], 0)

    def test_oversubscribed_sells_out_and_rejects_rest(self):
        arr = ArrivalConfig(n_users=500, ticket_dist=SINGLE, mean_patience=math.inf)
        res = simulate(leaky_bucket(cfg(arrivals=arr, gateway=PERFECT_GW)))
        m = summarize(res)
        self.assertEqual(m["seats_sold"], 200)
        self.assertEqual(m["n_booked"], 200)
        self.assertEqual(m["n_sold_out"], 300)
        self.assertFalse(math.isnan(m["sell_out_time"]))

    def test_seat_goes_to_next_user_after_failure(self):
        """Seat released by a failed payment is re-offered to the next user in queue."""
        arr = ArrivalConfig(n_users=40, ticket_dist=SINGLE, mean_patience=math.inf)
        gw = replace(PERFECT_GW, success_prob=0.5)
        res = simulate(leaky_bucket(cfg(arrivals=arr, gateway=gw), release_size=1,
                                    release_interval=1000.0))
        # before the 2nd release, the single released seat bounces between users
        # (in queue order) until exactly one of them pays for it
        first_window = [a for a in res.attempts if a.start < 1000.0]
        self.assertGreater(len(first_window), 1)
        self.assertTrue(all(a.seats == first_window[0].seats for a in first_window))
        self.assertEqual(sum(a.result == "success" for a in first_window), 1)
        self.assertEqual(first_window[-1].result, "success")
        uids = [a.uid for a in first_window]
        self.assertEqual(uids, sorted(uids))     # offered to users in arrival order

    def test_bucket_overflow(self):
        arr = ArrivalConfig(n_users=600, pattern="flash", burst_fraction=1.0, burst_tau=5)
        res = simulate(leaky_bucket(cfg(arrivals=arr, bucket_capacity=50)))
        m = summarize(res)
        self.assertGreater(m["n_overflow"], 0)
        self.assertLessEqual(m["max_queue_length"], 50)

    def test_patience_abandonment(self):
        arr = ArrivalConfig(n_users=600, mean_patience=30.0)
        m = summarize(simulate(leaky_bucket(cfg(arrivals=arr), release_size=2, release_interval=30)))
        self.assertGreater(m["n_abandoned"], 0)

    def test_retry_limit(self):
        never = replace(PERFECT_GW, success_prob=0.0)
        arr = ArrivalConfig(n_users=20, ticket_dist=SINGLE, mean_patience=math.inf)
        for retries in (0, 2):
            res = simulate(leaky_bucket(cfg(arrivals=arr, gateway=never, max_retries=retries)))
            for u in res.users.values():
                self.assertLessEqual(u.attempts, retries + 1)

    def test_deterministic_given_seed(self):
        a = summarize(simulate(leaky_bucket(cfg(seed=11))))
        b = summarize(simulate(leaky_bucket(cfg(seed=11))))
        same = lambda x, y: x == y or (isinstance(x, float) and math.isnan(x) and math.isnan(y))
        self.assertEqual(a.keys(), b.keys())
        self.assertTrue(all(same(a[k], b[k]) for k in a))

    def test_strict_fifo_blocks_but_first_eligible_does_not(self):
        users = [User(0, 0.0, 4), User(1, 0.1, 1), User(2, 0.2, 1)]
        base = cfg(gateway=PERFECT_GW)
        fifo = simulate(leaky_bucket(base, release_size=2, release_interval=50, discipline="fifo"), users)
        fe = simulate(leaky_bucket(base, release_size=2, release_interval=50,
                                   discipline="first_eligible"), users)
        # FIFO: group of 4 waits for 2 releases; singles wait behind it
        self.assertLess(fifo.users[0].first_offer_at, fifo.users[1].first_offer_at)
        # first-eligible: the singles are served from the first release
        self.assertAlmostEqual(fe.users[1].first_offer_at, 0.1)    # served on arrival
        self.assertGreaterEqual(fifo.users[1].first_offer_at, 50.0)  # blocked until 2nd release
        self.assertGreater(fe.users[0].first_offer_at, 0.0)


    def test_fair_eligible_prevents_group_starvation(self):
        """first_eligible starves groups of 4 when R is small; fair_eligible does not."""
        base = cfg(arrivals=ArrivalConfig(n_users=1000))
        fe = summarize(simulate(leaky_bucket(base, 3, 6.0, discipline="first_eligible")))
        fair = summarize(simulate(leaky_bucket(base, 3, 6.0, discipline="fair_eligible")))
        self.assertEqual(fe["success_rate_group_4"], 0.0)
        self.assertGreater(fair["success_rate_group_4"], 0.05)

    def test_fair_eligible_reserves_after_max_bypass(self):
        users = [User(0, 0.0, 4)] + [User(i, 0.01 * i, 1) for i in range(1, 6)]
        c = replace(leaky_bucket(cfg(gateway=PERFECT_GW), 2, 50.0, discipline="fair_eligible"),
                    max_bypass=2)
        res = simulate(c, users)
        self.assertEqual(res.users[0].state, UserState.BOOKED)
        # exactly two singles jump the group before seats are held back for it
        before = [u for u in res.users.values() if u.uid and u.first_offer_at < res.users[0].first_offer_at]
        self.assertEqual(len(before), 2)


class BaselineTests(unittest.TestCase):
    def test_virtual_queue_respects_gateway_limit(self):
        res = simulate(virtual_queue(cfg(), gateways=7))
        self.assertLessEqual(max(r[6] for r in res.timeseries), 7)

    def test_open_sale_releases_everything_immediately(self):
        res = simulate(open_sale(cfg()))
        self.assertEqual(res.releases[0], (0.0, 200))

    def test_leaky_bucket_reduces_peak_load_vs_open_sale(self):
        lb = summarize(simulate(leaky_bucket(cfg(arrivals=ArrivalConfig(n_users=1000)))))
        op = summarize(simulate(open_sale(cfg(arrivals=ArrivalConfig(n_users=1000)))))
        self.assertLess(lb["peak_concurrent_payments"], op["peak_concurrent_payments"])
        self.assertLess(lb["payment_failure_rate"], op["payment_failure_rate"])


class TraceTests(unittest.TestCase):
    def test_trace_roundtrip(self):
        import os
        import tempfile
        users = generate_users(ArrivalConfig(n_users=50), seed=5)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = os.path.join(tmp.name, "t.csv")
        save_trace(users, path)
        back = load_trace(path)
        self.assertEqual([u.uid for u in back], [u.uid for u in users])
        self.assertEqual([u.tickets for u in back], [u.tickets for u in users])
        c = leaky_bucket(cfg(arrivals=ArrivalConfig(pattern="trace", trace_path=path)))
        self.assertEqual(len(simulate(c).users), 50)


if __name__ == "__main__":
    unittest.main()
