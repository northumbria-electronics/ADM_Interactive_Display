#!/usr/bin/env bash
# Install ADM as a systemd service that starts on boot.
# Run as the normal user (not with sudo); it asks for sudo itself.
set -euo pipefail
PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SERVICE_USER="${SUDO_USER:-$USER}"
SERVICE_UID="$(id -u "$SERVICE_USER")"
SERVICE_FILE="/etc/systemd/system/adm-display.service"

if [[ ! -x "$PROJECT_DIR/.venv/bin/python" ]]; then
  echo "Missing $PROJECT_DIR/.venv/bin/python. Create the project venv and install requirements first."
  exit 1
fi

# With a desktop, HDMI video must be shown inside the logged-in desktop
# session (Wayland). Without these variables a boot-time service cannot reach
# the screen and every HDMI video fails.
SESSION_ENV=""
WANTED_BY="multi-user.target"
AFTER="network-online.target"
if [[ "$(systemctl get-default)" == "graphical.target" ]]; then
  WANTED_BY="graphical.target"
  AFTER="network-online.target graphical.target"
  WL_SOCKET="$(find "/run/user/$SERVICE_UID" -maxdepth 1 -name 'wayland-*' ! -name '*.lock' -printf '%f\n' 2>/dev/null | sort | head -n1 || true)"
  if [[ -z "$WL_SOCKET" ]]; then
    WL_SOCKET="wayland-0"
    echo "WARNING: no running desktop session found for $SERVICE_USER; assuming $WL_SOCKET."
    echo "         Enable desktop auto-login, reboot, then run this script again."
  fi
  SESSION_ENV="Environment=XDG_RUNTIME_DIR=/run/user/$SERVICE_UID
Environment=WAYLAND_DISPLAY=$WL_SOCKET"
  echo "Desktop detected: video will use the $WL_SOCKET session of $SERVICE_USER."
fi

sudo tee "$SERVICE_FILE" >/dev/null <<EOF
[Unit]
Description=ADM Interactive Display Dashboard
After=$AFTER
Wants=network-online.target

[Service]
Type=simple
User=$SERVICE_USER
WorkingDirectory=$PROJECT_DIR
Environment=PYTHONUNBUFFERED=1
$SESSION_ENV
ExecStart=$PROJECT_DIR/.venv/bin/python -m uvicorn dashboard.app:app --host 0.0.0.0 --port 5000
Restart=on-failure
RestartSec=5

[Install]
WantedBy=$WANTED_BY
EOF

sudo systemctl daemon-reload
sudo systemctl enable --now adm-display.service
echo "Installed and started adm-display.service"
echo "Check status with: sudo systemctl status adm-display.service"
echo "Follow the log with: journalctl -u adm-display -f"
