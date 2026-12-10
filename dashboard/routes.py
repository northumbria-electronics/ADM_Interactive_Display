
"""
ADM Interactive Display
Dashboard API Routes

Provides the local installer and engineering API.

Supports:
- Site listing, creation and selection
- Site-specific polygon zone management
- Zone buffer configuration
- System health and status
- Actual ADM runtime start and stop
- LiDAR health reporting
"""

import copy
import json
import logging
import shutil
import threading

from fastapi import (
    APIRouter,
    Request,
    HTTPException,
)
from pydantic import BaseModel, Field
from fastapi.templating import Jinja2Templates
from starlette.concurrency import run_in_threadpool

from config import settings
from zones.zone_manager import ZoneManager
from dashboard.runtime import runtime_manager


logger = logging.getLogger("ADM.Dashboard.Routes")

router = APIRouter()

_state_lock = threading.RLock()

# Dashboard configuration state. Persist the selected site so power recovery
# starts the same installation rather than silently reverting to DEFAULT_SITE_ID.
_SELECTED_SITE_FILE = settings.CONFIG_DIR / "selected_site.json"
def _load_selected_site_id():
    """Selected site, falling back to its last good copy if damaged (FR14)."""
    good_copy = _SELECTED_SITE_FILE.with_name(_SELECTED_SITE_FILE.name + ".good")
    for index, path in enumerate((_SELECTED_SITE_FILE, good_copy)):
        try:
            saved = json.loads(path.read_text(encoding="utf-8"))
            site_id = str(saved.get("site_id", "")).strip()
            if site_id and (settings.SITES_DIR / site_id / settings.SITE_CONFIG_FILENAME).is_file():
                if index == 0:
                    try:
                        if not good_copy.is_file() or good_copy.read_bytes() != path.read_bytes():
                            good_copy.write_bytes(path.read_bytes())
                    except OSError:
                        pass
                else:
                    logging.getLogger("ADM.Dashboard").error(
                        "selected_site.json was damaged; using the last good selection '%s'.", site_id
                    )
                return site_id
        except (OSError, ValueError, TypeError, AttributeError, json.JSONDecodeError):
            continue
    return settings.DEFAULT_SITE_ID

router.current_site_id = _load_selected_site_id()
router.zone_manager = None


# ============================================================
# HTML TEMPLATE CONFIGURATION AND PAGE ROUTES
# ============================================================

templates = Jinja2Templates(
    directory=str(settings.BASE_DIR / "dashboard" / "templates")
)


def render_dashboard_page(request: Request, page: str):
    """Render a dashboard page."""

    return templates.TemplateResponse(
        request=request,
        name=f"{page}.html",
        context={"active_page": page},
    )


@router.get("/setup", include_in_schema=False)
async def setup_page(request: Request):
    return render_dashboard_page(request, "setup")


@router.get("/lidar", include_in_schema=False)
async def lidar_page(request: Request):
    return render_dashboard_page(request, "lidar")


@router.get("/zones", include_in_schema=False)
async def zones_page(request: Request):
    return render_dashboard_page(request, "zones")


@router.get("/videos", include_in_schema=False)
async def videos_page(request: Request):
    return templates.TemplateResponse(
        request=request,
        name="media_manager.html",
        context={"active_page": "videos"},
    )


@router.get("/operation", include_in_schema=False)
async def operation_page(request: Request):
    return render_dashboard_page(request, "operation")


# ============================================================
# REQUEST MODELS
# ============================================================

class SiteSelectionRequest(BaseModel):
    site_id: str


class SiteCreationRequest(BaseModel):
    site_id: str
    site_name: str
    description: str = ""
    coordinate_frame: str = "laser"

    default_buffer_distance_m: float = Field(
        default=settings.DEFAULT_BUFFER_DISTANCE_M,
        ge=settings.MIN_BUFFER_DISTANCE_M,
        le=settings.MAX_BUFFER_DISTANCE_M,
    )


