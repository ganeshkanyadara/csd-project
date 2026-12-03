"""Unit + concurrency tests for the seat inventory (consistency guarantees)."""
import random
import threading
import unittest

from leaky_booking.config import Theatre
from leaky_booking.inventory import SeatInventory
from leaky_booking.models import SeatState


class InventoryTests(unittest.TestCase):
    def setUp(self):
        self.th = Theatre()
        self.inv = SeatInventory(self.th)

    def test_all_seats_start_locked(self):
        self.assertEqual(self.inv.total, 200)
        self.assertEqual(self.inv.locked_count(), 200)
        self.assertEqual(self.inv.available_count(), 0)

    def test_release_is_bounded_and_ordered(self):
        out = self.inv.release(10, 0.0)
        self.assertEqual(len(out), 10)
        self.assertEqual(self.inv.available_count(), 10)
        ranks = [self.inv.seats[s].rank for s in out]
        self.assertEqual(ranks, sorted(ranks))         # best seats first
        self.assertEqual(self.inv.seats[out[0]].category, "Recliner")
        self.inv.release(1000, 1.0)                     # cannot release more than exist
        self.assertEqual(self.inv.locked_count(), 0)
        self.assertEqual(self.inv.available_count(), 200)

    def test_cannot_hold_unreleased_seats(self):
        self.assertIsNone(self.inv.hold(1, 1, attempt_id=1, now=0))
        self.inv.release(2, 0)
        self.assertIsNone(self.inv.hold(1, 3, attempt_id=1, now=0))   # only 2 released

    def test_group_gets_adjacent_seats(self):
        self.inv.release(40, 0)
        seats = self.inv.hold(7, 4, attempt_id=1, now=0)
        rows = {self.inv.seats[s].row for s in seats}
        nums = sorted(self.inv.seats[s].number for s in seats)
        self.assertEqual(len(rows), 1)
        self.assertEqual(nums, list(range(nums[0], nums[0] + 4)))

    def test_hold_confirm_flow(self):
        self.inv.release(5, 0)
        seats = self.inv.hold(42, 2, attempt_id=9, now=1)
        self.assertEqual(self.inv.held_count(), 2)
        booked = self.inv.confirm(9, "REF1", now=2)
        self.assertEqual(booked, seats)
        for s in seats:
            self.assertEqual(self.inv.seats[s].state, SeatState.BOOKED)
            self.assertEqual(self.inv.seats[s].booked_by, 42)
        self.assertEqual(self.inv.check_invariants(), [])

    def test_failed_payment_returns_seats_to_pool(self):
        self.inv.release(3, 0)
        seats = self.inv.hold(1, 3, attempt_id=1, now=0)
        self.assertEqual(self.inv.available_count(), 0)
        self.inv.cancel_hold(1, now=5)
        self.assertEqual(self.inv.available_count(), 3)
        self.assertIsNone(self.inv.confirm(1, "LATE", now=6))   # expired hold never books
        self.assertEqual(self.inv.booked_count(), 0)
        again = self.inv.hold(2, 3, attempt_id=2, now=6)         # next user can get them
        self.assertEqual(sorted(again), sorted(seats))

    def test_double_confirm_is_impossible(self):
        self.inv.release(1, 0)
        self.inv.hold(1, 1, attempt_id=1, now=0)
        self.assertIsNotNone(self.inv.confirm(1, "A", 1))
        self.assertIsNone(self.inv.confirm(1, "A", 2))
        self.assertEqual(len(self.inv.booking_log), 1)

    def test_release_orders(self):
        for order in ("best_first", "front_to_back", "interleaved", "random"):
            inv = SeatInventory(self.th, order, random.Random(3))
            out = inv.release(200, 0)
            self.assertEqual(len(set(out)), 200, order)
        inter = SeatInventory(self.th, "interleaved").release(3, 0)
        cats = [self.inv.seats[s].category for s in inter]
        self.assertEqual(cats, ["Recliner", "Prime", "Classic"])

    def test_concurrent_threads_never_double_book(self):
        """60 threads race for 50 seats; each seat must be booked exactly once."""
        inv = SeatInventory(self.th)
        inv.release(50, 0)
        barrier = threading.Barrier(60)
        lock = threading.Lock()
        aid_counter = iter(range(1, 10_000))
        winners = []

        def worker(uid):
            barrier.wait()
            for _ in range(20):
                with lock:
                    aid = next(aid_counter)
                seats = inv.hold(uid, random.choice([1, 2]), aid, 0)
                if seats is None:
                    if inv.available_count() == 0 and inv.held_count() == 0:
                        return
                    continue
                if random.random() < 0.6:
                    if inv.confirm(aid, f"P{aid}", 1):
                        with lock:
                            winners.append((uid, seats))
                        return
                else:
                    inv.cancel_hold(aid, 1)

        threads = [threading.Thread(target=worker, args=(i,)) for i in range(60)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        booked = [s for _, ss in winners for s in ss]
        self.assertEqual(len(booked), len(set(booked)))
        self.assertEqual(len(booked), inv.booked_count())
        self.assertEqual(inv.check_invariants(), [])


if __name__ == "__main__":
    unittest.main()
