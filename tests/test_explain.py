"""The narrated demo (leaky_booking/explain.py) must stay correct and readable."""
import contextlib
import io
import unittest

from leaky_booking import explain
from leaky_booking.engine import simulate
from leaky_booking.metrics import consistency_audit


def _run(*args) -> str:
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        explain.main(list(args))
    return buf.getvalue()


class TestExplain(unittest.TestCase):
    def test_every_policy_passes_its_rule_checks(self):
        for pol in ("leaky_bucket", "hybrid", "virtual_queue", "open_sale"):
            out = _run("--policy", pol)
            self.assertIn("[PASS]", out, pol)
            self.assertNotIn("[FAIL]", out, pol)

    def test_default_story_shows_every_case(self):
        out = _run()
        for phrase in ("LEAK:", "HELD", "BOOKED", "DECLINED", "EXPIRED", "BACK of the queue",
                       "REFUNDED, not booked", "SOLD OUT", "skips Ben"):
            self.assertIn(phrase, out)

    def test_narrated_seat_row_matches_engine(self):
        """The picture rebuilt from events must end exactly like the real inventory."""
        for seed in range(1, 15):
            res = simulate(explain.demo_config(seed=seed), explain.demo_users())
            order = sorted(res.inventory.seats, key=lambda s: res.inventory.seats[s].number)
            nar = explain.Narrator(order)
            for e in res.events:
                nar.say(e)
            self.assertEqual(nar.state, {s: res.inventory.seats[s].state.value for s in order}, seed)
            self.assertEqual(nar.queue, [], seed)
            self.assertTrue(all(v == 0 for v in consistency_audit(res).values()), seed)


if __name__ == "__main__":
    unittest.main()