class ZoneCreationRequest(BaseModel):
    id: int | None = Field(default=None, ge=1)
    name: str
    enabled: bool = True
    color: str = "blue"

    buffer_distance_m: float | None = Field(
        default=None,
        ge=settings.MIN_BUFFER_DISTANCE_M,
        le=settings.MAX_BUFFER_DISTANCE_M,
    )

    # One media assignment per zone. Example:
    # {"filename": "stationary.jpeg", "type": "image"}
    # Use null when no media is assigned.
    media: dict[str, str] | None = None

    playback_priority: int = Field(default=1, ge=1)
    points: list[list[float]]


class ZoneUpdateRequest(BaseModel):
    name: str | None = None
    enabled: bool | None = None
    color: str | None = None

    buffer_distance_m: float | None = Field(
        default=None,
        ge=settings.MIN_BUFFER_DISTANCE_M,
        le=settings.MAX_BUFFER_DISTANCE_M,
    )

    # Omit media to keep the current assignment; send null to clear it.
    media: dict[str, str] | None = None

    playback_priority: int | None = Field(
        default=None,
        ge=1,
    )

    points: list[list[float]] | None = None

class BufferDistanceRequest(BaseModel):
    buffer_distance_m: float = Field(
        ge=settings.MIN_BUFFER_DISTANCE_M,
        le=settings.MAX_BUFFER_DISTANCE_M,
    )


# ============================================================
# SITE MANAGER
# ============================================================

def get_zone_manager() -> ZoneManager:
    """Return the manager for the currently selected site."""

    with _state_lock:
        manager = router.zone_manager
        site_id = router.current_site_id

        if manager is not None and manager.site_id == site_id:
            return manager

        try:
            manager = ZoneManager(site_id=site_id)
            router.zone_manager = manager

            return manager

        except Exception as exc:
            logger.exception("Unable to load selected site.")

            raise HTTPException(
                status_code=500,
                detail="Unable to load selected site configuration.",
            ) from exc


def _validate_site_name(site_name: str) -> str:
    """Validate a site display name."""

    if not isinstance(site_name, str) or not site_name.strip():
        raise HTTPException(
            status_code=400,
            detail="Site name cannot be empty.",
        )

    return site_name.strip()


# ============================================================
# HEALTH AND STATUS
# ============================================================

@router.get("/api/health")
async def health_check():
    """Return dashboard API health."""

    return {
        "status": "healthy",
        "application": settings.APPLICATION_NAME,
        "version": settings.APPLICATION_VERSION,
    }


@router.get("/api/status")
async def get_status():
    """Return dashboard, selected-site and actual runtime status."""

    manager = get_zone_manager()
    runtime_running = runtime_manager.is_running()

    return {
        "application": settings.APPLICATION_NAME,
        "running": runtime_running,
        "control_requested_running": runtime_running,
        "runtime_connected": runtime_running,
        "selected_site": manager.get_site_information(),
        "zone_count": manager.get_zone_count(),
        "dashboard": {
            "host": settings.DASHBOARD_HOST,
            "port": settings.DASHBOARD_PORT,
        },
    }


@router.get("/api/lidar/scan")
async def get_lidar_scan():
    """Return the latest LiDAR scan when the ADM runtime is active."""

    try:
        snapshot = await run_in_threadpool(
            runtime_manager.get_lidar_snapshot
        )

        if snapshot is None:
            return {
                "available": False,
                "running": runtime_manager.is_running(),
                "message": "No LiDAR scan is currently available.",
            }

        return {
            "available": True,
            **snapshot,
        }

    except Exception as exc:
        logger.exception("Unable to retrieve the latest LiDAR scan.")

        raise HTTPException(
            status_code=500,
            detail="Unable to retrieve the latest LiDAR scan.",
        ) from exc


@router.get("/api/lidar/health")
async def get_lidar_health():
    """
    Return LiDAR USB, serial, SDK bridge and scan health.

    This check is separate from the frequently polled status API and
    does not start the LiDAR motor or scanning.
    """

    try:
        return await run_in_threadpool(
            runtime_manager.get_lidar_health
        )

    except Exception as exc:
        logger.exception("Unable to retrieve LiDAR health.")

        raise HTTPException(
            status_code=500,
            detail="Unable to retrieve LiDAR health.",
        ) from exc


# ============================================================
# SITE MANAGEMENT
# ============================================================

