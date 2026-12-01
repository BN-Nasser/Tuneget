#!/bin/bash
# Real window checks for a packaged Tuneget+. Usage: ci-window.sh <launch command...>
# Run under xvfb-run. Every check must pass or the script exits 1.
LAUNCH=("$@")
fail() { echo "FAIL: $*"; exit 1; }

wait_window() {   # $1 = seconds
  for i in $(seq 1 "$1"); do xdotool search --name "Tuneget" >/dev/null 2>&1 && return 0; sleep 1; done
  return 1
}

check_log() {     # $1 = log file
  grep -q "no native window" "$1" && { cat "$1"; fail "Qt WebEngine could not load"; }
  grep -q "could not open its window" "$1" && { cat "$1"; fail "launcher gave up"; }
  grep -q "Creating shared memory .* failed" "$1" && { cat "$1"; fail "Chromium cannot use shared memory"; }
  return 0
}

stop_app() {      # $1 = pid
  kill -TERM "$1" 2>/dev/null
  for i in $(seq 1 20); do kill -0 "$1" 2>/dev/null || return 0; sleep 1; done
  kill -KILL "$1" 2>/dev/null
  fail "app still running 20s after TERM"
}

scenario() {      # $1 = name, $2 = port, rest = env assignments
  local name=$1 port=$2; shift 2
  echo "=== scenario: $name"
  env "$@" QTWEBENGINE_REMOTE_DEBUGGING=9333 PYTHONUNBUFFERED=1 "${LAUNCH[@]}" --port "$port" > "/tmp/win-$name.log" 2>&1 &
  local pid=$!
  wait_window 40 || { cat "/tmp/win-$name.log"; fail "$name: no window opened"; }
  sleep 8
  check_log "/tmp/win-$name.log"
  if [ "$name" = plain ]; then
    curl -fsS --max-time 5 http://127.0.0.1:9333/json/list > /tmp/pages.json || fail "$name: no web view answering"
    grep -q "127.0.0.1:$port" /tmp/pages.json || { cat /tmp/pages.json; fail "$name: web view did not load the app page"; }
    import -window root /tmp/window.png || true
  fi
  stop_app "$pid"
  sleep 2
  curl -fsS --max-time 2 "http://127.0.0.1:$port/" >/dev/null 2>&1 && fail "$name: server still up after the window closed"
  echo "ok: $name"
}

scenario plain 8765 TG_DUMMY=1
scenario broken-wayland 8767 WAYLAND_DISPLAY=wayland-does-not-exist XDG_SESSION_TYPE=wayland

echo "=== scenario: stale instance is replaced"
"${LAUNCH[@]}" --no-open --port 8768 > /tmp/win-stale.log 2>&1 &
STALE=$!
sleep 8
curl -fsS --max-time 3 http://127.0.0.1:8768/ >/dev/null || fail "stale: first instance not serving"
PYTHONUNBUFFERED=1 "${LAUNCH[@]}" --port 8768 > /tmp/win-fresh.log 2>&1 &
FRESH=$!
wait_window 45 || { cat /tmp/win-fresh.log; fail "stale: no window after replacing"; }
sleep 3
grep -q "replacing it" /tmp/win-fresh.log || { cat /tmp/win-fresh.log; fail "stale: launcher did not replace the old instance"; }
kill -0 "$STALE" 2>/dev/null && fail "stale: old instance still running"
stop_app "$FRESH"
echo "ok: stale instance replaced"
sleep 2
LEFT=$(ps -eo stat,args | grep -E "tuneget|QtWebEngineProcess" | grep -v -E "grep|^Z|ci-window" || true)
[ -z "$LEFT" ] || { echo "$LEFT"; fail "leftover processes after all scenarios"; }
echo "ALL WINDOW CHECKS PASSED"
