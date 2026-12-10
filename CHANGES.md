# Review and clean-up — 9 December 2026

Based on the `ADM_Interactive_Display_Project.zip` snapshot (latest edits 8 Dec).
Test suite: 14/18 passing before → 36/36 passing after (one import test
removed with its deleted module).

## Playback queue — 6 ways the queue could jam permanently

Each case was reproduced with a simulation harness against the original code
(all six jam) and against this version (all six recover). The cases are now
permanent tests in `tests/test_playback_queue.py`. In every case the original
code had no timeout, so only a restart of ADM cleared it.

1. **A playback error mid-video stopped the queue for good.**
   `_handle_playback_error` called `confirm_failed()`, which only removes
   *pending* requests, so the failed *active* request was never cleared. Added
   `PlaybackController.fail_active()`.
2. **HDMI state changes mid-video stranded the queue.** The output (GStreamer
   or browser) was re-read from the HDMI connector on every loop. Many TVs
   report "disconnected" in standby or when switched to another input. If that
   happened during a video, the loop polled the wrong output, never saw the
   video end, and stopped. The output is now pinned to whichever one started
   the active video, and a leftover browser hand-off is withdrawn when HDMI
   returns.
3. **An unplayable video blocked everything behind it** (GStreamer). If the
   head of the queue failed to prepare, it was retried forever at about 20 Hz,
   each attempt rebuilding a GStreamer pipeline. A missing file now fails
   immediately, retries are limited to one every 0.5 s, and the head is failed
   after `PLAYBACK_START_TIMEOUT_S` (15 s).
4. **The browser never confirming a start blocked everything** (tab closed,
   autoplay blocked with nobody to tap, MP4 failed to download). The hand-off
   is now failed after `BROWSER_START_TIMEOUT_S` (20 s).
5. **The public display page disappearing mid-video blocked everything**,
   because "ended" never arrived. The public display's polling is now a
   heartbeat. If it stops for `BROWSER_HEARTBEAT_TIMEOUT_S` (10 s), the video
   is treated as failed. The Display Monitor's preview does not count as a
   heartbeat.
6. **Visitor requests were orphaned and later played to an empty room.**
   Tracking is reset after LiDAR recovery and on every scan while the sensor
   is not localised, but no exit events are generated, so queued visitor
   requests were never cancelled. These requests are now dropped on reset.
   Scheduled adverts and the video already playing are not affected.

Related fixes:
- **Public display replay glitch.** After a video ended, the page could poll
  again before ADM processed "ended", then restart the same video untracked.
  The page now refuses to replay a finished token.
- A cancelled request is withdrawn from the browser hand-off. A
  higher-priority request arriving while the page loads another waits for it,
  instead of failing.
- LiDAR scan queue: `task_done()` was skipped for scans discarded during
  bridge recovery. This was harmless today, but would hang any future
  `scan_queue.join()`.

The three timeouts are in `config/settings.py` under the playback controller
section.

## Zone, tracking and web interface review

Tested with a LiDAR simulator (0.72° beams, range noise) driving the real
detection → tracking → zone pipeline (`tests/test_zone_tracking_review.py`).

Fixed:
- **Zone edits had no effect until ADM was restarted.** The dashboard and the
  running system each hold their own zone configuration, and the running
  system never re-read it. It now reloads within about 1 s when the zone or
  site file changes on disk. An unreadable file (e.g. a half-finished hand
  edit) keeps the previous zones.
- **Deleting or disabling an occupied zone left its queued video to play
  later.** The zone monitor's `ZONE_REMOVED` event was ignored by `main.py`;
  it is now handled like an exit.
- **A visitor standing on a zone edge re-triggered it** (7 entries a minute in
  simulation, each able to restart the video). Added an exit margin
  (`ZONE_EXIT_MARGIN_M = 0.15`): an occupant must move 15 cm beyond the edge
  to leave. Now 1 entry; walking through a zone still gives one entry and one
  exit.
- **Speed was overstated after brief occlusions** (3.78 m/s for a 1 m/s
  walker), because displacement over several scans was divided by one scan's
  time. Also, unsmoothed velocity marked a standing visitor as "moving" in 28%
  of scans. Velocity now uses the real elapsed time and light smoothing
  (`TRACK_VELOCITY_SMOOTHING = 0.4`): 0.97 m/s and 0% respectively.
- **Zones could be given an image, which ADM cannot show,** so entering them
  silently did nothing. The Zone Editor now offers videos only, and entering
  a zone without a video logs a clear warning.

Checked and fine: walkers at waist and knee height and at 7 m are tracked as
one continuous track; two people passing 0.4 m apart keep their identities;
switching sites while running is blocked with a clear message; zone shapes
are validated (minimum 3 points, non-zero area).

Not changed (feature gaps, listed for planning):
- No login on the dashboard: anyone on the network can change the setup.
- Zone corners cannot be dragged after drawing (redraw to change a shape),
  and there is no undo while drawing.
