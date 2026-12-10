#!/usr/bin/env python3
"""
ADM measurement reports from the visitor log (data/recordings/visits_*.jsonl).

  latency        Response time per zone (brief 7.1.1), with a stage breakdown.
  false-triggers Zone entries while the area should be empty (FR6, 9.1).
  walkthroughs   Detection rate for a known number of walk-throughs (FR1).

Times are local, e.g. --from "2026-12-10 14:00" --to "2026-12-10 15:00".
With no window, the whole of today is used. Add --out results.xlsx (or .csv)
to save the rows behind each report as evidence.

Run from the project folder:  python tools/measurements.py latency --help
"""
from __future__ import annotations

import argparse
import csv
import math
import statistics
import sys
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from recording.visitor_log import VisitorLog  # noqa: E402

LIMIT_MS = 500.0  # brief 7.1.1


def parse_time(text: str | None, default: datetime) -> datetime:
    if not text:
        return default
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return datetime.strptime(text, fmt).astimezone()
        except ValueError:
            continue
    raise SystemExit(f"Could not read the time {text!r}. Use e.g. 2026-12-10 14:00")


def load(args) -> tuple[list[dict], datetime, datetime]:
    today = datetime.now().astimezone().replace(hour=0, minute=0, second=0, microsecond=0)
    start = parse_time(args.start, today)
    end = parse_time(args.end, today + timedelta(days=1))
    if end <= start:
        raise SystemExit("--to must be after --from.")
    log = VisitorLog(directory=args.dir) if args.dir else VisitorLog()
    events = []
    for event in log.read(start.date(), end.date()):
        try:
            when = datetime.fromisoformat(str(event.get("time")))
        except ValueError:
            continue
        if start <= when < end:
            event["_when"] = when
            events.append(event)
    return events, start, end


def percentile(values: list[float], pct: float) -> float:
    """Nearest-rank percentile (no interpolation)."""
    ordered = sorted(values)
    rank = max(1, math.ceil(pct / 100.0 * len(ordered)))
    return ordered[rank - 1]


def describe(values: list[float]) -> str:
    if not values:
        return "no data"
    return (f"median {statistics.median(values):6.0f} ms   "
            f"95th pct {percentile(values, 95):6.0f} ms   "
            f"max {max(values):6.0f} ms")


