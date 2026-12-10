# Measurement procedure

How to measure response time (brief 7.1.1), false triggers (FR6, 9.1) and
detection rate (FR1). Every report is produced from the visitor log by
`tools/measurements.py`; keep the saved `.xlsx`/`.csv` files and the session
notes as evidence.

## Before any session

- Sensor mounted in its final position and calibrated (Display Monitor →
  LiDAR Scan shows *ready*).
- Zones drawn and checked in Zone View. Idle content set.
- Note in a session log: date, start and end time, who walked, room layout,
  and anything unusual. The scripts select data by time window, so accurate
  start/end times matter.
- Run the commands below on the Pi from the project folder, with the venv
  active (`source .venv/bin/activate`).

## Session 1: false triggers (empty room)

1. Clear the area. Leave the furniture and fittings as they will be in use.
2. Note the start time, leave the room, and come back after at least 2 hours
   (overnight is better).
3. Report:
   ```bash
   python tools/measurements.py false-triggers --from "2026-12-10 18:00" --to "2026-12-11 08:00" --out false_triggers.xlsx
   ```
   Every zone entry in the window is a false trigger. With none, the script
   states the 95% upper bound on the rate (rule of three: 3 ÷ hours), which
   is the honest way to report "zero".
4. Repeat as separate stress sessions: a chair or bag left inside a zone;
   people walking just outside the area; anything that moves by itself
   (curtain, fan, screen).

## Session 2: walk-throughs (response time and missed detections)

1. Mark each zone's edge on the floor with tape.
2. Walk through each zone a known number of times (e.g. 30), from outside
   the area, at slow, normal and brisk pace. Use at least 2–3 different
   people. Leave time for each video to finish before the next walk-through,
   unless you are deliberately testing the queue.
3. Response time, with everything slides 9, 16 and 18 need (ready-to-paste
   text, the verdict against the target, and the chart):
   ```bash
   pip install matplotlib   # once, for the chart
   python tools/measurements.py latency --from "2026-12-10 14:00" --to "2026-12-10 15:00" \
       --list --chart latency_chart.png --out latency.xlsx
   ```
   The target defaults to the deck's: at least 90% within 500 ms and none
   over 1.5 s (`--target-pct`, `--limit-ms`, `--max-ms` change it). `--list`
   prints every entry with its time, for matching against the footage.
4. Detection rate (one walk-through = one zone entry expected per zone):
   ```bash
   python tools/measurements.py walkthroughs --from "2026-12-10 14:00" --to "2026-12-10 15:00" --expected 30
   ```

### What the latency figure covers

| Stage | Starts | Stops |
|---|---|---|
| detect | first LiDAR scan with the person inside the zone | zone entry confirmed |
| decide | entry confirmed | video queued |
| display | video queued | new picture swapped in on the kiosk page (or GStreamer reports PLAYING) |
| **total** | **first scan inside the zone** | **picture swapped in** |

Triggers that had to wait behind another visitor's video are excluded by
default (that is queue time, not response time); `--include-waiting` adds
them.

The software figure does **not** include:

- **Scanner capture delay.** The C1 rotates at about 10 Hz, so a person may
  cross the line up to ~100 ms before the scan that first sees them is
  delivered.
- **Screen lag.** The picture appears up to one refresh later (~17 ms at
  60 Hz), plus the display's own processing delay (often tens of ms).

So the software total under-reads the true end-to-end time. The camera
check measures the true total.

## Session 3: camera cross-check (true end-to-end latency)

1. Put the phone where one shot shows both the taped zone edge at floor level
   and the screen. Use slow-motion video (240 fps ≈ 4.2 ms per frame).
2. Walk across the line about 20 times, at normal pace.
3. For each crossing, step through the video frame by frame: frame A = the
   first frame where the leading foot (or the body, at your sensor's height)
   is over the line; frame B = the first frame where the new video is
   visible. Latency = (B − A) × frame time.
4. Note which tool-reported trial each crossing matches (by time, from
   `--list`), and compare: the difference between camera and software totals
   is the part the software cannot see (capture delay plus screen lag).
5. Frame-count about 10 entries; there is no need to count all 60. Take the
   average difference and re-run the report with it, so every figure is an
   end-to-end estimate:
   ```bash
   python tools/measurements.py latency --from "…" --to "…" --offset-ms 85 --chart latency_chart.png
   ```
   (85 is an example; use your measured average.) State in the report that
   all entries were timed by software and 10 were checked on camera.

## Reporting

For each figure, state: the number of trials and people, the method and its
timing points (table above), median, 95th percentile (nearest-rank) and
maximum, and the uncertainty. Uncertainty sources: the camera's ±1 frame at
each end (±8 ms at 240 fps); judging the "over the line" frame; and, for
software-only figures, the up-to-100 ms scan interval plus screen lag.

If response time exceeds 500 ms, record the result and the options in the
Engineering Decision Log before changing anything (options in order of
preference: preload the likely next video on the kiosk page; push changes to
the page instead of 100 ms polling; confirm zone entry after 1 scan instead
of 2, which needs a new false-trigger session).
