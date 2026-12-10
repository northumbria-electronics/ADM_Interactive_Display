"""
ADM display monitoring routes.

Provides a dedicated display page and read-only status API.
The browser preview is served from the existing /api/media/{filename}
endpoint and does not control the ADM playback queue.
"""

from pathlib import Path
from datetime import datetime, timedelta
import json
import logging
import copy
import time

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse
from fastapi.templating import Jinja2Templates

from config import settings
from dashboard.runtime import runtime_manager
from video.display_manager import display_manager
from video.browser_output import browser_output
from advertising.scheduler import ScheduledAdScheduler
from dashboard.routes import get_zone_manager

logger = logging.getLogger("ADM.Dashboard.Display")

router = APIRouter(tags=["Display Monitor"])

# next_run is searched minute-by-minute over up to a week; cache it so the
# 1.5 s Display Monitor poll does not repeat that search every time.
_NEXT_RUN_CACHE: dict[str, tuple[float, str | None]] = {}
_NEXT_RUN_TTL_S = 30.0


def _advertisement_summary(ad: dict, ad_id: str) -> dict:
    return {
        "id": ad_id,
        "name": str(ad.get("name") or ad.get("media_filename") or "Scheduled advertisement"),
        "media_filename": str(ad.get("media_filename") or ""),
        "schedule_mode": str(ad.get("schedule_mode") or ""),
        "interval_minutes": ad.get("interval_minutes"),
        "start_time": ad.get("start_time"),
        "end_time": ad.get("end_time"),
        "weekdays": ad.get("weekdays") or [],
        "times": ad.get("times") or [],
    }


def _load_fired(site_dir: Path) -> set:
    try:
        data = json.loads((site_dir / "advertisement_runtime.json").read_text(encoding="utf-8"))
        return set(data.get("fired_occurrences", []))
    except (OSError, json.JSONDecodeError, AttributeError):
        return set()


def _next_run(site_dir: Path, ad: dict) -> str | None:
    key = f"{site_dir}|{json.dumps(ad, sort_keys=True, default=str)}"
    now_mono = time.monotonic()
    cached = _NEXT_RUN_CACHE.get(key)
    if cached and now_mono - cached[0] < _NEXT_RUN_TTL_S:
        # Never serve a cached time that has already passed.
        if cached[1] is None or datetime.fromisoformat(cached[1]) > datetime.now().astimezone():
            return cached[1]
    fired = _load_fired(site_dir)
    result = None
    cursor = datetime.now().astimezone().replace(second=0, microsecond=0) + timedelta(minutes=1)
    for _ in range(7 * 24 * 60):
        occurrence = ScheduledAdScheduler._due_occurrence(ad, cursor)
        if occurrence and occurrence not in fired:
            result = cursor.isoformat()
            break
        cursor += timedelta(minutes=1)
    if len(_NEXT_RUN_CACHE) > 64:
        _NEXT_RUN_CACHE.clear()
    _NEXT_RUN_CACHE[key] = (now_mono, result)
    return result


@router.get("/api/display/calibration")
def get_calibration_status():
    """Return the active site's saved-scene calibration status."""
    with runtime_manager._lock:
        application = runtime_manager.application
    if application is None or not application.running:
        return {"available": False, "status": "runtime_stopped", "message": "Start ADM to inspect live calibration."}
    return {"available": True, **application.scene_calibration.get_status()}


@router.post("/api/display/calibration/initial/start")
def start_initial_room_calibration():
    """Explicitly begin the site's initial empty-room LiDAR capture."""
    with runtime_manager._lock:
        application = runtime_manager.application
    if application is None or not application.running:
        raise HTTPException(status_code=409, detail="Start ADM before calibrating the site.")
    try:
        result = application.scene_calibration.start_initial_calibration()
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {"success": True, **result}


@router.post("/api/display/calibration/realign")
def realign_site_sensor():
    """Align the current sensor pose against the existing permanent room map."""
    with runtime_manager._lock:
        application = runtime_manager.application
    if application is None or not application.running:
        raise HTTPException(status_code=409, detail="Start ADM before realigning the sensor.")
    try:
        result = application.scene_calibration.request_calibration("realign")
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {"success": True, **result}


