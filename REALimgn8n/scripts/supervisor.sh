#!/usr/bin/env sh
# Keeps imgn8.daemon running. Runs in the foreground; scripts/phone.sh backgrounds it.
# Tunables (environment): MAX_CRASHES, CRASH_WINDOW (seconds), STOP_TIMEOUT, PORT, PYTHON
cd "$(dirname "$0")/.." || exit 1
MAX_CRASHES=${MAX_CRASHES:-5}
CRASH_WINDOW=${CRASH_WINDOW:-60}
STOP_TIMEOUT=${STOP_TIMEOUT:-20}
PORT=${PORT:-8765}
PYTHON=${PYTHON:-$(command -v python || command -v python3)}
home="$HOME/.imgn8"
pidfile="$home/supervisor.pid"
umask 077
mkdir -p "$home" && chmod 700 "$home" || exit 1

say() { echo "$(date '+%Y-%m-%d %H:%M:%S') supervisor: $*"; }
[ -n "$PYTHON" ] || { say "python not found; run: pkg install python"; exit 1; }

# One supervisor at a time. A stale pid file (dead or reused PID) is replaced.
old=$(cat "$pidfile" 2>/dev/null)
if [ -n "$old" ] && tr '\0' ' ' 2>/dev/null < "/proc/$old/cmdline" | grep -q 'supervisor\.sh'; then
    say "already running (pid $old)"; exit 1
fi
rm -f "$pidfile"
(set -C; echo $$ > "$pidfile") 2>/dev/null || { say "another supervisor is starting"; exit 1; }

child='' napper='' killer='' stopping=0

signal_child() {  # signal the daemon's whole process group
    [ -n "$child" ] || return 0
    kill -s "$1" -- "-$child" 2>/dev/null || kill -s "$1" "$child" 2>/dev/null
}

forward() {
    stopping=1
    say "got SIG$1, stopping"
    [ -n "$napper" ] && kill "$napper" 2>/dev/null
    [ -n "$child" ] || return 0
    signal_child "$1"
    if [ -z "$killer" ]; then
        ( sleep "$STOP_TIMEOUT"; kill -s KILL -- "-$child" ) >/dev/null 2>&1 &
        killer=$!
    fi
}
trap 'forward TERM' TERM
trap 'forward INT' INT
trap '' HUP
trap 'rm -f "$pidfile"' EXIT

crashes=''
while [ "$stopping" -eq 0 ]; do
    # setsid via Python, so no extra package is needed
    "$PYTHON" -c 'import os,sys; os.setsid(); os.execv(sys.executable,[sys.executable]+sys.argv[1:])' \
        -m imgn8.daemon --config config/config.json --port "$PORT" &
    child=$!
    say "daemon started (pid $child)"

    # A trapped signal interrupts wait, so wait again until the child is gone.
    while :; do
        wait "$child"; status=$?
        kill -0 "$child" 2>/dev/null || break
    done
    child=''
    [ -n "$killer" ] && kill "$killer" 2>/dev/null

    [ "$stopping" -eq 1 ] && break
    [ "$status" -eq 0 ] && { say "daemon exited cleanly"; break; }

    command -v termux-wake-unlock >/dev/null 2>&1 && termux-wake-unlock

    now=$(date +%s); recent=''; count=0
    for t in $crashes $now; do
        if [ $((now - t)) -lt "$CRASH_WINDOW" ]; then
            recent="$recent $t"; count=$((count + 1))
        fi
    done
    crashes=$recent
    if [ "$count" -gt "$MAX_CRASHES" ]; then
        say "$count crashes within ${CRASH_WINDOW}s, giving up"
        exit 1
    fi
    delay=1; i=1
    while [ "$i" -lt "$count" ] && [ "$delay" -lt 30 ]; do
        delay=$((delay * 2)); i=$((i + 1))
    done
    [ "$delay" -gt 30 ] && delay=30
    say "daemon exited with status $status, restart in ${delay}s"
    sleep "$delay" &
    napper=$!
    wait "$napper"
    napper=''
done
say "stopped"