@router.get("/api/sites")
async def list_sites():
    """List configured installation sites."""

    if not settings.SITES_DIR.exists():
        return {
            "sites": [],
            "selected_site_id": router.current_site_id,
        }

    sites = []

    for site_directory in sorted(settings.SITES_DIR.iterdir()):

        if not site_directory.is_dir():
            continue

        site_file = (
            site_directory / settings.SITE_CONFIG_FILENAME
        )

        if not site_file.is_file():
            continue

        try:
            with site_file.open("r", encoding="utf-8") as file:
                site = json.load(file)

            if not isinstance(site, dict):
                continue

            sites.append({
                "site_id": site.get(
                    "site_id",
                    site_directory.name,
                ),
                "site_name": site.get("site_name"),
                "description": site.get("description", ""),
                "enabled": site.get("enabled", True),
                "selected": (
                    site_directory.name == router.current_site_id
                ),
            })

        except (OSError, json.JSONDecodeError):
            logger.warning(
                "Unable to read site metadata: %s",
                site_file,
            )

    return {
        "sites": sites,
        "selected_site_id": router.current_site_id,
    }


@router.get("/api/sites/current")
async def get_current_site():
    """Return the selected site's metadata."""

    manager = get_zone_manager()

    return manager.get_site_information()


@router.post("/api/sites/select")
async def select_site(request: SiteSelectionRequest):
    """Select an existing installation site."""

    with _state_lock:

        if runtime_manager.is_running():
            raise HTTPException(
                status_code=409,
                detail="Stop the ADM system before changing the site.",
            )

        try:
            new_manager = ZoneManager(
                site_id=request.site_id
            )

        except (ValueError, FileNotFoundError) as exc:
            raise HTTPException(
                status_code=400,
                detail=str(exc),
            ) from exc

        except Exception as exc:
            logger.exception("Site selection failed.")

            raise HTTPException(
                status_code=500,
                detail="Unable to select the requested site.",
            ) from exc

        router.zone_manager = new_manager
        router.current_site_id = new_manager.site_id
        try:
            _SELECTED_SITE_FILE.parent.mkdir(parents=True, exist_ok=True)
            temp_site_file = _SELECTED_SITE_FILE.with_suffix(".json.tmp")
            temp_site_file.write_text(
                json.dumps({"site_id": new_manager.site_id}, indent=2),
                encoding="utf-8",
            )
            temp_site_file.replace(_SELECTED_SITE_FILE)
        except OSError:
            logger.exception("Could not persist selected installation site.")


    logger.info(
        "Selected installation site: %s",
        new_manager.site_id,
    )

    return {
        "message": "Site selected successfully.",
        "site": new_manager.get_site_information(),
    }