- No way to delete a site or view logs from the dashboard.
- No per-zone minimum dwell time: passing through a zone triggers it.
- Overlapping zones are allowed and both trigger, playing one after the other.
- No sound: audio is discarded by the video player.
- The `/api/ws` WebSocket endpoint exists but no page uses it.

## Ready for Git

The LiDAR SDK's own `.gitignore` ignored its whole `output` folder, so Git
left out the prebuilt bridge (`adm_lidar_bridge`), its library and
`ultra_simple`, and a cloned copy could not read the sensor. That line is
removed.

Added `.gitattributes`: Linux line endings for all text files (so scripts
edited or committed on Windows still run on the Pi), and binary handling for
videos, images, spreadsheets and the LiDAR SDK build output.

## Boot-file changes are flushed to the drive immediately

Found on the Lite install with an under-powered supply: `cmdline.txt` on the
FAT boot partition was left empty (0 bytes) after a power cut, so the Pi could
not find its system partition. `install_kiosk.sh` and
`install_adm_hotspot.sh` now `sync` straight after changing boot files.
`SETUP.md` troubleshooting explains the symptom and the fix.

## Visitors further from the sensor are detected (zones 2 and 3)

Found on site: only zone 1 (about 1 m from the sensor) triggered; at 2-3 m
the visitor showed as a few points and no track. Measured: about 4 points
from the visitor's legs at 3 m (6 with a sheet of paper held in front).
Two faults, each enough on its own to drop such a visitor:

- **Foreground floor:** after background removal, fewer than max(8 points,
  3% of the scan) were all discarded as noise. A visitor at 2-3 m in dark
  clothing returns 4-6 points, so they were deleted before detection; near
  the sensor they return 15+ and passed. Removed: noise is rejected later by
  cluster size, point count and movement confirmation.
- **Width measured along x only:** the cluster "width" was the axis-aligned
  x extent. A visitor straight ahead of the sensor (legs side by side along
  y) measured 0.01 m for a 0.22 m span and scored 0.08 (pass mark 0.30). Width
  is now the cluster's true largest span in any direction; depth is the
  extent along the line of sight. Clusters wider than PERSON_MAX_WIDTH_M
  (1.0 m) are now rejected outright (with true sizes, a soft penalty let 2 m
  wall fragments pass).

The old x-extent had been hiding phantom pairs of seat legs; with true sizes
they reappeared (12-15 in 3 minutes), so the room map now keeps spots seen in
at least 20% of calibration scans (`CALIBRATION_MIN_PRESENCE` 0.3 to 0.2).

Simulated lecture room with a dark-clothing return model (about 4 points at
3 m): empty room 3 min, 0 phantom tracks (two seeds); visitor with normal or
dark clothing, walking either way, every zone entered exactly once per pass
(3 / 3 / 3), tracked 96-100% of the time in zone 3. Tests:
`tests/test_cluster_size.py`, `tests/test_classroom_scene.py::
test_a_few_points_from_a_distant_visitor_are_kept` (fails with the old floor).

## Saved files survive a power cut (FR14, FR12)

Found on the Pi with an under-rated supply: after an update, every site file
(site.json, zones.json, calibration.json, advertisements.json and their
last-good copies) came back as 0 bytes. Linux keeps newly written data in
memory for a few seconds; a brown-out in that window leaves files that exist
but are empty. ADM's saves wrote a temporary file and renamed it, which
protects against a crash mid-write but not against power loss just after.

- New `utils/durable_write.py`: write to a temporary file, `fsync` it,
  rename it into place, then `fsync` the folder. Used by every save path:
  zones and site settings (and their `.good` copies and recovery copies),
  the selected site, new sites, the room map and its preview, the advert
  schedule and its fired history; video uploads are `fsync`ed before they
  are committed.
- Tests: `tests/test_durable_writes.py` (each save path calls `fsync`; a
  failed save leaves the old file intact and no temporary file behind).
- Installation steps now end with `sync` before restarting.

This makes ADM's own saves safe; it cannot protect files copied by hand
during a brown-out, and the real fix remains a proper 5 V / 5 A supply.

## Leg-height detection (sensor at knee height, DEC-017)

Found on site after the phantom fix: with the sensor at knee height, only
the zone nearest the sensor triggered, and erratically; further out, a
visitor appeared as one or two stray points. At knee height the sensor sees
two legs, which are often more than 0.20 m apart mid-stride, so they were
split into two small shapes that did not count as a person, worse with
distance as the points spread out.

Simulated lecture room, leg-height visitor, three zones at about 1.6, 2.4
and 3.2 m, three walk-throughs, plus 60 s of empty room first:

