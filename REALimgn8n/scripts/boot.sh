#!/data/data/com.termux/files/usr/bin/sh
# Start the daemon after a phone reboot. Needs the Termux:Boot app (open it once).
# Install: mkdir -p ~/.termux/boot && cp scripts/boot.sh ~/.termux/boot/imgn8
termux-wake-lock  # held until reboot or termux-wake-unlock; costs battery
cd "$HOME/REALimgn8n" && sh scripts/phone.sh start