@router.post("/api/sites")
async def create_site(request: SiteCreationRequest):
    """Create a new site with an empty zone configuration."""

    with _state_lock:
        if runtime_manager.is_running():
            raise HTTPException(
                status_code=409,
                detail="Stop the ADM system before creating a site.",
            )

    try:
        site_id = ZoneManager._validate_site_id(
            request.site_id
        )

    except ValueError as exc:
        raise HTTPException(
            status_code=400,
            detail=str(exc),
        ) from exc

    site_name = _validate_site_name(request.site_name)

    if not isinstance(request.coordinate_frame, str):
        raise HTTPException(
            status_code=400,
            detail="Coordinate frame must be a string.",
        )

    coordinate_frame = request.coordinate_frame.strip()

    if not coordinate_frame:
        raise HTTPException(
            status_code=400,
            detail="Coordinate frame cannot be empty.",
        )

    sites_root = settings.SITES_DIR.resolve()
    site_directory = (sites_root / site_id).resolve()

    if site_directory.parent != sites_root:
        raise HTTPException(
            status_code=400,
            detail="Invalid site directory.",
        )

    if site_directory.exists():
        raise HTTPException(
            status_code=409,
            detail="A site with this ID already exists.",
        )

    default_site_file = (
        settings.DEFAULT_SITE_DIR
        / settings.SITE_CONFIG_FILENAME
    )

    try:
        with default_site_file.open("r", encoding="utf-8") as file:
            site_template = json.load(file)

        if not isinstance(site_template, dict):
            raise ValueError("Default site template must be an object.")

    except (OSError, json.JSONDecodeError, ValueError) as exc:
        logger.exception("Unable to read default site template.")

        raise HTTPException(
            status_code=500,
            detail="Unable to read the default site template.",
        ) from exc

    new_site_config = copy.deepcopy(site_template)

    new_site_config["site_id"] = site_id
    new_site_config["site_name"] = site_name
    new_site_config["description"] = request.description
    new_site_config["enabled"] = True
    new_site_config["coordinate_frame"] = coordinate_frame

    new_site_config.setdefault("zones", {})

    new_site_config["zones"]["configuration_file"] = (
        settings.ZONE_CONFIG_FILENAME
    )

    new_site_config["zones"]["default_buffer_distance_m"] = (
        request.default_buffer_distance_m
    )

    empty_zone_config = {
        "site_id": site_id,
        "coordinate_frame": coordinate_frame,
        "zones": [],
    }

    try:
        site_directory.mkdir(
            parents=True,
            exist_ok=False,
        )

        with (
            site_directory / settings.SITE_CONFIG_FILENAME
        ).open("w", encoding="utf-8") as file:

            json.dump(
                new_site_config,
                file,
                indent=4,
            )
            file.write("\n")

        with (
            site_directory / settings.ZONE_CONFIG_FILENAME
        ).open("w", encoding="utf-8") as file:

            json.dump(
                empty_zone_config,
                file,
                indent=4,
            )
            file.write("\n")

    except Exception as exc:
        logger.exception("Site creation failed.")

        if site_directory.exists():
            shutil.rmtree(
                site_directory,
                ignore_errors=True,
            )

        raise HTTPException(
            status_code=500,
            detail="Unable to create site configuration.",
        ) from exc

    logger.info("Created new site: %s", site_id)

    return {
        "message": "Site created successfully.",
        "site_id": site_id,
        "site_directory": str(site_directory),
        "zone_count": 0,
    }


# ============================================================
# ZONE MANAGEMENT
# ============================================================

@router.get("/api/zones")
async def list_zones():
    """List zones belonging to the selected site."""

    manager = get_zone_manager()

    return {
        "site_id": manager.site_id,
        "coordinate_frame": manager.coordinate_frame,
        "zone_count": manager.get_zone_count(),
        "zones": manager.get_all_zones(),
    }


@router.post("/api/zones")
async def create_zone(request: ZoneCreationRequest):
    """Create a polygon zone."""

    manager = get_zone_manager()

    try:
        # ZoneManager stores zone IDs as strings. The API accepts an
        # optional numeric ID; otherwise allocate the next available ID.
        existing_ids = []
        for existing_zone in manager.get_all_zones():
            try:
                existing_ids.append(int(existing_zone["id"]))
            except (KeyError, TypeError, ValueError):
                continue

        if request.id is None:
            zone_id = str(max(existing_ids, default=0) + 1)
        else:
            zone_id = str(request.id)

        if manager.get_zone(zone_id) is not None:
            raise ValueError(f"Zone '{zone_id}' already exists.")

        zone_data = request.model_dump(exclude={"id"})
        zone = manager.add_zone(zone_id, zone_data)

    except (ValueError, KeyError) as exc:
        raise HTTPException(
            status_code=400,
            detail=str(exc),
        ) from exc

    except Exception as exc:
        logger.exception("Zone creation failed.")

        raise HTTPException(
            status_code=500,
            detail="Unable to create zone.",
        ) from exc


    return {
        "message": "Zone created successfully.",
        "zone": zone,
    }


@router.get("/api/zones/{zone_id}")
async def get_zone(zone_id: int):
    """Return one configured zone."""

    manager = get_zone_manager()

    zone = manager.get_zone(str(zone_id))

    if zone is None:
        raise HTTPException(
            status_code=404,
            detail="Zone not found.",
        )

    return zone


@router.put("/api/zones/{zone_id}")
async def update_zone(
    zone_id: int,
    request: ZoneUpdateRequest,
):
    """Update a zone's polygon or configuration."""

    manager = get_zone_manager()

    updates = request.model_dump(
        exclude_unset=True
    )

    if not updates:
        raise HTTPException(
            status_code=400,
            detail="No zone updates were provided.",
        )

    try:
        zone = manager.update_zone(
            str(zone_id),
            updates,
        )

    except KeyError as exc:
        raise HTTPException(
            status_code=404,
            detail=str(exc),
        ) from exc

    except ValueError as exc:
        raise HTTPException(
            status_code=400,
            detail=str(exc),
        ) from exc

    except Exception as exc:
        logger.exception("Zone update failed.")

        raise HTTPException(
            status_code=500,
            detail="Unable to update zone.",
        ) from exc


    return {
        "message": "Zone updated successfully.",
        "zone": zone,
    }


