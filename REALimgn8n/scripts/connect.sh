#!/usr/bin/env sh
# Run on the controlling phone (REVVL) after "adb pair" has succeeded once.
# Usage: sh scripts/connect.sh MOTO_IP:CONNECT_PORT
[ -n "$1" ] || { echo "usage: $0 MOTO_IP:PORT"; adb mdns services; exit 2; }
adb connect "$1"
adb -s "$1" get-state >/dev/null 2>&1 || { echo "not connected; pair or allow on the Moto"; exit 1; }
adb -s "$1" forward tcp:8765 tcp:8765 && echo "forwarded port 8765"