| Settings | Tracked in zone 1 / 2 / 3 | Entries (3 passes) | Phantoms |
|---|---|---|---|
| previous (join 0.20 m, width 0.20 m) | 100% / 28% / 6% | 3 / 3 / 0 | 0 |
| **join 0.35 m, width 0.10 m, 3 points (adopted)** | 100% / 100% / 100% | 3 / 3 / 3 | 0 |
| join 0.45 m, width 0.10 m, 2 points | 100% / 100% / 100% | 3 / 3 / 3 | 14 |
| join 0.35 m, width 0.10 m, 2 points | 100% / 100% / 75% (one seed) | 3 / 3 / 3 | 4 |

Adopted on three random seeds (all 3 / 3 / 3 entries, 0 phantoms):
`CLUSTER_DISTANCE_THRESHOLD_M` 0.20 to 0.35 and `PERSON_MIN_WIDTH_M` 0.20 to
0.10; `CLUSTER_MIN_POINTS` stays 3 (2 let noise pairs through). Two visitors
walking side by side 0.8 m apart stay separate; two people closer than about
0.5 m may be seen as one (the zone is occupied either way). Test:
`tests/test_classroom_scene.py::test_leg_height_visitor_triggers_a_zone_3_m_away`
(fails with the previous settings).

## Phantom visitors and alignment in real rooms

Found on site in a lecture room: with the room empty, Zone Tracking showed
10 to 12 "visitor" tracks at fixed spots, and zones 2 and 3 triggered (2 in
3 minutes, about 40 an hour). Reproduced with a simulated lecture room
(walls, rows of thin seat legs, the C1's 0.72 degree resolution and a random
angular offset per rotation), which also exposed a second fault.

- **Alignment fault:** the alignment check never tried "the sensor has not
  moved". It started from the centres of mass of the scan and the map, which
  differ when the sensor is near a wall, and converged to a wrong pose, so a
  correctly calibrated sensor could be reported as not localised. It now
  refines from the current pose first and accepts it only for a small
  correction (up to 0.5 m and 20 degrees); otherwise the global search runs
  as before, so a genuinely different scene stays flagged.
- **Phantom visitors:** thin legs are hit on only some scans; the map kept a
  spot only if seen in 6 of 10 scans, so legs were left out and then
  appeared as visitors. The map now uses 30 scans (about 3 s) and keeps spots
  seen in at least 30% of them (`CALIBRATION_SCANS = 30`, new
  `CALIBRATION_MIN_PRESENCE = 0.3`).

Simulated lecture room, 3 minutes empty: confirmed visitor tracks 15 before,
0 after (two random seeds); a visitor walking in is still detected and
triggers the zone at the same moment (0.2 s after reaching its edge).

Considered and not adopted: a wider background tolerance (0.13 to 0.20 m:
15 to 14 phantoms, barely helps); requiring 0.25 m of movement to confirm a
track (15 to 10 alone; it also stops very slow visitors, under about
0.1 m/s, from being detected, against the brief's "regardless of mobility").
`TRACK_CONFIRMATION_DISPLACEMENT_M` remains 0.08 and can be raised on a site
that still shows phantoms, with that trade-off.

Existing room maps were built with the old rule: use **Replace Room Map**
and calibrate again after updating. Tests: `tests/test_classroom_scene.py`.

## Tests independent of the installed system

Found when running the tests on the Pi after updating (2 failed, 70 passed):
- `test_no_good_copy_still_starts` copied the device's real `default_site`,
  which on a used system contains last-good copies (`.good`), so recovery
  correctly used them and the test's expected warning never came. The test
  helper now copies only the site's own files.
- `test_replace_route` used FastAPI's HTTP test client, which needs a package
  that is not in the installed requirements; it now calls the route directly.
Both failures were test problems, not software faults. Verified with a copy of
the Pi's conditions (backup files present, no HTTP client package): 73 passed.

## Calibration robustness and Replace Room Map (FR7, FR8, FR12)

Found on the hardware: after the sensor was adjusted, LiDAR Scan reported
"recalibration required" and visitors were no longer detected, even once the
sensor was back in place. Reproduced in simulation: about 1.5 s of disturbed
scans (15 failed alignment attempts, one per scan) locked the system, and
nothing re-checked afterwards, so it stayed locked until someone clicked
Realign. (People standing near the sensor, even very close, did not trip it.)

- Alignment must keep failing for 15 s (`CALIBRATION_LOST_AFTER_S`) before
  "recalibration required" is reported; a 2 s disturbance now clears itself.
- In "recalibration required", ADM re-checks every 3 s
  (`CALIBRATION_RECOVERY_INTERVAL_S`) and resumes by itself when the room
  matches again; a genuinely different scene stays flagged.
- While failing, alignment is retried at most every 0.5 s
  (`CALIBRATION_RETRY_INTERVAL_S`): one attempt can take about 0.2 s, and
  retrying on every scan for up to 15 s would starve the main loop.
- New **Replace Room Map** button on Display Monitor, LiDAR Scan (route
  `POST /api/display/calibration/replace`): sets the map aside as
  `calibration.json.replaced-<time>`, keeps zones, and makes initial
  calibration available again, so recalibrating after moving the sensor no
  longer needs SSH (FR7).
- Tests: `tests/test_calibration_robustness.py` (brief disturbance, sustained
  failure and automatic recovery, a different scene stays flagged, map
  replacement, route). Verified in a real browser.
- `SETUP.md` troubleshooting covers "recalibration required" and sensor
  height (floor-level mounting sees ankles and furniture legs).

## Diagnostics: persistent journal now really persists

Found on the Lite install: `pi_diagnostics.sh journal` reported success, but
the previous boot's log was lost, because Raspberry Pi OS configures the
journal as memory-only and creating `/var/log/journal` does not override that.
`journal` mode now writes a drop-in
(`/etc/systemd/journald.conf.d/90-adm-persistent.conf`: `Storage=persistent`,
`SystemMaxUse=100M`), flushes, and only reports success when the journal is
on disk. `collect` now strips NUL bytes (from `/proc/device-tree/model`), so
the evidence file is plain text and `grep` works on it.

## Hotspot installer handles Wi-Fi switched off on a fresh Lite install

Found during the first Lite install: with no Wi-Fi set in Raspberry Pi
Imager, the Wi-Fi country is unset and the radio stays "unavailable", so the
hotspot was created but could not start. `install_adm_hotspot.sh` now
unblocks the radio, sets the Wi-Fi country if none is set (GB, or
`WIFI_COUNTRY=..`), waits up to 15 s for Wi-Fi to become available, and stops
with a clear message if it does not.

## Latency report produces the close-out deck's figures

`tools/measurements.py latency` now also prints ready-to-paste text for the
close-out deck (slide 9 measured column and verdict, slide 16 step 1, slide
18 headline) against the deck's target (at least 90% within 500 ms, none over
1.5 s; `--target-pct`, `--limit-ms`, `--max-ms`), and gains:
- `--chart FILE.png`: histogram of response times with the target and the
  slowest entry marked, in the deck's colours (needs `pip install matplotlib`;
  without it the report says so);
