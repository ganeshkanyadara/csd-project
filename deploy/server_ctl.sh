#!/usr/bin/env bash
# Run the booking web app in the background on a server.
#
#   deploy/server_ctl.sh setup     # create .venv and install requirements (once)
#   deploy/server_ctl.sh start     # start in background (survives logout)
#   deploy/server_ctl.sh stop
#   deploy/server_ctl.sh restart
#   deploy/server_ctl.sh status
#
# PORT defaults to 3000 and HOST to 0.0.0.0 (all interfaces). On the course
# server (container stu123_sys1), container port 3000 is published as host
# port 3500, so the app is reachable at http://10.1.75.79:3500.
set -euo pipefail

cd "$(dirname "$0")/.."
PORT="${PORT:-3000}"
HOST="${HOST:-0.0.0.0}"
PY=".venv/bin/python"
PIDFILE="deploy/server.pid"
LOG="deploy/server.log"

running() { [[ -f "$PIDFILE" ]] && kill -0 "$(cat "$PIDFILE")" 2>/dev/null; }

case "${1:-status}" in
  setup)
    if [[ -d deploy/wheels ]]; then
      # offline server: venv without pip, install pre-downloaded wheels with the system pip
      python3 -m venv --without-pip .venv
      python3 -m pip --python "$PY" install -q --no-index --find-links deploy/wheels -r requirements.txt
    else
      python3 -m venv .venv
      "$PY" -m pip install -q -r requirements.txt
    fi
    "$PY" -c "import flask, numpy, matplotlib; print('venv ready:', flask.__version__, numpy.__version__, matplotlib.__version__)"
    ;;
  start)
    if running; then echo "already running (pid $(cat "$PIDFILE")) on port $PORT"; exit 0; fi
    PORT="$PORT" HOST="$HOST" nohup "$PY" app/server.py >>"$LOG" 2>&1 &
    echo $! >"$PIDFILE"
    sleep 2
    if running; then echo "started (pid $(cat "$PIDFILE")) on http://$HOST:$PORT, log: $LOG"
    else echo "failed to start, see $LOG"; tail -20 "$LOG"; exit 1; fi
    ;;
  stop)
    if running; then kill "$(cat "$PIDFILE")"; rm -f "$PIDFILE"; echo "stopped"
    else rm -f "$PIDFILE"; echo "not running"; fi
    ;;
  restart)
    "$0" stop; "$0" start
    ;;
  status)
    if running; then echo "running (pid $(cat "$PIDFILE")) on port $PORT"
    else echo "not running"; fi
    ;;
  *) echo "usage: $0 {setup|start|stop|restart|status}"; exit 2 ;;
esac
