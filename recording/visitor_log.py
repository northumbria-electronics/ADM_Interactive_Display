"""
ADM Interactive Display
Visitor activity log.

Records visitor-level events only (zone visits, plays, opening/closing) as one
JSON line per event in a file per day: data/recordings/visits_YYYY-MM-DD.jsonl.
Writes happen only when something happens, so the SD card is not written to
continuously. Files older than VISITOR_LOG_RETENTION_DAYS are deleted.
"""

from __future__ import annotations

import io
import json
import logging
import threading
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from config import settings

logger = logging.getLogger("ADM.Recording.VisitorLog")

PREFIX = "visits_"


class VisitorLog:
    def __init__(self, directory: str | Path | None = None, site_id: str = "") -> None:
        self.directory = Path(directory or settings.RECORDING_DIR)
        self.site_id = site_id
        self.retention_days = int(getattr(settings, "VISITOR_LOG_RETENTION_DAYS", 90))
        self._lock = threading.Lock()
        self._last_prune_day: date | None = None
        self._failed = False
        try:
            self.directory.mkdir(parents=True, exist_ok=True)
        except OSError:
            logger.exception("Visitor log folder unavailable: %s", self.directory)
            self._failed = True

    def _file_for(self, day: date) -> Path:
        return self.directory / f"{PREFIX}{day.isoformat()}.jsonl"

    def record(self, event: str, **details: Any) -> None:
        """Append one event. Never raises: logging must not stop the display."""
        if self._failed:
            return
        now = datetime.now().astimezone()
        line = {"time": now.isoformat(timespec="seconds"), "event": event, "site_id": self.site_id}
        line.update({k: v for k, v in details.items() if v is not None})
        try:
            with self._lock:
                with self._file_for(now.date()).open("a", encoding="utf-8") as handle:
                    handle.write(json.dumps(line, default=str) + "\n")
                if self._last_prune_day != now.date():
                    self._last_prune_day = now.date()
                    self._prune(now.date())
        except OSError:
            logger.exception("Could not write visitor log.")

    def _prune(self, today: date) -> None:
        cutoff = today - timedelta(days=self.retention_days)
        for path in self.directory.glob(f"{PREFIX}*.jsonl"):
            try:
                if date.fromisoformat(path.stem[len(PREFIX):]) < cutoff:
                    path.unlink()
            except (ValueError, OSError):
                continue

    def read(self, start: date, end: date) -> list[dict[str, Any]]:
        events: list[dict[str, Any]] = []
        day = start
        while day <= end:
            path = self._file_for(day)
            if path.is_file():
                with path.open(encoding="utf-8") as handle:
                    for raw in handle:
                        try:
                            events.append(json.loads(raw))
                        except json.JSONDecodeError:
                            continue
            day += timedelta(days=1)
        return events

    @staticmethod
    def summarise(events: list[dict[str, Any]]) -> dict[str, Any]:
        visits: Counter = Counter()
        dwell: dict[str, list[float]] = defaultdict(list)
        plays: Counter = Counter()
        for e in events:
            kind = e.get("event")
            if kind == "zone_visit":
                visits[e.get("zone_name") or e.get("zone_id")] += 1
            elif kind == "zone_leave" and isinstance(e.get("dwell_s"), (int, float)):
                dwell[e.get("zone_name") or e.get("zone_id")].append(float(e["dwell_s"]))
            elif kind == "play_completed" and e.get("source") != "idle":
                plays[e.get("media") or "unknown"] += 1
        zones = sorted(set(visits) | set(dwell))
        return {
            "total_visits": sum(visits.values()),
            "zones": [
                {
                    "zone": zone,
                    "visits": visits.get(zone, 0),
                    "average_stay_s": round(sum(dwell[zone]) / len(dwell[zone]), 1) if dwell[zone] else None,
                }
                for zone in zones
            ],
            "plays": [{"media": m, "count": c} for m, c in plays.most_common()],
        }

    def summary_for(self, day: date | None = None) -> dict[str, Any]:
        day = day or datetime.now().date()
        return self.summarise(self.read(day, day))

    def export_xlsx(self, days: int = 30) -> bytes:
        """Excel workbook of the last `days` days: daily summary + all events."""
        from openpyxl import Workbook

        end = datetime.now().date()
        start = end - timedelta(days=max(1, days) - 1)
        events = self.read(start, end)

        book = Workbook()
        daily = book.active
        daily.title = "Daily summary"
        daily.append(["Date", "Zone", "Visits", "Average stay (s)"])
        by_day: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for e in events:
            by_day[str(e.get("time", ""))[:10]].append(e)
        for day_key in sorted(by_day):
            for row in self.summarise(by_day[day_key])["zones"]:
                daily.append([day_key, row["zone"], row["visits"], row["average_stay_s"]])

        plays = book.create_sheet("Plays")
        plays.append(["Date", "Media", "Times played to the end"])
        for day_key in sorted(by_day):
            for row in self.summarise(by_day[day_key])["plays"]:
                plays.append([day_key, row["media"], row["count"]])

        log = book.create_sheet("All events")
        columns = ["time", "event", "zone_name", "zone_id", "dwell_s", "media", "source", "reason"]
        log.append([c.replace("_", " ").capitalize() for c in columns])
        for e in events:
            log.append([e.get(c) for c in columns])

        for sheet in book.worksheets:
            for column in sheet.columns:
                width = max(len(str(cell.value or "")) for cell in column)
                sheet.column_dimensions[column[0].column_letter].width = min(40, max(10, width + 2))

        buffer = io.BytesIO()
        book.save(buffer)
        return buffer.getvalue()