- `--list`: every entry with its time, to match against camera footage;
- `--offset-ms`: adds the extra delay found by the camera check, so all
  figures become end-to-end estimates.
`docs/measurement_procedure.md` updated (frame-count about 10 entries rather
than all 60). Tests: `tests/test_measurements.py`.

## Lite tidy-ups before reflashing

- `kiosk.sh` header now describes both ways it starts (cage on Lite, desktop
  autostart on the desktop version).
- `SETUP.md`: installs `unzip` before using it (may be missing on a fresh
  Lite image); GStreamer packages marked optional (only used when
  `VIDEO_OUTPUT_MODE` is not "browser"); expected test result corrected from
  a stale "36 passed" to "67 passed" (or "66 passed, 1 skipped" without
  GStreamer, verified); outdated troubleshooting entry about HDMI-based
  output switching replaced.
- `run_adm.sh` only warns about missing GStreamer when the GStreamer output
  is actually selected (verified in both modes). Previously it warned that
  "HDMI video playback will fail" even in the default browser mode.

## Raspberry Pi OS Lite support for the kiosk display

The display (FR11) previously needed the desktop version of Raspberry Pi OS.
`install_kiosk.sh` now detects Lite (or takes `--lite`/`--desktop`) and on
Lite:
- installs cage (a minimal Wayland kiosk compositor), Chromium and curl;
- logs in automatically on the Pi's screen only (tty1; SSH unaffected) and
  starts `kiosk.sh` inside cage from the login profile, so if cage exits the
  automatic login starts it again;
- hides boot messages, the console cursor, login messages and the rainbow
  splash (`cmdline.txt` options added once; `disable_splash=1` under `[all]`).
Every step is idempotent (tested by running the installer twice against
sandbox copies of the profile and boot files). `kiosk.sh` now tells Chromium
to use Wayland directly when running under a compositor. `SETUP.md` now uses
Lite. The desktop path is unchanged.

Still to verify on the Pi: cage and Chromium starting on the real screen
(this cannot be exercised in the review environment).

## Installer Wi-Fi name matches the close-out presentation

The hotspot installer's default network name is now **ADM_Display** (was
ADM-Installer), the name used in the team's demonstrations and the close-out
presentation. The connection profile on the Pi keeps the name `ADM-Installer`,
so re-running the installer on a Pi that already has the hotspot replaces it
rather than adding a second, competing profile.

## Adopted from a separate branch, and a corrected diagnostics script

