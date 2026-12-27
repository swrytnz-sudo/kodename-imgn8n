# IMGN8 operational system

```
laptop: python -m imgn8.client  --USB, adb forward-->  phone (Termux): python -m imgn8.daemon
```

Commands and results are one JSON object per line. Files move in checksummed
chunks into `~/.imgn8/shared` on the phone and are renamed into place only after
verification. The daemon listens on loopback only.

## Setup

Phone (Termux):

1. `pkg install python tmux` (battery readings and wake locks also need
   `pkg install termux-api` and the Termux:API app).
2. Enable Developer options and USB debugging.
3. Copy this folder into Termux. One way: on the laptop run
   `adb push REALimgn8n /sdcard/Download/`, then in Termux run
   `termux-setup-storage` and `cp -r ~/storage/downloads/REALimgn8n ~/`.
4. `cd ~/REALimgn8n && sh scripts/phone.sh start`

Laptop (Python 3.8+), from this folder:

1. `adb devices` (accept the prompt on the phone)
2. `adb forward tcp:8765 tcp:8765`
3. On the phone, `cat ~/.imgn8/tokens.json`. Save the `admin` value (only the
   value) to `~/.imgn8-token` on the laptop. On Mac/Linux run
   `chmod 600 ~/.imgn8-token`.
4. `python -m imgn8.client call ping` should print `"pong"`.

## Moto only (no second device)

Run both halves in the Moto's Termux. No adb or pairing needed.

```
sh scripts/phone.sh start
python -c "import json,os;print(json.load(open(os.path.expanduser('~/.imgn8/tokens.json')))['admin'])" > ~/.imgn8-token
chmod 600 ~/.imgn8-token
python -m imgn8.client call ping
python -m imgn8.client dashboard
```

## Start after reboot

Install the Termux:Boot app, open it once, then copy `scripts/boot.sh` to
`~/.termux/boot/` (see the comments in that file).

## Use

```
python -m imgn8.client dashboard
python -m imgn8.client put notes.txt notes.txt
python -m imgn8.client get notes.txt copy.txt
python -m imgn8.client call run '{"command":"uptime"}'
python -m imgn8.client call proc.start '{"name":"heartbeat"}'
python -m imgn8.client call win.open '{"name":"work"}'
python -m imgn8.client call win.split '{"name":"work","direction":"side"}'
python -m imgn8.client call wake.acquire '{"seconds":600}'
```

The quoting above is for Mac/Linux shells. View tmux windows on the phone with
`tmux attach -t imgn8`. Only commands and processes listed in
`config/config.json` can run. Treat that file as trusted code. The `read` token
can view status, logs and shared files but cannot change anything.

## Shutdown and recovery

- `start` runs the daemon under `scripts/supervisor.sh`, which restarts it after
  a crash (1, 2, 4... up to 30s apart) and gives up after more than 5 crashes in
  60s (`MAX_CRASHES`, `CRASH_WINDOW`). To run it in the foreground:
  `chmod +x scripts/*.sh && ./scripts/supervisor.sh`. It does not start at boot.

- Stop: `sh scripts/phone.sh stop` (stops children, releases the wake lock).
- After a daemon crash the supervisor restarts it and removes leftover child
  processes and partial uploads. Managed processes stay stopped until you start
  them again. If the supervisor gave up, check `~/.imgn8/logs/daemon.log`, then
  run `start`.
- Force-killed daemon holding a wake lock: run `termux-wake-unlock`.
- After a phone reboot or cable reconnect: start the daemon and rerun
  `adb forward`.
- Lost or leaked token: stop, delete `~/.imgn8/tokens.json`, start, copy the new one.
- Android may kill Termux in the background. Exempt it from battery optimization
  if this happens.

## Still to verify on your devices

- ADB to Termux connection over your cable
- Wake lock behavior, battery drain and temperature
- Recovery after Android kills Termux, and after a reboot

Not included: integration with the existing Android launcher and sketchpad
(their code was not provided). The window manager controls tmux windows, not
Android app windows.