@router.post("/api/display/calibration/replace")
def replace_room_map():
    """Set the site's saved room map aside so it can be recalibrated (FR7).

    Used when the sensor has been moved for good. The old map is kept beside
    the new one, and zones are not changed.
    """
    with runtime_manager._lock:
        application = runtime_manager.application
    if application is None or not application.running:
        raise HTTPException(status_code=409, detail="Start ADM before replacing the room map.")
    result = application.scene_calibration.replace_map()
    return {"success": True, **result}


@router.post("/api/display/calibration/start")
def start_site_calibration():
    """Backward-compatible alias for sensor realignment."""
    return realign_site_sensor()


@router.get("/api/display/calibration/map")
def get_calibration_map():
    """Serve the SVG preview generated from the site's saved XY reference map."""
    with runtime_manager._lock:
        application = runtime_manager.application
    if application is None:
        raise HTTPException(status_code=409, detail="Start ADM to access the site calibration map.")

    calibration = application.scene_calibration
    map_path = Path(calibration.map_image_path).resolve()
    sites_root = Path(settings.SITES_DIR).resolve()
    try:
        map_path.relative_to(sites_root)
    except ValueError as exc:
        raise HTTPException(status_code=403, detail="Invalid calibration map path.") from exc

    if not map_path.is_file():
        raise HTTPException(status_code=404, detail="No saved room map preview exists yet.")

    return FileResponse(
        path=str(map_path),
        media_type="image/svg+xml",
        filename=map_path.name,
        headers={"Cache-Control": "no-store"},
    )
templates = Jinja2Templates(
    directory=str(settings.BASE_DIR / "dashboard" / "templates")
)


@router.get("/display", include_in_schema=False)
async def display_page(request: Request):
    return templates.TemplateResponse(
        request=request,
        name="display.html",
        context={"active_page": "display"},
    )


