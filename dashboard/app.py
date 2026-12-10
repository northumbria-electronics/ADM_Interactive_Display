"""
ADM Interactive Display
Dashboard Application

Configures FastAPI, HTML templates and static resources.
"""
import logging

from fastapi import FastAPI
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from config import settings
from dashboard.routes import router
from dashboard.media_routes import router as media_router
from dashboard.display_routes import router as display_router
from dashboard.public_display_routes import router as public_display_router
from dashboard.advertising_routes import router as advertising_router
from dashboard.site_routes import router as site_router
from dashboard.runtime import runtime_manager
from utils.logger import setup_logger

logger = logging.getLogger("ADM.Dashboard")


def _configure_logging():
    """Send ADM's INFO messages to the console (journalctl) and logs/.

    Nothing configured logging before, so under uvicorn the root logger
    stayed at WARNING and every ADM INFO message (playback started,
    calibration progress, LiDAR recovery, queue decisions) was discarded.
    """
    try:
        setup_logger()
    except (OSError, ValueError):
        logging.basicConfig(
            level=logging.INFO,
            format="%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
        )
        logger.exception("File logging unavailable; logging to console only.")

BASE_DIR = settings.BASE_DIR
TEMPLATE_DIR = BASE_DIR / "dashboard" / "templates"
STATIC_DIR = BASE_DIR / "dashboard" / "static"

templates = Jinja2Templates(directory=str(TEMPLATE_DIR))


def create_app() -> FastAPI:
    """Create and configure the ADM dashboard application."""
    _configure_logging()
    application = FastAPI(
        title=settings.APPLICATION_NAME,
        version=settings.APPLICATION_VERSION,
        description=(
            "Local installation and engineering dashboard "
            "for the ADM Interactive Display."
        ),
    )

    application.mount(
        "/static",
        StaticFiles(directory=str(STATIC_DIR)),
        name="static",
    )

    application.include_router(router)
    application.include_router(media_router)
    application.include_router(display_router)
    application.include_router(public_display_router)
    application.include_router(advertising_router)
    application.include_router(site_router)

    @application.get("/", include_in_schema=False)
    async def _root():
        # The README directs installers to http://<pi-ip>:5000; previously 404.
        return RedirectResponse(url="/setup")

    @application.on_event("startup")
    async def _start_adm_runtime_on_boot():
        # Starting the dashboard also starts ADM automatically after a Pi
        # reboot. RuntimeManager prevents duplicate LiDAR instances.
        try:
            result = runtime_manager.start(router.current_site_id)
            logger.info("ADM boot recovery: %s", result.get("message"))
        except Exception:
            logger.exception("ADM automatic runtime startup failed")

    @application.on_event("shutdown")
    async def _stop_adm_runtime_on_shutdown():
        try:
            runtime_manager.shutdown()
        except Exception:
            logger.exception("ADM runtime shutdown failed")

    logger.info("ADM dashboard application created.")
    return application


app = create_app()