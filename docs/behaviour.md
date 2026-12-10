# System behaviour

How ADM behaves in the situations the project brief asks to be defined. Each
section names the requirement it addresses and the test that checks it.

## More than one person (FR9)

The policy is deterministic:

1. Each zone entry queues that zone's video for that visitor.
2. The queue plays **highest priority first** (a zone's priority is set in
   the Zone Editor; scheduled adverts default to 100, zones to 1–3).
   **Equal priorities play in the order the visitors entered.**
3. A video that is playing is never interrupted by another visitor's entry.
   It plays to the end, then the next queued item starts.
4. If a visitor leaves a zone before their video has started, their queued
   video is removed. If it has already started, it finishes.
5. One visitor entering two overlapping zones queues both, in the order above.
6. The idle content (below) has the lowest priority (0) and gives way
   immediately to anything else.

Tests: `tests/test_playback_queue.py` (ordering, cancellation, no
interruption).

## Idle content (FR10)

The video or image chosen on the dashboard's **Idle Screen** page plays
whenever nothing else needs the screen. A visitor's zone video or a scheduled
advert replaces it immediately; it returns when they finish. Idle videos loop
seamlessly; idle images stay until replaced. If no idle content is set, the
last picture shown stays on screen.

Tests: `tests/test_brief_features.py::TestIdleQueue`.

## Clean transitions (FR11)

The default output (`VIDEO_OUTPUT_MODE = "browser"`) is a full-screen kiosk
browser on the Pi's HDMI showing `/public-display`. It has two layers: the
next item loads hidden and is brought to the front only once it is playing,
and an ended video keeps its last frame until the next item takes over. On
Raspberry Pi OS Lite there is no desktop at all: `install_kiosk.sh` runs
Chromium inside cage (a minimal kiosk compositor) on the Pi's screen, with
boot messages and the cursor hidden. On the desktop version, the desktop's own
startup programs are replaced so it is never shown. Either way the browser is
not opened until ADM is running, so no error page is shown at power-on, and it
is restarted if it exits.

Evidence: a headless-Chromium run of idle → visitor → end → idle → image
advert → idle checked every rendered frame (0 of 675 without valid content)
and 358 screenshots (darkest after first content: 47/255; black is about 0).
This must be repeated on the real display as part of acceptance testing.

The alternative `VIDEO_OUTPUT_MODE = "gstreamer"` plays through GStreamer
directly. It shows a short gap between items and therefore does not meet
FR11; it is kept for diagnosis.

## Recoverable configuration (FR14)

Configuration is human-readable JSON in `config/sites/<site>/`. Every save is
written to a temporary file and then swapped in, so an interrupted save
leaves the previous file intact. In addition, after each successful load ADM
keeps `<file>.good`, a last-known-good copy. If a file is damaged at
startup, it is kept as `<file>.damaged-<time>`, the good copy is restored,
and the error is logged. With no good copy, ADM still starts (with no zones)
and logs a critical error. `selected_site.json` has the same protection. A
damaged calibration file makes ADM report "recalibration required" (FR8).

Tests: `tests/test_brief_features.py::TestRecoverableConfiguration`.

## Room map and sensor disturbance (FR7, FR8, FR12)

ADM keeps checking the live scan against the site's saved room map. While
the match fails, visitor triggers are paused (status "aligning"); idle
content keeps playing. A brief disturbance, such as the sensor being touched,
lifted or adjusted, clears by itself. Only if the match keeps failing for
15 s (`CALIBRATION_LOST_AFTER_S`) does ADM report "recalibration required"
(FR8). Even then it re-checks every 3 s (`CALIBRATION_RECOVERY_INTERVAL_S`)
and resumes by itself as soon as the room matches again. While failing,
alignment is retried at most twice a second to protect the Pi's processor.

If the sensor has been moved for good (new position, height or room):
Display Monitor, LiDAR Scan, **Replace Room Map**, then **Start Initial Room
Calibration** with the room empty. The old map is kept as
`calibration.json.replaced-<time>`; zones are not changed, so check them in
Zone View afterwards. **Realign** is for a sensor nudged within the same room.

The room map is built from 30 clear-room scans (`CALIBRATION_SCANS`), and a
spot becomes part of the map if it appears in at least 30% of them
(`CALIBRATION_MIN_PRESENCE`). Thin objects such as chair and desk legs are
hit on only some scans; a stricter rule left them out of the map, and they
then appeared as visitor tracks. When checking alignment, the current pose
is tried first (a small correction only), before a full search.

Tests: `tests/test_calibration_robustness.py`, `tests/test_classroom_scene.py`.

## Logging (FR13)

- Application log: console (`journalctl -u adm-display`) and
  `logs/adm_display.log` (rotated, 5 MB × 3): detection pauses/resumes,
  zone triggers, playback start/end/failure, recovery and errors.
- Status line every 10 s (`RUNTIME_STATUS_INTERVAL_S`) in the application
  log: scan rate, scan queue, dropped scans, tracks, calibration, what is
  showing, queue length, plays and failures, and memory use. This is the
  timeline for the 8-hour run (7.2.1).
- Device health: `tools/pi_diagnostics.sh` (power, temperature, throttling,
  previous-boot kernel messages, ADM logs). Run `sudo bash
  tools/pi_diagnostics.sh journal` once, `bash tools/pi_diagnostics.sh log`
  during long runs, and `sudo bash tools/pi_diagnostics.sh collect` after any
  unexpected restart.
- Visitor log: `data/recordings/visits_YYYY-MM-DD.jsonl`, one line per zone
  visit (with time spent), completed or failed play. Kept 90 days. Summary on
  the Operation page; Excel download of the last 30 days for test evidence.