@router.get("/api/display/status")
def get_display_status():
    """Return HDMI, ADM playback and browser-preview information."""
    display = display_manager.get_status()

    with runtime_manager._lock:
        application = runtime_manager.application

    if application is None or not application.running:
        return {
            **display,
            "runtime_running": False,
            "playing": False,
            "video_filename": None,
            "video_url": None,
            "zone_id": None,
            "track_id": None,
            "playback_status": "stopped",
            "preview_available": False,
        }

    try:
        status = application.get_status()
        active = status.get("active_request") or {}
        video_state = status.get("video") or {}
        playback = status.get("playback") or {}
        browser_request = (browser_output.state() or {}).get("request") or {}

        # A browser hand-off in "ready" state is not confirmed playback.
        # Only the controller's active request (confirmed by the browser
        # started event) or the local video player can report Playing.
        controller_active = playback.get("active_request") or {}
        playing = bool(
            (controller_active and controller_active.get("status") == "playing")
            or video_state.get("playing")
        )
        request_for_display = browser_request or active or controller_active
        request_status = (
            "playing" if playing
            else "queued" if request_for_display or playback.get("pending_request_count", 0)
            else "idle"
        )

        # In browser output mode ADM Core hands the request to BrowserOutput.
        # Use that existing hand-off for the installer preview; do not create
        # a second playback queue or alter the public display player.
        raw_path = (
            browser_request.get("video_path")
            or active.get("video_path")
            or video_state.get("prepared_video_path")
        )

        filename = None
        media_url = None
        preview_available = False

        if raw_path:
            candidate = Path(str(raw_path)).expanduser().resolve()
            media_root = Path(settings.VIDEO_DIR).resolve()
            try:
                candidate.relative_to(media_root)
                is_supported = candidate.suffix.lower() == ".mp4"
                if candidate.is_file() and is_supported:
                    filename = candidate.name
                    media_url = f"/api/media/{candidate.name}"
                    preview_available = True
            except ValueError:
                logger.warning(
                    "Refusing browser preview outside media directory: %s",
                    candidate,
                )

        zone_id = (
            request_for_display.get("zone_id")
            or active.get("zone_id")
            or browser_request.get("zone_id")
        )
        is_scheduled = bool(
            isinstance(zone_id, str) and zone_id.startswith("scheduled_ad:")
        )
        track_id = None if is_scheduled else request_for_display.get("track_id")
        advertisement = None
        next_run = None
        if is_scheduled:
            ad_id = zone_id.split(":", 1)[1]
            site_id = getattr(application.zone_manager, "current_site_id", None)
            if site_id:
                site_dir = (Path(settings.SITES_DIR) / str(site_id)).resolve()
                sites_root = Path(settings.SITES_DIR).resolve()
                try:
                    site_dir.relative_to(sites_root)
                    config_data = json.loads((site_dir / "advertisements.json").read_text(encoding="utf-8"))
                    ads = config_data.get("advertisements", [])
                    ad = next((item for item in ads if str(item.get("id")) == ad_id), None)
                    if ad:
                        advertisement = _advertisement_summary(ad, ad_id)
                        next_run = _next_run(site_dir, ad)
                        advertisement["next_run"] = next_run
                except (ValueError, OSError, json.JSONDecodeError, TypeError):
                    logger.exception("Unable to load scheduled advertisement details.")

        # Keep the Ad Preview useful while idle: show the first enabled
        # schedule for the selected site if no scheduled item is active.
        if advertisement is None:
            try:
                site_id = getattr(application.zone_manager, "current_site_id", None)
                if site_id:
                    site_dir = (Path(settings.SITES_DIR) / str(site_id)).resolve()
                    site_dir.relative_to(Path(settings.SITES_DIR).resolve())
                    config_data = json.loads((site_dir / "advertisements.json").read_text(encoding="utf-8"))
                    ads = config_data.get("advertisements", [])
                    ad = next((item for item in ads if isinstance(item, dict) and item.get("enabled", True)), None)
                    if ad:
                        advertisement = _advertisement_summary(ad, str(ad.get("id", "")))
                        next_run = _next_run(site_dir, ad)
                        advertisement["next_run"] = next_run
            except (ValueError, OSError, json.JSONDecodeError, TypeError):
                logger.debug("No enabled scheduled advertisement available for preview.")

        return {
            **display,
            "runtime_running": True,
            "playing": playing,
            "video_filename": filename,
            "video_url": media_url,
            "zone_id": zone_id,
            "track_id": track_id,
            "event_type": "scheduled_ad" if is_scheduled else ("visitor_triggered" if request_for_display else None),
            "advertisement": advertisement,
            "playback_status": request_status,
            "preview_available": preview_available,
            "active_request": request_for_display or None,
            "browser_output": {
                "available": True,
                "request_active": bool(browser_request),
                "status": "playing" if playing and browser_request else browser_request.get("status"),
            },
            "playback": playback,
            "video": video_state,
        }

    except Exception as exc:
        logger.exception("Unable to read ADM display status.")
        raise HTTPException(
            status_code=500,
            detail="Unable to read ADM display status.",
        ) from exc

@router.get("/api/runtime/diagnostics")
def get_runtime_diagnostics():
    """Return LiDAR processing and calibration diagnostics."""

    with runtime_manager._lock:
        application = runtime_manager.application

    if application is None or not application.running:
        return {"runtime_running": False}

    with application._lock:
        status = application.get_status()

        return {
            "runtime_running": status["running"],
            "lidar": status["lidar"],
            "detection": status["detection"],
            "last_scan": {
                "point_count": (
                    (application.last_scan_result or {}).get("point_count")
                ),
                "cluster_count": (
                    (application.last_scan_result or {}).get("cluster_count")
                ),
                "object_count": (
                    (application.last_scan_result or {}).get("object_count")
                ),
                "person_candidate_count": (
                    (application.last_scan_result or {}).get("person_candidate_count")
                ),
                "person_candidates": [
                    {
                        "cluster_id": item.get("cluster_id"),
                        "width_m": item.get("width_m"),
                        "depth_m": item.get("depth_m"),
                        "point_count": item.get("point_count"),
                        "confidence": item.get("person_confidence"),
                        "position": item.get("position"),
                    }
                    for item in (application.last_scan_result or {}).get("objects", [])
                    if item.get("is_person_candidate", False)
                ],
            },
            "calibration": status["calibration"],
        }


