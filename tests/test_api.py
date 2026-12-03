"""HTTP-level tests for the Flask prototype (Flask test client, no network)."""
import os
import sys
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app"))
import server  # noqa: E402


class ApiTests(unittest.TestCase):
    def setUp(self):
        self.c = server.app.test_client()
        r = self.c.post("/api/admin/reset", json={"release_size": 6, "release_interval": 100, "hold_timeout": 30})
        self.assertEqual(r.status_code, 200)
        server.service.tick()

    def test_index_page(self):
        r = self.c.get("/")
        self.assertEqual(r.status_code, 200)
        self.assertIn(b"Seat map", r.data)

    def test_full_booking_flow(self):
        r = self.c.post("/api/join", json={"name": "Asha", "tickets": 2}).get_json()
        tok = r["token"]
        self.assertEqual(r["status"]["state"], "PAYING")
        r = self.c.post("/api/pay", json={"token": tok, "approve": True})
        self.assertEqual(r.status_code, 200)
        st = self.c.get(f"/api/status/{tok}").get_json()
        self.assertEqual(st["state"], "BOOKED")
        self.assertEqual(len(st["seats"]), 2)
        state = self.c.get("/api/state").get_json()
        self.assertEqual(state["counts"]["booked"], 2)
        self.assertEqual(state["invariants"], [])

    def test_decline_then_leave(self):
        tok = self.c.post("/api/join", json={"name": "B", "tickets": 1}).get_json()["token"]
        self.c.post("/api/pay", json={"token": tok, "approve": False})
        self.assertEqual(self.c.get(f"/api/status/{tok}").get_json()["state"], "PAYING")  # retried
        self.assertEqual(self.c.post("/api/leave", json={"token": tok}).status_code, 200)
        self.assertEqual(self.c.get(f"/api/status/{tok}").get_json()["state"], "LEFT")
        self.assertEqual(self.c.get("/api/state").get_json()["counts"]["held"], 0)

    def test_bad_inputs_are_400_not_500(self):
        cases = [("/api/join", {"tickets": "abc"}), ("/api/join", {"tickets": None, "name": None}),
                 ("/api/join", {"tickets": 9}), ("/api/join", {"tickets": 0}),
                 ("/api/admin/bots", {"count": "many"}), ("/api/admin/bots", {"count": 0}),
                 ("/api/admin/bots", {"count": 5, "success_prob": 2}),
                 ("/api/admin/reset", {"release_size": "x"}), ("/api/admin/reset", {"release_interval": -1}),
                 ("/api/admin/reset", {"hold_timeout": 0})]
        for url, body in cases:
            r = self.c.post(url, json=body)
            if body.get("tickets") is None and url == "/api/join":
                self.assertEqual(r.status_code, 200)          # missing -> defaults to 1 ticket
                continue
            self.assertEqual(r.status_code, 400, (url, body, r.get_data(as_text=True)))
            self.assertIn("error", r.get_json())

    def test_non_json_bodies_are_handled(self):
        self.assertEqual(self.c.post("/api/join", data="not json").status_code, 200)
        self.assertEqual(self.c.post("/api/pay", data="[1,2]").status_code, 409)
        self.assertEqual(self.c.get("/api/status/unknown").status_code, 404)

    def test_pay_without_hold_is_409(self):
        self.assertEqual(self.c.post("/api/pay", json={"token": "nope"}).status_code, 409)

    def test_html_in_name_is_returned_as_data(self):
        r = self.c.post("/api/join", json={"name": "<img src=x onerror=alert(1)>", "tickets": 1}).get_json()
        self.assertEqual(r["status"]["name"], "<img src=x onerror=alert(1)>"[:24])  # escaped by the UI

    def test_bots_create_consistent_surge(self):
        self.c.post("/api/admin/reset", json={"release_size": 40, "release_interval": 1, "hold_timeout": 10})
        r = self.c.post("/api/admin/bots", json={"count": 60, "success_prob": 0.7})
        self.assertEqual(r.get_json()["spawned"], 60)
        end = time.time() + 6
        while time.time() < end:
            server.service.tick()
            time.sleep(0.1)
        s = self.c.get("/api/state").get_json()
        self.assertEqual(s["invariants"], [])
        self.assertGreater(s["users_total"], 50)
        self.assertEqual(s["users_booked"], s["ledger"]["captured"] - s["ledger"]["refunded"])


if __name__ == "__main__":
    unittest.main()
