"""
ADM Interactive Display
Dashboard routes: idle screen and visitor activity.
"""

from __future__ import annotations

import logging
from datetime import date, datetime
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response
from pydantic import BaseModel

from dashboard.routes import get_zone_manager, render_dashboard_page
from recording.visitor_log import VisitorLog

logger = logging.getLogger("ADM.Dashboard.SiteSettings")

router = APIRouter()


class SiteSettingsUpdate(BaseModel):
    # Omit to leave unchanged; null clears the idle screen.
    idle_media: dict[str, Any] | None = None
    clear_idle_media: bool = False


@router.get("/idle-screen", include_in_schema=False)
async def idle_screen_page(request: Request):
    return render_dashboard_page(request, "idle_screen")


@router.get("/api/site-settings")
def get_site_settings():
    manager = get_zone_manager()
    data = manager.get_site_settings()
    data["site_id"] = manager.site_id
    data["server_time"] = datetime.now().astimezone().isoformat(timespec="minutes")
    return data


@router.put("/api/site-settings")
def update_site_settings(update: SiteSettingsUpdate):
    manager = get_zone_manager()
    idle: Any = "unchanged"
    if update.clear_idle_media:
        idle = None
    elif update.idle_media is not None:
        idle = update.idle_media
    try:
        manager.update_site_settings(idle_media=idle)
    except (ValueError, RuntimeError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return get_site_settings()


@router.get("/api/visitors/summary")
def visitor_summary(day: str | None = None):
    try:
        chosen = date.fromisoformat(day) if day else datetime.now().date()
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Use a date like 2026-12-09.") from exc
    summary = VisitorLog().summary_for(chosen)
    summary["day"] = chosen.isoformat()
    return summary


@router.get("/api/visitors/export")
def visitor_export(days: int = 30):
    days = max(1, min(int(days), 366))
    try:
        content = VisitorLog().export_xlsx(days=days)
    except Exception as exc:
        logger.exception("Visitor export failed.")
        raise HTTPException(status_code=500, detail="Could not build the visitor report.") from exc
    name = f"visitor_activity_{datetime.now().date().isoformat()}_{days}d.xlsx"
    return Response(
        content=content,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{name}"'},
    )
