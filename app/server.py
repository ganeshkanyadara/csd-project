"""Live web prototype: leaky-bucket movie ticket booking.

    python app/server.py            # then open http://127.0.0.1:5000

Open the page in several browser tabs (each tab is a different customer), or
press "Spawn bots" to create a booking surge, and watch seats leak out in
batches, get held, paid for and confirmed in real time.
"""
from __future__ import annotations

import os
import sys
import threading
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from flask import Flask, jsonify, render_template, request  # noqa: E402

from leaky_booking.live import LiveBookingService, run_bot  # noqa: E402

app = Flask(__name__, template_folder="templates", static_folder="static")
service = LiveBookingService(release_size=10, release_interval=10.0, hold_timeout=45.0)


def ticker() -> None:
    while True:
        service.tick()
        time.sleep(0.2)


@app.get("/")
def index():
    return render_template("index.html")


class BadRequest(ValueError):
    pass


def _body() -> dict:
    data = request.get_json(force=True, silent=True)
    return data if isinstance(data, dict) else {}


def _num(data: dict, key: str, default, lo, hi, cast=float):
    """Read a numeric field, rejecting junk with a 400 instead of crashing."""
    raw = data.get(key, default)
    if raw is None or raw == "":
        raw = default
    try:
        val = cast(raw)
    except (TypeError, ValueError):
        raise BadRequest(f"'{key}' must be a number")
    if isinstance(val, float) and val != val:      # NaN
        raise BadRequest(f"'{key}' must be a number")
    if not lo <= val <= hi:
        raise BadRequest(f"'{key}' must be between {lo} and {hi}")
    return val


@app.errorhandler(BadRequest)
def _bad_request(e):
    return jsonify({"ok": False, "error": str(e)}), 400


@app.post("/api/join")
def join():
    data = _body()
    tickets = _num(data, "tickets", 1, 1, 4, int)
    name = str(data.get("name") or "Guest")
    token = service.join(name, tickets)
    return jsonify({"token": token, "status": service.status(token)})


@app.get("/api/status/<token>")
def status(token):
    st = service.status(token)
    return (jsonify(st), 200) if st else (jsonify({"error": "unknown token"}), 404)


@app.post("/api/pay")
def pay():
    data = _body()
    result = service.pay(str(data.get("token", "")), bool(data.get("approve", True)))
    return jsonify(result), (200 if result.get("ok") or "state" in result else 409)


@app.post("/api/leave")
def leave():
    service.leave(str(_body().get("token", "")))
    return jsonify({"ok": True})


@app.get("/api/state")
def state():
    return jsonify(service.snapshot())


@app.post("/api/admin/bots")
def bots():
    data = _body()
    n = _num(data, "count", 50, 1, 500, int)
    p = _num(data, "success_prob", 0.8, 0.0, 1.0)
    abandon = _num(data, "abandon_prob", 0.1, 0.0, 1.0)
    epoch = service.epoch
    for _ in range(n):
        threading.Thread(target=run_bot, args=(service, epoch, p, abandon), daemon=True).start()
    return jsonify({"spawned": n})


@app.post("/api/admin/reset")
def reset():
    d = _body()
    service.reset(release_size=_num(d, "release_size", 10, 1, 10_000, int),
                  release_interval=_num(d, "release_interval", 10, 1, 3600),
                  hold_timeout=_num(d, "hold_timeout", 45, 5, 3600),
                  max_concurrent=_num(d, "max_concurrent", 0, 0, 10_000, int) or None)
    return jsonify({"ok": True})


if __name__ == "__main__":
    threading.Thread(target=ticker, daemon=True).start()
    port = int(os.environ.get("PORT", 5000))
    # 127.0.0.1 by default: reach a remote deployment through SSH port forwarding
    host = os.environ.get("HOST", "127.0.0.1")
    print(f"Leaky-bucket booking prototype on http://{host}:{port}", flush=True)
    app.run(host=host, port=port, threaded=True, debug=False)