A separately fixed copy of the original `main.py` was reviewed. Two of its
ideas were adopted. Its watchdog and retry were not: they wait for an active
request in a "STARTING" state that the playback controller never produces,
and all six queue-jam scenarios still jammed with it. Its per-zone cooldown
(ignores genuine second visitors) and static-track filter (duplicates the
tracker's movement check and room calibration) were also not adopted.

- **Status line every 10 s** (`RUNTIME_STATUS_INTERVAL_S`; 0 turns it off):
  scan rate, scan queue, dropped scans, tracks, calibration, output, what is
  showing, waiting items, plays, failures, memory. The first cycle only
  starts the measurement period, so start-up never logs a misleading
  "0 scans/s".
- **Output mode read at most once a second** instead of several times per
  loop. A playing video stays pinned to its output as before. Side effect:
  in `auto` mode, for up to 1 s after the HDMI state changes, the next item
  may still use the previous output (never a jam; the queue-jam scenario S5
  now checks "not stuck" rather than "switched instantly"). With the default
  `browser` mode the output never changes.
- **`tools/pi_diagnostics.sh`** (corrected version of the supervisor's
  script): kernel messages from the previous boot (`journalctl -k -b -1`;
  `dmesg` only shows the current boot), out-of-memory kills, ADM's own log
  file and status lines, exact process names, throttle flags in plain words,
  and a plain verdict on the negotiated power supply. ShellCheck clean.

## Fourth code audit

Full static checks (pyflakes on app and tests, pylint errors and warnings,
duplicate-code detection, ShellCheck, JavaScript syntax, unused settings,
dead code), plus edge-case and soak tests of the new measurement code.

- No errors found. The new code passed every static check.
- Redundancy removed: `get_logger()` (a wrapper around Python's own
  `logging.getLogger`) and `shutdown_logger()` (duplicates Python's
  automatic flush and close of log files at exit). Neither was called.
- `tools/measurements.py` edge cases checked: damaged log lines are skipped,
  non-numeric or incomplete timing records are excluded rather than
  crashing, a window across midnight reads both days' files, and bad input
  gives a clear message.
- Soak test with timing enabled (20 simulated minutes, 317 plays): memory
  flat after warm-up (62 → 63 KiB), pending first-inside notes at most 2 and
  back to 0, and no failed plays. The visitor log grows about 7 MB per 8 h
  under continuous heavy traffic (a visitor every 5 s), capped by the 90-day
  retention.
- Assessed and kept: two small duplicated input-check snippets (zone monitor
  and buffer manager; controller and preloader ID checks). They are short,
  stable, and the messages differ.

## Measurement tooling (7.1.1 response time, FR6 false triggers)

Measures without changing behaviour: nothing in detection, triggering or
playback decisions is altered.

- **Per-trigger timing:** each zone-triggered video now logs one
  `trigger_timing` line in the visitor log. It covers the first LiDAR scan
  with the person inside the zone (zone monitor), entry confirmed, video
  queued, and picture shown, with detect/decide/display/total milliseconds.
  The kiosk page sends its own swap time (same machine, same clock),
  validated against the server's receipt time with a fallback. GStreamer
  output stamps the moment of PLAYING. Triggers that waited behind another
  video are flagged so queue time is not reported as response time.
- **`tools/measurements.py`** with `latency`, `false-triggers` (including the
  rule-of-three bound when none are seen) and `walkthroughs` reports, each
  saveable to `.xlsx`/`.csv`.
- **`docs/measurement_procedure.md`:** the three sessions, the slow-motion
  camera cross-check, the timing points, and how to state uncertainty.
- Verified end to end in a real browser (6 triggers, page swap time used);
  tests in `tests/test_measurements.py`.

## Third code audit

New methods this time: pylint warnings, duplicate-code detection,
ShellCheck on the install scripts, and an accelerated soak test (20
simulated minutes of visitors through two zones, 12,000 scans, 292 plays).

- **FR12 gap fixed:** an unexpected error in video polling or the LiDAR
  recovery check ended ADM's main loop. The dashboard process stayed up, so
  systemd never restarted it, and the display stopped until someone pressed
  Start. Now each loop cycle is protected (errors are logged and the loop
  continues; 50 in a row exits for a clean restart). The runtime manager also
  supervises ADM's thread and restarts it if it dies without a stop request
  (5 s, backing off to 60 s on repeated failure). An explicit stop is never
  undone. Tests: `tests/test_fr12_recovery.py`.
- **Duplicate code merged:** three slightly different copies of "read a
  track's position" (tracker, zone monitor, buffer manager) are now one
  function in `utils/calculations.py`. The tracker's copy was the weakest
  (no type check, no overflow handling).
- Minor warnings fixed: an unnecessary lambda, an unused unpacked variable,
  and a duplicate import.
- Soak test: ADM's own memory stayed flat (about 11–22 KiB traced) with no
  growing internal state, which is evidence towards the 8-hour requirement.
  ShellCheck: no warnings. The dashboard loads nothing from the internet.

## Second code audit: errors and redundancies

Same method as the first audit (pyflakes, pylint errors, vulture,
import-graph reachability, settings/template/static usage), with every
finding confirmed by hand or by a test before changing it.

Errors fixed:
- **Zone priority edits were silently ignored.** The Zone Editor sends
  `playback_priority`, but the stored `priority` took precedence, so changing
  a zone's priority saved "successfully" without effect. This mattered for
  the FR9 multi-person policy, which is priority-based. The editor's value
  now wins; older files with only `priority` still load.
- **Creating a zone without a buffer distance was rejected** ("Buffer
  distance must be numeric") although the API marks it optional. A missing or
  empty value now uses the site default.
- **Media type lists had drifted apart:** seven separate copies, and the zone
  manager's lacked `.gif`. There is now one list in `config/settings.py`
  (`VIDEO_EXTENSIONS`, `IMAGE_EXTENSIONS`) used everywhere in Python. The
  Media Manager page keeps a browser-side copy for its pre-upload check; the
  server validates every upload.

Redundancies removed:
- `recording/event_logger.py`, `excel_logger.py` and `detection_logger.py`,
  all superseded by the visitor log. Removed with their seven settings,
  including four `RECORD_*` switches that did nothing.
  `raw_scan_logger.py` is kept as the basis for the record-and-replay tool
  the brief recommends (section 10.7), now writing to `data/raw_scans`.
- The dashboard WebSocket system (manager class, `/api/ws` endpoint, helper
  and six broadcast calls, 178 lines). No page ever connected to it.
- A second, unreachable end-of-video/error path in `main.py` (and its
  30-line helper), left over from an older player interface.
- `scan_callback_count`, written but never read.

Added as proper settings (previously hard-coded fallbacks):
`VISITOR_LOG_RETENTION_DAYS`, `IMAGE_DEFAULT_DURATION_S`.

Kept deliberately: small unused accessor methods on classes (e.g.
`get_track`, `pause`, `set_volume`), harmless public API.

## Brief compliance: idle content, clean transitions, recovery, commissioning

Reviewed against the ADM project brief (Issue 1). Behaviour is documented in
`docs/behaviour.md`; tests are in `tests/test_brief_features.py`.

- **FR10, idle content:** new **Idle Screen** page. The chosen video loops
  (or image stays) whenever nothing else needs the screen; visitor videos and
  adverts take over immediately and it returns afterwards. It runs through
  the normal queue at the lowest priority, so all queue safeguards apply. On
  GStreamer output the video rewinds in place instead of restarting. It is
  not offered when no display page is connected, and backs off for 60 s if
  its file cannot be played.
- **FR11, clean transitions:** the default output is now a full-screen kiosk
  browser (`VIDEO_OUTPUT_MODE = "browser"`; `install_kiosk.sh`). The display
  page has two layers. The next item is swapped in only once it is playing,
  and an ended video holds its last frame. Videos are muted (audio is out of
  scope) so they always autoplay, and the page checks for new content every
  100 ms. In headless Chromium: 0 of 675 rendered frames without content,
  and items appeared 100–220 ms after being queued. The kiosk replaces the
  desktop's startup programs, waits for ADM before opening, and restarts the
  browser if it exits. Direct GStreamer output remains as
  `VIDEO_OUTPUT_MODE = "gstreamer"` (it has gaps, so it does not meet FR11).
- **FR14, recoverable configuration:** ADM keeps a last-known-good copy of
  each site file and of `selected_site.json`. A damaged file at startup is
  set aside and the good copy restored (logged). With no good copy, ADM
  starts with no zones instead of failing to start. Previously a damaged
  `zones.json` stopped ADM starting.
- **7.3.2 / no site network:** `install_adm_hotspot.sh` now starts the
  installer Wi-Fi at every boot by default (`--manual` for on-demand).
- **FR13, logging:** the visitor log records zone visits (with time spent),
  completed and failed plays, one file per day kept for 90 days. The
  Operation page shows a daily summary and offers an Excel download of the
  last 30 days. Its Video Playback card is now live, and the unconnected
  "Session Management" card was removed.
- **Stretch (9.3), content beyond video:** image adverts are now shown for
  their set duration on both outputs (previously skipped silently).
- Removed: the opening-hours feature, which was started but is not in the
  brief and would rely on a clock that cannot be guaranteed without
  internet.
- A repeated "started" message from the display page no longer clears the
  screen.

Still to verify on the real hardware: FR11 on the actual screen, 7.1.1
latency measured end to end (sensor to picture), and the 8-hour run.

## Log flood before calibration

With logging enabled, an uncalibrated or realigning sensor produced about 30
INFO lines a second. ADM cleared visitor tracking on every scan while
unlocalised, and each clear logged three lines. Tracking is now cleared once
on entering that state, with a single "paused" line and a "resumed" line when
the sensor is localised again (`tests/test_tracking_pause.py`).

## HDMI playback and boot-time service

- **HDMI video now requests full screen.** `VideoPlayer` accepted a
  `fullscreen` option but never applied it, so on the Raspberry Pi OS
  (Wayland) desktop the video would open in a window. The fullscreen
  property is now set on the sink, including the real sink that
  `autovideosink` picks at runtime (e.g. `waylandsink`). `kmssink` is
  unchanged, as it is already full screen.
- **The boot service can now reach the screen.** `install_adm_service.sh`
  previously created a service with no access to the desktop session, so
  HDMI videos would fail when ADM started on boot. It now detects a desktop
  install and passes the session's Wayland socket to the service. Without a
  desktop it installs as before.
- **First real GStreamer test.** The HDMI path had never been run (the
  earlier report lists it as not validated). Using GStreamer 1.24 in the
  review environment, all three bundled MP4s decoded and reached
  end-of-stream through the real `VideoPlayer`. The full queue chain
  (controller → preloader → player → completion) played three requests in
  the correct priority order with no failures. Only the physical screen
  could not be tested.
- Added `SETUP.md`: a complete walkthrough from Raspberry Pi Imager to
  start-on-boot.

## Code audit: errors and redundancies

Method: pyflakes, pylint error checks, vulture (dead code), an import-graph
reachability check from both entry points, a template/JS/CSS usage check,
and a settings usage scan. Each finding was confirmed by hand before any
change was made.

### Errors fixed
- **ADM's log messages were all being discarded.** Nothing configured
  logging, so under uvicorn only WARNING and above survived. Every INFO
  message was dropped: playback started, calibration progress, LiDAR
  recovery, and queue decisions. `utils/logger.py` already existed for this
  but was never called. It is now set up at startup: console (journalctl)
  plus `logs/adm_display.log`, 5 MB × 3, rotated. Measured volume: about 2
  lines per 10 s while visitors are moving (events only, nothing per scan).
- **The Media page could delete videos that were in use.** Delete protection
  only recognised older field names. It did not recognise the current zone
  format (`"media": {"filename": ...}`) or the advert format
  (`media_filename`), so a video used only by, for example, `hall_1`'s zones
  or a scheduled ad could be deleted. Both formats are now protected.
- **The README setup broke HDMI playback.** It said to install ROS 2, which
  nothing uses any more, and to create the venv *without*
  `--system-site-packages`. That venv cannot import GStreamer's `gi`
  bindings, so every HDMI video fails. The README now gives the correct apt
  packages and venv command, plus how to fix an existing venv. `run_adm.sh`
  warns at startup if `gi` is missing.
- **Display Monitor fields flickered during adverts.** `display_scene.js`
  overwrote the media/zone/track fields owned by `display.js`. During a
  scheduled advert one script showed no track and the other showed the ad's
  internal negative ID. The duplicate writes are removed.

### Redundancies removed
- **Unused modules:** `processing/calculations.py` (never imported; geometry
  lives in `utils/calculations.py`), `utils/timestamps.py`,
  `hardware/sensor_monitor.py` (superseded by `lidar_health.py`; only a test
  imported it), and `dashboard/templates/videos.html` (`/videos` renders
  `media_manager.html`).
- **Dead code:** `ADMApplication._process_next_queued_scan` (a duplicate of
  the run loop), `router.adm_running` (written in 8 places, never read; its 7
  now-empty lock blocks were removed too), and `BrowserOutput.is_busy_with_other`
  (my own leftover from the first review pass, superseded by the queue fix).
- **Settings:** removed 37 that nothing reads (122 → 85). These were ROS
  leftovers, compatibility aliases, and switches that did nothing if changed,
  such as `VIDEO_FULLSCREEN`, `VIDEO_LOOP_ENABLED`, `DASHBOARD_DEBUG`,
  `DATABASE_*` and `PRELOAD_MAX_VIDEOS`. Every remaining setting was checked
  to have an identical value afterwards.
- Unused imports (4), the media upload's duplicate re-derivation of an
  already-validated filename, and stale package docstrings.

### Kept deliberately
- **`recording/`** (raw-scan, detection, event and Excel loggers): imports
  cleanly but is not connected to the runtime, so nothing is recorded. It
  looks like an unfinished feature rather than dead code, so it is kept along
  with its `RECORD_*` settings and the `openpyxl` dependency.
- Small unused accessor methods on classes (e.g. `get_track`, `pause`,
  `set_volume`): harmless public API, not worth the churn.
- Reviewed with no change needed: LiDAR bridge process shutdown
  (terminate → wait → kill, readers drain until exit), and zone/advert
  config writes (already atomic).

## Bug fixes

### Playback
- **Playing video was released when the visitor walked out** (`main.py`).
  `_cancel_track_playback` compared against `"PLAYING"`, but the
  PlaybackController only ever sets `"playing"`. The "let playing video finish"
  branch therefore never ran: the active request was released while video kept
  playing, the queue then started or failed the next request on top of it, and
  in browser mode the next request was marked failed.
- **Browser mode failed queued requests while the browser was busy**
  (`main.py`, `video/browser_output.py`). If the browser still held an earlier
  hand-off, `offer()` returned False and the next request was marked failed.
  Requests now stay queued until the browser is free. A request cancelled
  before it started is also withdrawn from the browser hand-off.

### Calibration (3 Dec changes)
- **Calibration map preview was invalid SVG** (`detection/scene_calibration.py`).
  It wrote a literal `\n` before the `<svg>` element. Browsers reject this, so
  the Display Monitor never showed the map.
- **Map image reload loop** (`dashboard/static/js/display.js`). After a failed
  image load, the page re-requested the map every 1.5 s indefinitely. It now
  loads once per site/map.
- **calibration.json was rewritten about once a second** once the sensor was
  aligned, because every periodic drift check re-saved the file and the SVG.
  It is now saved only when the pose is first established or moves by more
  than 1° or 2 cm. This reduces SD-card wear and CPU load on the Pi.
- **Calibration error messages were hidden.** A rejected request (such as
  HTTP 409 "map already exists") was immediately overwritten by the status
  refresh. Buttons also briefly showed the wrong label while a request was
  sent.

### Dashboard responsiveness
- **Display Monitor endpoints could freeze the whole dashboard**
  (`dashboard/display_routes.py`). Several `async def` handlers took the ADM
  application's threading lock, which is held during scan processing and ICP.
  That blocks FastAPI's event loop for every client. These handlers are now
  plain `def`, so FastAPI runs them in its threadpool.
- `/api/display/status` repeated a minute-by-minute search over up to a week
  (twice, duplicated code) on every 1.5 s poll. The search is now shared and
  cached for 30 s, and a cached time that has already passed is never returned.
- `/` now redirects to `/setup`. The README points installers to
  `http://<pi-ip>:5000`, which previously returned 404.

### LiDAR recovery
- A `FAULT` recovery status never cleared, even after fresh scans resumed
  (for example, a restart that took longer than the 12 s confirmation window).
  The dashboard kept reporting a fault on a healthy sensor.

### Scheduled advertisements
- `advertisement_runtime.json` was rewritten every second. It is now written
  only when an occurrence fires.
- Fired-occurrence history was trimmed to 2,000 entries alphabetically by ad
  ID, not by date. With several ads on a long-running site, this could drop
  today's entries for one ad and cause it to replay. History is now trimmed
  by date/time.

### Tests
- The calibration tests predated the 3 Dec change that made initial capture
  an explicit installer step, so all four failed. They now follow the real
  workflow: `start_initial_calibration()`, 10 scans, localise.

## Package clean-up
- **Removed `update/` and `install_display_monitor_integration.sh`.** The
  script copies the old 8.8 KB `display_routes.py` over the current 19.7 KB
  one, which would delete every calibration endpoint. Everything else in
  `update/` is already merged.
- Removed `README_INSTALL.txt` (instructions for that obsolete patch).
- Removed 10 `.backup` / `.before_*` files.
- RPLIDAR SDK: removed compiled `obj/` files (including a stray mirrored
  `/home/adm_display/...` path), Windows-only items (`dll.rar`, `bonjour.zip`,
  CP210x drivers, Visual Studio workspaces, the MFC `frame_grabber` app) and
  two unused demo binaries. Kept the SDK sources, `libsl_lidar_sdk.a`, the
  aarch64 `adm_lidar_bridge`, and `ultra_simple` for sensor diagnostics.
- Moved historical notes to `docs/history/`.
- **Added `build_lidar_bridge.sh`.** The bridge previously had no build
  rule. The script was verified to build from source.
- Added `.gitignore` and a README section on installing and updating.
- **Rebuilt the zip with forward-slash paths and Unix permissions.** The
  original Windows-made zip used backslash paths and dropped the executable
  bit, so on the Pi the bridge would extract non-executable and
  `lidar_node.py` would refuse to start it.

## Reviewed but deliberately not changed — check on site
- **Scheduled adverts always run before waiting visitors.** Ads default to
  priority 100 and zones to 1–3. If an advert's interval is shorter than its
  video (or several adverts overlap), visitors can wait indefinitely. Check
  that each advert's interval is longer than its video length.
- `PLAYBACK_ALLOW_INTERRUPTION` is off, and should stay off. The controller's
  interruption path is not connected to the players: the current video keeps
  running while the controller treats it as interrupted. The new request then
  times out, and the interrupted one later replays from the start.
- If an advert is still playing when its next occurrence comes due, that
  occurrence is marked done and skipped rather than queued again.
- `main.py` calls `scene_calibration.observe(..., scene_clear=True)`
  unconditionally, so the capture never resets when a person is detected. The
  60% persistence filter removes people walking through, but someone standing
  still for the whole capture would be learned into the room map. Gating on
  person candidates could stop calibration from ever finishing if furniture
  produces person-sized clusters, so this needs a decision based on the real
  room. Until then, keep the room empty during initial calibration.
- After any successful realignment, `_save()` updates `created_at`, so
  "last calibration time" shows the last pose save rather than when the map
  was built.
- None of this has been tested on the Pi, the RPLIDAR C1, HDMI output or the
  public browser display. The tests cover logic only.
