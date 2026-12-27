# IMGN8N status and to-do list (2026-12-27)

## Done
8 tests passed 20 runs in a row in a cloud Linux workspace. On 2026-12-27 the service started on the Moto and answered a ping.
Nothing has run on the REVVL.

- [x] Phone service, command client, text dashboard
- [x] Checksummed file transfer, access tokens, audit log
- [x] Supervisor, start/stop scripts, wake lock control
- [x] Crash count resets after 60s of stable running; leftover children are cleaned up
- [x] Error codes, oversized-request reply, 16-connection limit
- [x] Restart detection; retried commands do not run twice
- [x] Window split and structured window list
- [x] Start-after-reboot and Wi-Fi connect scripts (not tested on a phone)

## To do
- [x] Set up the Moto by itself (see README, "Moto only")
- [x] Old crashes (Dec 24): no Python found; the supervisor now says so
- [x] Fixed: status screen failed on the Moto (no os.getloadavg)
- [x] scripts/check.sh prints an integrity report for pasting
- [ ] Retry pairing from the REVVL, then `sh scripts/connect.sh MOTO_IP:PORT`
- [ ] Set up start-after-reboot with Termux:Boot
- [ ] Check battery, heat and recovery after Android closes Termux

## Open problems
- `adb pair` from the REVVL fails with "protocol fault (couldn't read status message)"; cause unknown
- Not connected to the launcher or sketchpad
- The window manager controls tmux windows, not Android apps
- Duplicate-command protection is forgotten on restart

## Missing
- [ ] One-command setup script for a new phone
- [ ] Token replacement without deleting the file by hand
- [ ] Backup of config and shared files
- [ ] Alerts for a failed process, low battery or heat
- [ ] Version number, update and rollback steps
- [ ] Automatic tests on GitHub

## Look into before adding more
- Pick the first two or three real jobs the Moto should do
- Android 12+ can kill background processes; check on the Moto
- Install Termux and its add-ons from the same source (such as F-Droid)
- Other apps on the Moto can reach the local port; tokens protect it, so never commit them
- This repo is public; decide whether it should be private

## Later: automatic connection away from the desk
- [ ] Make connecting the devices automatic when working away from the desk
- Options to check: start at boot (Termux:Boot), a private network such as Tailscale, a self-reconnecting script
