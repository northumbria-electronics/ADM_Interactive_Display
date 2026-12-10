#!/usr/bin/env bash
set -euo pipefail
PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$PROJECT_DIR"

if [[ ! -d "$PROJECT_DIR/.venv" ]]; then
  echo "ADM virtual environment not found."
  echo "Create it with: python3 -m venv --system-site-packages .venv"
  echo "Then install dependencies with: .venv/bin/pip install -r requirements.txt pytest"
  exit 1
fi

if [[ -f "$PROJECT_DIR/.venv/bin/activate" ]]; then
  # shellcheck disable=SC1091
  source "$PROJECT_DIR/.venv/bin/activate"
fi

# GStreamer is only needed when the GStreamer output is selected; the default
# kiosk (browser) display does not use it.
OUTPUT_MODE="$(cd "$PROJECT_DIR" && python -c 'from config import settings; print(getattr(settings, "VIDEO_OUTPUT_MODE", "browser"))' 2>/dev/null || echo browser)"
if [[ "$OUTPUT_MODE" != "browser" ]] && ! python -c "import gi; gi.require_version('Gst', '1.0')" >/dev/null 2>&1; then
  echo "WARNING: VIDEO_OUTPUT_MODE is '$OUTPUT_MODE' but GStreamer (gi) is not importable from .venv."
  echo "         Video through GStreamer will fail. See SETUP.md, section 3 (optional GStreamer)."
fi

if command -v ss >/dev/null 2>&1 && ss -ltn | grep -qE '[:.]5000[[:space:]]'; then
  echo "Port 5000 is already in use. Check the existing ADM dashboard before starting another instance."
  exit 2
fi

exec python -m uvicorn dashboard.app:app --host 0.0.0.0 --port 5000
