"""Public browser display and playback-event API."""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates

from config import settings
from video.browser_output import browser_output

router = APIRouter(tags=["Public Display"])
templates = Jinja2Templates(directory=str(settings.BASE_DIR / "dashboard" / "templates"))


@router.get("/public-display", response_class=HTMLResponse, include_in_schema=False)
async def public_display(request: Request):
    return templates.TemplateResponse(
        request=request,
        name="public_display.html",
        context={},
    )


@router.get("/api/public-display/state")
async def public_display_state():
    return browser_output.display_poll()


@router.post("/api/public-display/event")
async def public_display_event(request: Request):
    try:
        payload = await request.json()
    except Exception as exc:
        raise HTTPException(status_code=400, detail="Invalid JSON") from exc

    token = str(payload.get("token", ""))
    event = str(payload.get("event", ""))
    detail = str(payload.get("detail", ""))

    if not token or not browser_output.submit_event(token, event, detail):
        raise HTTPException(status_code=409, detail="Stale or invalid playback event")

    return {"accepted": True}
