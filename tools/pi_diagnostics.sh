#!/usr/bin/env bash
# ADM Raspberry Pi diagnostics
#
#   sudo bash pi_diagnostics.sh journal   # turn on the persistent journal (run once)
#   sudo bash pi_diagnostics.sh collect   # save one evidence file (e.g. after an unexpected restart)
#        bash pi_diagnostics.sh log       # log power and temperature every 10 s (Ctrl+C stops)
#
# Files are written to the home folder of the user who ran the script.

set -u
MODE="${1:-collect}"
USER_NAME="${SUDO_USER:-${USER:-$(id -un)}}"
OUTDIR="$(getent passwd "$USER_NAME" | cut -d: -f6)"
[ -n "$OUTDIR" ] || OUTDIR="$HOME"

have() { command -v "$1" >/dev/null 2>&1; }

# Explain vcgencmd get_throttled (e.g. "throttled=0x50005") in words.
decode_throttled() {
  local raw value now="" past=""
  raw="$(vcgencmd get_throttled 2>/dev/null | cut -d= -f2)"
  [[ "$raw" =~ ^0x[0-9a-fA-F]+$ ]] || { echo "throttled: n/a (${raw:-no value})"; return; }
  value=$((raw))
  (( value & 0x1 ))     && now+=" UNDER-VOLTAGE"
  (( value & 0x2 ))     && now+=" frequency-capped"
  (( value & 0x4 ))     && now+=" THROTTLED"
  (( value & 0x8 ))     && now+=" temperature-limit"
  (( value & 0x10000 )) && past+=" under-voltage"
  (( value & 0x20000 )) && past+=" frequency-capped"
  (( value & 0x40000 )) && past+=" throttled"
  (( value & 0x80000 )) && past+=" temperature-limit"
  echo "throttled=$raw (now:${now:- ok}; since boot:${past:- none})"
}

# One line: time | temperature | throttled flags | 5 V rail | free memory
power_line() {
  local t="temp n/a" th="throttled n/a" v="5V n/a" mem
  if have vcgencmd; then
    t="$(vcgencmd measure_temp 2>&1)"
    th="$(decode_throttled)"
    v="$(vcgencmd pmic_read_adc 2>/dev/null | grep -i 'EXT5V_V' | tr -s ' ' | head -1)"
    [ -n "$v" ] || v="5V n/a"
  fi
  mem="$(awk '/MemAvailable/ {printf "%d MB free", $2/1024}' /proc/meminfo 2>/dev/null)"
  echo "$(date '+%F %T') | $t | $th | $v | $mem"
}

section() { echo; echo "######## $*"; }
try() { echo "\$ $*"; "$@" 2>&1 || echo "(failed or not available)"; }

# ADM's own log folder (from the service's working directory, else the usual place).
adm_log_dir() {
  local dir
  dir="$(systemctl show adm-display -p WorkingDirectory --value 2>/dev/null)"
  [ -n "$dir" ] && [ -d "$dir/logs" ] && { echo "$dir/logs"; return; }
  [ -d "$OUTDIR/ADM_Interactive_Display/logs" ] && echo "$OUTDIR/ADM_Interactive_Display/logs"
}

# Kernel lines that point at a cause: power, heat, storage, USB, memory.
CAUSES='under-?volt|brown|thermal|throttl|mmc|i/o error|ext4|usb .*(reset|disconnect)|out of memory|oom|killed process|watchdog'

