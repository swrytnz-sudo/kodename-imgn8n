#!/bin/sh
# Run in Termux: sh scripts/phone.sh start|stop|status
cd "$(dirname "$0")/.." || exit 1
home="$HOME/.imgn8"
mkdir -p "$home/logs" && chmod 700 "$home"

running() {
    pid=$(cat "$home/daemon.lock" 2>/dev/null) && [ -n "$pid" ] &&
        tr '\0' ' ' 2>/dev/null < "/proc/$pid/cmdline" | grep -q 'imgn8.daemon'
}

supervised() {
    sup=$(cat "$home/supervisor.pid" 2>/dev/null) && [ -n "$sup" ] &&
        tr '\0' ' ' 2>/dev/null < "/proc/$sup/cmdline" | grep -q 'supervisor\.sh'
}

case "$1" in
start)
    { supervised || running; } && { echo "already running"; exit 0; }
    nohup sh scripts/supervisor.sh \
        >> "$home/logs/daemon.log" 2>&1 &
    sleep 1
    running && echo started || { tail -n 5 "$home/logs/daemon.log"; exit 1; }
    ;;
stop)
    if supervised; then kill "$sup" && echo stopping
    elif running; then kill "$pid" && echo stopping
    else echo "not running"
    fi
    ;;
status)
    running && echo "running (pid $pid)" || echo "not running"
    ;;
*)
    echo "usage: $0 start|stop|status"; exit 2
    ;;
esac