@router.get("/api/display/scene")
def get_display_scene():
    """Return current site zones and real visitor tracks for installer views."""
    with runtime_manager._lock:
        application = runtime_manager.application

    if application is not None and application.running:
        # ADMApplication protects scan processing with its own re-entrant lock.
        with application._lock:
            zone_manager = application.zone_manager
            raw_tracks = copy.deepcopy(application.latest_tracks)
            occupancy = application.zone_monitor.get_status()
            active_request = (
                application.playback_controller.get_active_request() or {}
            )
            browser_request = (browser_output.state() or {}).get("request") or {}

            tracks = []
            for track in raw_tracks:
                track_id = track.get("track_id")
                position = track.get("position") or {}
                if not isinstance(position, dict):
                    continue
                try:
                    x, y = float(position["x"]), float(position["y"])
                except (KeyError, TypeError, ValueError):
                    continue
                zone_ids = (
                    application.zone_monitor.get_track_zones(track_id)
                    if track_id is not None else []
                )
                tracks.append({
                    "track_id": track_id,
                    "position": {"x": x, "y": y},
                    "velocity": copy.deepcopy(track.get("velocity") or {}),
                    "speed_mps": float(track.get("speed_mps") or 0.0),
                    "is_moving": bool(track.get("is_moving", False)),
                    "age_scans": int(track.get("age_scans") or 0),
                    "zone_ids": zone_ids,
                })

            site_info = zone_manager.get_site_information()
            zones = zone_manager.get_all_zones()
            runtime_running = True
    else:
        zone_manager = get_zone_manager()
        site_info = zone_manager.get_site_information()
        zones = zone_manager.get_all_zones()
        tracks = []
        occupancy = {
            "zone_occupancy": {},
            "tracked_object_count": 0,
            "occupied_zone_count": 0,
            "entry_event_count": 0,
            "exit_event_count": 0,
        }
        active_request = {}
        browser_request = {}
        runtime_running = False

    safe_zones = []
    for zone in zones:
        safe_zones.append({
            "id": str(zone.get("id", "")),
            "name": str(zone.get("name", zone.get("id", "Zone"))),
            "enabled": bool(zone.get("enabled", True)),
            "color": str(zone.get("color", "#35c994")),
            "buffer_distance_m": float(zone.get("buffer_distance_m") or 0.0),
            "points": zone.get("points") or [],
            "media": zone.get("media"),
            "priority": zone.get("priority", zone.get("playback_priority", 1)),
        })

    return {
        "available": runtime_running,
        "runtime_running": runtime_running,
        "site": site_info,
        "site_id": getattr(zone_manager, "site_id", None),
        "coordinate_frame": getattr(zone_manager, "coordinate_frame", "laser"),
        "zones": safe_zones,
        "tracks": tracks,
        "zone_occupancy": occupancy.get("zone_occupancy", {}),
        "tracking_summary": {
            "tracked_object_count": occupancy.get("tracked_object_count", len(tracks)),
            "occupied_zone_count": occupancy.get("occupied_zone_count", 0),
            "entry_event_count": occupancy.get("entry_event_count", 0),
            "exit_event_count": occupancy.get("exit_event_count", 0),
        },
        "active_playback": {
            "zone_id": active_request.get("zone_id") or browser_request.get("zone_id"),
            "track_id": active_request.get("track_id", browser_request.get("track_id")),
            "video_filename": (
                Path(str(browser_request.get("video_path"))).name
                if browser_request.get("video_path")
                else Path(str(active_request.get("video_path"))).name
                if active_request.get("video_path") else None
            ),
            "status": active_request.get("status") or browser_request.get("status"),
        } if (active_request or browser_request) else None,
    }
