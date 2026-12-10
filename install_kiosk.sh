#!/usr/bin/env bash
# Make the Pi's screen show only the ADM display, full screen (FR11).
#
#   ./install_kiosk.sh            detect the OS automatically
#   ./install_kiosk.sh --lite     Raspberry Pi OS Lite: cage + Chromium on screen 1
#   ./install_kiosk.sh --desktop  Raspberry Pi OS with desktop: labwc autostart
#
# Run as the normal user (not with sudo); it asks for sudo itself.
set -euo pipefail
PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
KIOSK="$PROJECT_DIR/kiosk.sh"
ME="$(id -un)"
# For testing only: prefix for system files (/etc, /boot).
ROOT="${ADM_KIOSK_TEST_ROOT:-}"

MODE="${1:-auto}"
if [[ "$MODE" == "auto" ]]; then
  if command -v labwc >/dev/null 2>&1 && [[ "$(systemctl get-default 2>/dev/null)" == "graphical.target" ]]; then
    MODE="--desktop"
  else
    MODE="--lite"
  fi
fi

need_packages() {
  local missing=()
  for pkg in "$@"; do
    dpkg -s "$pkg" >/dev/null 2>&1 || missing+=("$pkg")
  done
  if ((${#missing[@]})); then
    echo "Installing: ${missing[*]}"
    sudo apt install -y "${missing[@]}"
  fi
}

chmod 755 "$KIOSK"

case "$MODE" in
  --desktop)
    command -v chromium >/dev/null || command -v chromium-browser >/dev/null || need_packages chromium
    need_packages curl
    AUTOSTART="$HOME/.config/labwc/autostart"
    mkdir -p "$(dirname "$AUTOSTART")"
    if [[ -f "$AUTOSTART" && ! -f "$AUTOSTART.before-adm" ]]; then
      cp "$AUTOSTART" "$AUTOSTART.before-adm"
      echo "Saved your previous autostart as $AUTOSTART.before-adm"
    fi
    # A user autostart file replaces the system one, so the desktop panel and
    # icons are not started: only the ADM display appears on the screen.
    printf '# ADM Interactive Display kiosk (installed by install_kiosk.sh)\n"%s" &\n' "$KIOSK" > "$AUTOSTART"
    echo "Desktop kiosk installed. Reboot to start it: sudo reboot"
    echo "To undo: rm $AUTOSTART (or restore $AUTOSTART.before-adm) and reboot."
    ;;

  --lite)
    need_packages cage chromium curl

    # 1. Log in automatically on screen 1 (tty1) only. SSH is unaffected.
    if command -v raspi-config >/dev/null 2>&1 && [[ -z "$ROOT" ]]; then
      sudo raspi-config nonint do_boot_behaviour B2
    else
      OVERRIDE="$ROOT/etc/systemd/system/getty@tty1.service.d/autologin.conf"
      sudo mkdir -p "$(dirname "$OVERRIDE")"
      printf '[Service]\nExecStart=\nExecStart=-/sbin/agetty --autologin %s --noclear %%I $TERM\n' "$ME" \
        | sudo tee "$OVERRIDE" >/dev/null
    fi

    # 2. That login starts cage with the display page. If cage ever exits,
    #    the automatic login runs it again.
    PROFILE="$HOME/.profile"
    [[ -f "$HOME/.bash_profile" ]] && PROFILE="$HOME/.bash_profile"
    touch "$PROFILE"
    sed -i '/# >>> ADM kiosk >>>/,/# <<< ADM kiosk <<</d' "$PROFILE"
    cat >> "$PROFILE" <<EOF
# >>> ADM kiosk >>>  (installed by install_kiosk.sh; remove this block to undo)
if [ -z "\${WAYLAND_DISPLAY:-}" ] && [ "\$(tty)" = "/dev/tty1" ]; then
  exec cage -s -- "$KIOSK"
fi
# <<< ADM kiosk <<<
EOF
    touch "$HOME/.hushlogin"   # no login messages on screen

    # 3. Keep boot messages, the cursor and the rainbow splash off the screen.
    CMDLINE="$ROOT/boot/firmware/cmdline.txt"
    CONFIG="$ROOT/boot/firmware/config.txt"
    if [[ -f "$CMDLINE" ]]; then
      for param in quiet loglevel=1 logo.nologo vt.global_cursor_default=0 consoleblank=0; do
        grep -qw -- "$param" "$CMDLINE" || sudo sed -i "1 s/\$/ $param/" "$CMDLINE"
      done
    else
      echo "Note: $CMDLINE not found; boot messages may show briefly."
    fi
    if [[ -f "$CONFIG" ]] && ! grep -q '^disable_splash=1' "$CONFIG"; then
      # Under [all], so it applies even if the file ends in a model-specific section.
      printf '\n[all]\ndisable_splash=1\n' | sudo tee -a "$CONFIG" >/dev/null
    fi

    # The boot partition is FAT: a power cut before cached changes reach the
    # drive can leave cmdline.txt empty, and the Pi then cannot boot. Write
    # the changes to the drive now.
    sync
    echo "Lite kiosk installed. Reboot to start it: sudo reboot"
    echo "To undo: remove the 'ADM kiosk' block from $PROFILE, then"
    echo "  sudo raspi-config nonint do_boot_behaviour B1   and reboot."
    ;;

  *)
    echo "Usage: $0 [--lite | --desktop]"
    exit 2
    ;;
esac