case "$MODE" in
  journal)
    # Raspberry Pi OS keeps the journal in memory only (a config setting, to
    # spare the SD card), so creating /var/log/journal is not enough: a
    # drop-in must override it. Capped at 100 MB.
    if mkdir -p /var/log/journal /etc/systemd/journald.conf.d \
      && printf '[Journal]\nStorage=persistent\nSystemMaxUse=100M\n' \
           > /etc/systemd/journald.conf.d/90-adm-persistent.conf \
      && systemctl restart systemd-journald \
      && journalctl --flush >/dev/null 2>&1 \
      && [ -n "$(ls -A /var/log/journal 2>/dev/null)" ]; then
      echo "Persistent journal is on (kept across restarts, max 100 MB)."
      echo "After an unexpected restart, read it with: sudo journalctl -b -1 -e"
    else
      echo "Could not enable the persistent journal. Run this with sudo."
    fi
    ;;

  log)
    OUT="$OUTDIR/power_log.txt"
    echo "Logging to $OUT every 10 seconds. Press Ctrl+C to stop."
    while true; do
      power_line >> "$OUT"
      sync
      sleep 10
    done
    ;;

  collect)
    OUT="$OUTDIR/pi_evidence_$(date +%Y%m%d_%H%M%S).txt"
    {
      section "Time, model, uptime"
      try date
      echo "\$ cat /proc/device-tree/model"
      tr -d '\0' < /proc/device-tree/model 2>/dev/null; echo
      try uname -a
      try uptime

      section "Power, temperature, memory, disk right now"
      power_line
      have vcgencmd && try vcgencmd pmic_read_adc
      MC=/proc/device-tree/chosen/power/max_current
      if [ -r "$MC" ]; then
        MA=$(printf '%d' "0x$(od -An -tx1 "$MC" | tr -d ' \n')")
        if [ "$MA" -ge 5000 ]; then
          echo "Power supply: $MA mA negotiated - a proper 5 V / 5 A supply."
        else
          echo "Power supply: only $MA mA negotiated - NOT a 5 A supply. USB ports (including"
          echo "the LiDAR) are limited to 600 mA in total; the power problem can come back under load."
        fi
      else
        echo "Power supply: negotiated current not available on this system."
      fi
      try df -h /
      try free -m

      section "Earlier boots and shutdowns (look for unexpected restarts)"
      have last && try last -x -n 25
      try journalctl --list-boots --no-pager

      section "ADM service: does it start by itself at boot?"
      try systemctl is-enabled adm-display
      try systemctl status adm-display --no-pager
      try ss -ltnp
      echo; echo "\$ ADM processes (dashboard, LiDAR bridge, kiosk, browser, GStreamer)"
      pgrep -af 'uvicorn|adm_lidar_bridge|kiosk\.sh|chromium|gst-launch' || echo "(none found)"

      section "Services running"
      try systemctl list-units --type=service --state=running --no-pager

      section "PREVIOUS boot: kernel messages pointing at a cause"
      if journalctl -k -b -1 --no-pager >/dev/null 2>&1; then
        FOUND="$(journalctl -k -b -1 --no-pager 2>&1 | grep -Ei "$CAUSES" | tail -80)"
        echo "${FOUND:-(nothing about power, heat, storage, USB or memory)}"
      else
        echo "(no previous boot in the journal: run 'sudo bash $0 journal' once, before the next restart)"
      fi

      section "PREVIOUS boot: warnings and the last 80 lines (the moments before it stopped)"
      journalctl -b -1 -p warning --no-pager 2>&1 | tail -150
      echo "----- last 80 lines of previous boot -----"
      journalctl -b -1 --no-pager 2>&1 | tail -80

      section "ADM service log, previous boot (includes the 'Status:' lines)"
      journalctl -u adm-display -b -1 --no-pager 2>&1 | tail -100

      section "ADM's own log file (kept across restarts even without the journal)"
      LOGDIR="$(adm_log_dir)"
      if [ -n "$LOGDIR" ]; then
        echo "\$ last 20 status lines"
        cat "$LOGDIR"/adm_display.log.1 "$LOGDIR"/adm_display.log 2>/dev/null | grep 'Status:' | tail -20
        echo "\$ last 120 lines"
        tail -120 "$LOGDIR/adm_display.log" 2>&1
      else
        echo "(ADM log folder not found)"
      fi

      section "THIS boot: kernel messages pointing at a cause"
      FOUND="$(dmesg -T 2>&1 | grep -Ei "$CAUSES" | tail -80)"
      echo "${FOUND:-(nothing about power, heat, storage, USB or memory)}"
    } 2>&1 | tr -d '\0' > "$OUT"
    sync
    echo "Saved: $OUT"
    echo "Send this file to your supervisor."
    ;;

  *)
    echo "Usage: sudo bash $0 journal | sudo bash $0 collect | bash $0 log"
    exit 2
    ;;
esac
