#!/usr/bin/env bash
# Starts the three services on macOS (or Linux), no Docker needed. Same job as start-all.ps1 on Windows.
#   ./start-all.sh --install     once: creates agents/.venv and backend/.venv, pip install, npm install
#   ./start-all.sh               starts agents (8002), backend (8001) and front end (5173), opens the browser;
#                                press Ctrl+C (or close the window) to stop all three
#   ./start-all.sh --no-browser  same, without opening the browser
# Needs Python 3.12+ and Node 20+ (on a Mac: brew install python@3.12 node).
set -u
root="$(cd "$(dirname "$0")" && pwd)"
logs="$root/.logs"

find_python() {
  for p in ${PYTHON:-} python3.13 python3.12 python3 python; do
    command -v "$p" >/dev/null 2>&1 || continue
    "$p" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 12) else 1)' 2>/dev/null && { echo "$p"; return 0; }
  done
  return 1
}

free_ports() {   # stops whatever listens on our ports (an earlier start), safe when nothing does
  for port in 5173 8001 8002; do
    pids=$(lsof -ti "tcp:$port" -sTCP:LISTEN 2>/dev/null || true)
    [ -n "$pids" ] && kill $pids 2>/dev/null || true
  done
}

if [ "${1:-}" = "--install" ]; then
  py=$(find_python) || { echo "Python 3.12 or newer was not found. Install it (brew install python@3.12) and try again."; exit 1; }
  command -v npm >/dev/null 2>&1 || { echo "Node.js/npm was not found. Install Node 20+ (brew install node) and try again."; exit 1; }
  for name in agents backend; do
    dir="$root/$name"
    [ -d "$dir/.venv" ] || "$py" -m venv "$dir/.venv" || exit 1
    "$dir/.venv/bin/python" -m pip install -q -r "$dir/requirements.txt" || exit 1
  done
  (cd "$root/committee-report-assistant" && npm install) || exit 1
  echo "Install done. Run ./start-all.sh to start."
  exit 0
fi

for name in agents backend; do
  [ -x "$root/$name/.venv/bin/python" ] || { echo "Not installed yet. Run ./start-all.sh --install first."; exit 1; }
done
[ -d "$root/committee-report-assistant/node_modules" ] || { echo "Not installed yet. Run ./start-all.sh --install first."; exit 1; }

free_ports
mkdir -p "$logs"
trap 'echo; echo "Stopping..."; kill $(jobs -p) 2>/dev/null; sleep 1; free_ports; exit 0' INT TERM HUP

(cd "$root/agents" && exec .venv/bin/python -m uvicorn app.main:app --port 8002 --reload) >"$logs/agents.log" 2>&1 &
(cd "$root/backend" && AGENTS_URL=http://localhost:8002 exec .venv/bin/python -m uvicorn app.main:app --port 8001 --reload) >"$logs/backend.log" 2>&1 &
(cd "$root/committee-report-assistant" && exec npm run dev) >"$logs/frontend.log" 2>&1 &

echo "agents http://localhost:8002/docs | backend http://localhost:8001/docs | front end http://localhost:5173"
echo "Logs: $logs/ (agents.log, backend.log, frontend.log)"
printf "Waiting for the services"
for _ in $(seq 1 60); do
  if curl -fs http://localhost:8002/health >/dev/null 2>&1 && curl -fs http://localhost:8001/health >/dev/null 2>&1 && curl -fs http://localhost:5173 >/dev/null 2>&1; then ready=1; break; fi
  printf "."; sleep 1
done
echo
if [ "${ready:-0}" = 1 ]; then
  echo "All three services are running. Press Ctrl+C to stop them."
  if [ "${1:-}" != "--no-browser" ]; then
    if command -v open >/dev/null 2>&1; then open http://localhost:5173
    elif command -v xdg-open >/dev/null 2>&1; then xdg-open http://localhost:5173 >/dev/null 2>&1; fi
  fi
else
  echo "A service did not answer within a minute. Look at the logs in $logs/."
fi
wait