@router.delete("/api/zones/{zone_id}")
async def delete_zone(zone_id: int):
    """Delete a zone from the selected site."""

    manager = get_zone_manager()

    try:
        deleted = manager.delete_zone(str(zone_id))

    except KeyError as exc:
        raise HTTPException(
            status_code=404,
            detail=str(exc),
        ) from exc

    except Exception as exc:
        logger.exception("Zone deletion failed.")

        raise HTTPException(
            status_code=500,
            detail="Unable to delete zone.",
        ) from exc

    if not deleted:
        raise HTTPException(
            status_code=404,
            detail="Zone not found.",
        )


    return {
        "message": "Zone deleted successfully.",
        "zone_id": zone_id,
    }


@router.put("/api/zones/{zone_id}/buffer")
async def update_zone_buffer(
    zone_id: int,
    request: BufferDistanceRequest,
):
    """Update one zone's buffer distance."""

    manager = get_zone_manager()

    try:
        manager.update_buffer_distance(
            str(zone_id),
            request.buffer_distance_m,
        )

    except KeyError as exc:
        raise HTTPException(
            status_code=404,
            detail=str(exc),
        ) from exc

    except ValueError as exc:
        raise HTTPException(
            status_code=400,
            detail=str(exc),
        ) from exc

    except Exception as exc:
        logger.exception("Buffer update failed.")

        raise HTTPException(
            status_code=500,
            detail="Unable to update buffer distance.",
        ) from exc

    zone = manager.get_zone(str(zone_id))


    return {
        "message": "Zone buffer updated successfully.",
        "zone_id": zone_id,
        "buffer_distance_m": zone["buffer_distance_m"],
    }


# ============================================================
# SYSTEM CONTROL
# ============================================================

@router.post("/api/system/start")
async def start_system():
    """Start the ADM application using the currently selected site."""

    with _state_lock:
        site_id = router.current_site_id

    if runtime_manager.is_running():

        return {
            "message": "ADM system is already running.",
            "running": True,
            "runtime_connected": True,
            "site_id": site_id,
        }

    try:
        result = await run_in_threadpool(
            runtime_manager.start,
            site_id,
        )

    except Exception as exc:
        logger.exception("ADM runtime startup raised an exception.")

        raise HTTPException(
            status_code=500,
            detail=f"ADM runtime failed to start: {exc}",
        ) from exc

    runtime_running = runtime_manager.is_running()

    if not result.get("success") or not runtime_running:
        message = result.get(
            "message",
            "ADM runtime failed to start.",
        )

        logger.error("ADM runtime startup failed: %s", message)

        raise HTTPException(
            status_code=500,
            detail=message,
        )


    logger.info(
        "ADM runtime started for site: %s",
        site_id,
    )

    return {
        "message": "ADM system started successfully.",
        "running": True,
        "runtime_connected": True,
        "site_id": site_id,
    }


@router.post("/api/system/stop")
async def stop_system():
    """Stop the ADM application and its LiDAR SDK bridge."""

    if not runtime_manager.is_running():

        return {
            "message": "ADM system is already stopped.",
            "running": False,
            "runtime_connected": False,
        }

    try:
        result = await run_in_threadpool(
            runtime_manager.stop,
        )

    except Exception as exc:
        logger.exception("ADM runtime shutdown raised an exception.")

        raise HTTPException(
            status_code=500,
            detail=f"ADM runtime failed to stop: {exc}",
        ) from exc

    runtime_running = runtime_manager.is_running()

    if not result.get("success") or runtime_running:
        message = result.get(
            "message",
            "ADM runtime failed to stop.",
        )

        raise HTTPException(
            status_code=500,
            detail=message,
        )


    logger.info("ADM runtime stopped.")

    return {
        "message": "ADM system stopped successfully.",
        "running": False,
        "runtime_connected": False,
    }


