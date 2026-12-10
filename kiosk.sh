#!/usr/bin/env bash
# ADM kiosk display: full-screen browser showing the public display page.
# Started by install_kiosk.sh's set-up: inside cage on Raspberry Pi OS Lite,
# or from the desktop's autostart on the desktop version.
URL="${ADM_KIOSK_URL:-http://localhost:5000/public-display}"
HEALTH="${URL%/public-display}/api/health"
BROWSER="$(command -v chromium || command -v chromium-browser)"

# Wait for the ADM service, so the browser never shows a "can't connect" page.
until curl -fsS --max-time 2 "$HEALTH" >/dev/null 2>&1; do sleep 1; done

# Under a Wayland compositor (cage on Lite, labwc on desktop) use Wayland
# directly: cage may not provide the X11 fallback.
EXTRA=()
[ -n "${WAYLAND_DISPLAY:-}" ] && EXTRA+=(--ozone-platform=wayland)

# Restart the browser if it ever exits or crashes (FR12).
while true; do
  "$BROWSER" "${EXTRA[@]}" --kiosk --noerrdialogs --disable-infobars --no-first-run \
    --disable-session-crashed-bubble --disable-features=Translate \
    --autoplay-policy=no-user-gesture-required --overscroll-history-navigation=0 \
    --disable-pinch --check-for-update-interval=31536000 --password-store=basic \
    --incognito "$URL"
  sleep 2
done