def save(rows: list[dict], path: str | None) -> None:
    if not path or not rows:
        return
    columns = list(rows[0].keys())
    if path.lower().endswith(".xlsx"):
        from openpyxl import Workbook
        book = Workbook()
        sheet = book.active
        sheet.append(columns)
        for row in rows:
            sheet.append([row.get(c) for c in columns])
        book.save(path)
    else:
        with open(path, "w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=columns)
            writer.writeheader()
            writer.writerows(rows)
    print(f"\nSaved {len(rows)} rows to {path}")


def window_text(start: datetime, end: datetime) -> str:
    hours = (end - start).total_seconds() / 3600.0
    return f"{start:%Y-%m-%d %H:%M} to {end:%Y-%m-%d %H:%M} ({hours:.2f} h)"


def cmd_latency(args) -> None:
    events, start, end = load(args)
    timings = [e for e in events if e.get("event") == "trigger_timing"]
    waited = [e for e in timings if e.get("waited_behind_other")]
    used = timings if args.include_waiting else [e for e in timings if not e.get("waited_behind_other")]
    used = [e for e in used if isinstance(e.get("total_ms"), (int, float))]

    print(f"Response time, {window_text(start, end)}")
    print("Timing starts: first LiDAR scan with the person inside the zone.")
    print("Timing stops:  new picture swapped in (kiosk page) or player PLAYING (GStreamer).")
    print("Not included:  scanner capture delay (up to ~100 ms) and screen lag; see")
    print("               docs/measurement_procedure.md for the camera cross-check.\n")
    if not used:
        print("No triggers recorded in this window." + (
            f" ({len(waited)} waited behind another video; add --include-waiting.)" if waited else ""))
        return

    zones = sorted({e.get("zone_name") or e.get("zone_id") for e in used})
    for zone in zones + ["ALL ZONES"]:
        rows = used if zone == "ALL ZONES" else [e for e in used if (e.get("zone_name") or e.get("zone_id")) == zone]
        totals = [e["total_ms"] for e in rows]
        over = sum(1 for t in totals if t > LIMIT_MS)
        print(f"{zone}  (n={len(rows)})")
        print(f"  total     {describe(totals)}   over {LIMIT_MS:.0f} ms: {over}/{len(rows)}")
        for stage, label in (("detect_ms", "detect "), ("decide_ms", "decide "), ("display_ms", "display")):
            values = [e[stage] for e in rows if isinstance(e.get(stage), (int, float))]
            print(f"  {label}   {describe(values)}")
        print()
    if waited and not args.include_waiting:
        print(f"Excluded {len(waited)} trigger(s) that waited behind another video "
              "(queue time, not response time). Add --include-waiting to include them.")
    sources = {}
    for e in used:
        sources[e.get("shown_source")] = sources.get(e.get("shown_source"), 0) + 1
    print("Stop-time source:", ", ".join(f"{k}: {v}" for k, v in sources.items()))

    totals = [float(e["total_ms"]) + args.offset_ms for e in used]
    if args.list:
        print("\nEvery timed entry (match these to the slow-motion footage by time):")
        for e, total in sorted(zip(used, totals), key=lambda pair: pair[0]["_when"]):
            print(f"  {e['_when']:%H:%M:%S}  {e.get('zone_name') or e.get('zone_id')}: {total:.0f} ms")
    print_slide_text(totals, args)
    if args.chart:
        draw_chart(totals, args)

    save([{k: v for k, v in e.items() if not k.startswith("_")} for e in used], args.out)


def summarise_target(totals: list[float], args) -> dict:
    n = len(totals)
    within = sum(1 for t in totals if t <= args.limit_ms)
    over_max = sum(1 for t in totals if t > args.max_ms)
    pct = 100.0 * within / n
    return {
        "n": n, "within": within, "pct": pct, "slowest": max(totals),
        "over_max": over_max,
        "met": pct >= args.target_pct and over_max == 0,
    }


def print_slide_text(totals: list[float], args) -> None:
    r = summarise_target(totals, args)
    method = "software timing" + (f" plus {args.offset_ms:.0f} ms from the camera check" if args.offset_ms else "")
    max_s = args.max_ms / 1000.0
    none_over = "none" if r["over_max"] == 0 else str(r["over_max"])
    print("\n" + "=" * 70)
    print(f"READY FOR THE DECK  ({method})")
    print("=" * 70)
    print("Slide 9, 'Measured on the unit' column:")
    print(f"  Moves within {args.limit_ms:.0f} ms : {r['pct']:.0f}% ({r['within']} of {r['n']})")
    print(f"  Slowest move        : {r['slowest']:.0f} ms ({none_over} above {max_s:g} s)")
    print(f"  Entries timed       : {r['n']}")
    if r["met"]:
        verdict = (f"Target met: {r['within']} of {r['n']} timed entries ({r['pct']:.0f}%) started within "
                   f"{args.limit_ms:.0f} ms, and none took longer than {max_s:g} s (slowest {r['slowest']:.0f} ms).")
    else:
        reasons = []
        if r["pct"] < args.target_pct:
            reasons.append(f"{r['pct']:.0f}% started within {args.limit_ms:.0f} ms against a target of "
                           f"{args.target_pct:.0f}% ({r['within']} of {r['n']})")
        if r["over_max"]:
            reasons.append(f"{r['over_max']} took longer than {max_s:g} s (slowest {r['slowest']:.0f} ms)")
        verdict = "Target not met: " + "; ".join(reasons) + "."
    print(f"Slide 9 verdict       : {verdict}")
    print(f"Slide 16, step 1      : Measured on the unit: {r['pct']:.0f}% within {args.limit_ms:.0f} ms; "
          f"slowest {r['slowest']:.0f} ms.")
    print(f"Slide 18, headline    : End to end: {r['within']} of {r['n']} timed entries within "
          f"{args.limit_ms:.0f} ms; slowest {r['slowest']:.0f} ms.")
    if r["n"] < 60:
        print(f"Note: {r['n']} entries timed; the target plan was 60.")


def draw_chart(totals: list[float], args) -> None:
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except ImportError:
        print("\nChart not drawn: matplotlib is not installed. Install it with:\n"
              "  pip install matplotlib\nthen run the same command again.")
        return
    r = summarise_target(totals, args)
    navy, green, orange, grey = "#1F3864", "#2B6A55", "#C55A11", "#6B7280"
    fig, ax = plt.subplots(figsize=(8, 4.5), dpi=200)
    top = max(max(totals), args.limit_ms) * 1.1
    width = 50 if top <= 2000 else 100
    bins = [i * width for i in range(int(top // width) + 2)]
    ax.hist(totals, bins=bins, color=green, edgecolor="white", linewidth=0.8)
    ax.axvline(args.limit_ms, color=navy, linestyle="--", linewidth=1.6)
    ax.text(args.limit_ms, ax.get_ylim()[1] * 0.97, f"  {args.limit_ms:.0f} ms target",
            color=navy, va="top", fontsize=9, fontweight="bold")
    if r["slowest"] > args.limit_ms * 0.5:
        ax.annotate(f"slowest\n{r['slowest']:.0f} ms", xy=(r["slowest"], 0.3), xytext=(0, 28),
                    textcoords="offset points", ha="center", color=orange, fontsize=9,
                    arrowprops={"arrowstyle": "->", "color": orange})
    if args.max_ms <= top:
        ax.axvline(args.max_ms, color=orange, linestyle=":", linewidth=1.4)
        ax.text(args.max_ms, ax.get_ylim()[1] * 0.85, f"  {args.max_ms / 1000:g} s limit",
                color=orange, va="top", fontsize=9)
    ax.set_xlabel("Response time (ms): first scan inside the zone to the new picture", color=grey)
    ax.set_ylabel("Number of entries", color=grey)
    ax.set_title(f"{r['within']} of {r['n']} entries ({r['pct']:.0f}%) within {args.limit_ms:.0f} ms",
                 loc="left", color=navy, fontsize=13, fontweight="bold")
    ax.yaxis.get_major_locator().set_params(integer=True)
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    ax.tick_params(colors=grey)
    fig.tight_layout()
    fig.savefig(args.chart)
    plt.close(fig)
    print(f"\nChart saved: {args.chart}")


def cmd_false_triggers(args) -> None:
    events, start, end = load(args)
    hours = (end - start).total_seconds() / 3600.0
    visits = [e for e in events if e.get("event") == "zone_visit"]
    print(f"False triggers, {window_text(start, end)}")
    print("Every zone entry in a window when the area was empty counts as false.\n")
    by_zone: dict[str, int] = {}
    for e in visits:
        name = e.get("zone_name") or e.get("zone_id")
        by_zone[name] = by_zone.get(name, 0) + 1
    for name, count in sorted(by_zone.items()):
        print(f"  {name}: {count}")
    rate = len(visits) / hours if hours else 0.0
    print(f"\nTotal: {len(visits)} false trigger(s) = {rate:.2f} per hour")
    if not visits:
        # Rule of three: with 0 events in T hours, the 95% upper bound is 3/T.
        print(f"With none observed, the 95% upper bound on the rate is {3 / hours:.2f} per hour "
              f"(rule of three over {hours:.1f} h).")
    save([{"time": e.get("time"), "zone": e.get("zone_name") or e.get("zone_id")} for e in visits], args.out)


def cmd_walkthroughs(args) -> None:
    events, start, end = load(args)
    visits = [e for e in events if e.get("event") == "zone_visit"]
    by_zone: dict[str, int] = {}
    for e in visits:
        name = e.get("zone_name") or e.get("zone_id")
        by_zone[name] = by_zone.get(name, 0) + 1
    print(f"Walk-through detection, {window_text(start, end)}")
    print(f"Expected walk-throughs per zone: {args.expected}\n")
    rows = []
    for name in sorted(by_zone) or ["(no zone entries)"]:
        seen = by_zone.get(name, 0)
        rate = 100.0 * min(seen, args.expected) / args.expected
        note = "  (more entries than walk-throughs: check for repeats or stray visitors)" if seen > args.expected else ""
        print(f"  {name}: {seen}/{args.expected} detected = {rate:.0f}%{note}")
        rows.append({"zone": name, "detected": seen, "expected": args.expected})
    save(rows, args.out)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    for name, func, text in (
        ("latency", cmd_latency, "response time per zone (7.1.1)"),
        ("false-triggers", cmd_false_triggers, "zone entries during an empty-room period (FR6)"),
        ("walkthroughs", cmd_walkthroughs, "detection rate for a known number of walk-throughs"),
    ):
        p = sub.add_parser(name, help=text)
        p.add_argument("--from", dest="start", help='start, e.g. "2026-12-10 14:00" (default: today 00:00)')
        p.add_argument("--to", dest="end", help="end (default: midnight tonight)")
        p.add_argument("--dir", help="visitor log folder (default: data/recordings)")
        p.add_argument("--out", help="save the rows as .xlsx or .csv")
        p.set_defaults(func=func)
        if name == "latency":
            p.add_argument("--include-waiting", action="store_true",
                           help="include triggers that waited behind another video")
            p.add_argument("--chart", help="save a chart of the response times (PNG) for slide 9")
            p.add_argument("--list", action="store_true",
                           help="list every entry with its time, to match against camera footage")
            p.add_argument("--offset-ms", type=float, default=0.0,
                           help="add this many ms to every entry (the extra delay found by the camera check)")
            p.add_argument("--limit-ms", type=float, default=LIMIT_MS, help="response limit (default 500)")
            p.add_argument("--target-pct", type=float, default=90.0,
                           help="share of entries that must be within the limit (default 90)")
            p.add_argument("--max-ms", type=float, default=1500.0,
                           help="no entry may exceed this (default 1500)")
        if name == "walkthroughs":
            p.add_argument("--expected", type=int, required=True,
                           help="how many walk-throughs were made through each zone")
    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
