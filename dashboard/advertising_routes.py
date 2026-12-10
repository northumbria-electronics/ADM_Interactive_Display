"""Dashboard page and API for site-specific scheduled advertisements."""
from __future__ import annotations

import logging

from fastapi import APIRouter, HTTPException, Request
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel, Field

from config import settings
from dashboard.routes import router as dashboard_router
from advertising.schedule_store import (
    delete_advertisement,
    list_advertisements,
    save_advertisement,
)

logger = logging.getLogger("ADM.Dashboard.Advertisements")
router = APIRouter(tags=["Scheduled Advertisements"])
templates = Jinja2Templates(directory=str(settings.BASE_DIR / "dashboard" / "templates"))


def _selected_site_id() -> str:
    # dashboard.routes maintains the selected site in this router attribute.
    site_id = getattr(dashboard_router, "current_site_id", None)
    if not site_id:
        raise HTTPException(
            status_code=409,
            detail="No installation site is selected. Select a site in Setup first.",
        )
    return site_id


class AdvertisementInput(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    media_filename: str = Field(min_length=1, max_length=180)
    enabled: bool = True
    schedule_mode: str
    weekdays: list[str] = Field(min_length=1)
    start_time: str
    end_time: str
    interval_minutes: int | None = None
    times: list[str] = Field(default_factory=list)
    start_date: str | None = None
    end_date: str | None = None
    image_duration_seconds: int = Field(default=30, ge=1, le=3600)
    priority: int = Field(default=100, ge=1, le=1000)


@router.get("/advertisements", include_in_schema=False)
async def advertisements_page(request: Request):
    site_id = _selected_site_id()
    return templates.TemplateResponse(
        request=request,
        name="advertisements.html",
        context={"active_page": "advertisements", "site_id": site_id},
    )


@router.get("/api/advertisements")
async def get_advertisements():
    site_id = _selected_site_id()
    try:
        return {
            "site_id": site_id,
            "advertisements": list_advertisements(site_id),
        }
    except (ValueError, RuntimeError) as exc:
        logger.exception("Unable to load advertisement schedules.")
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.post("/api/advertisements")
async def create_advertisement(payload: AdvertisementInput):
    site_id = _selected_site_id()
    try:
        record = save_advertisement(site_id, payload.model_dump())
        return {"message": "Advertisement schedule saved.", "advertisement": record}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RuntimeError as exc:
        logger.exception("Unable to save advertisement schedule.")
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.put("/api/advertisements/{advertisement_id}")
async def update_advertisement(advertisement_id: str, payload: AdvertisementInput):
    site_id = _selected_site_id()
    try:
        record = save_advertisement(
            site_id,
            payload.model_dump(),
            advertisement_id=advertisement_id,
        )
        return {"message": "Advertisement schedule updated.", "advertisement": record}
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RuntimeError as exc:
        logger.exception("Unable to update advertisement schedule.")
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.delete("/api/advertisements/{advertisement_id}")
async def remove_advertisement(advertisement_id: str):
    site_id = _selected_site_id()
    try:
        delete_advertisement(site_id, advertisement_id)
        return {"message": "Advertisement schedule deleted."}
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (ValueError, RuntimeError) as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc