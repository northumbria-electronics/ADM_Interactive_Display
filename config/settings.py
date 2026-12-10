
"""
ADM Interactive Display
Central Application Settings

Contains configuration for:
- Project directories
- Site and zone configuration
- RPLIDAR C1 SDK bridge
- Detection and tracking
- Buffer management
- Video playback
- Recording and database
- Dashboard
- Logging
- Application lifecycle

Site-specific polygon coordinates are stored separately
inside config/sites/<site_id>/zones.json.
"""

from pathlib import Path


# ============================================================
# PROJECT DIRECTORIES
# ============================================================

BASE_DIR = Path(__file__).resolve().parent.parent

CONFIG_DIR = BASE_DIR / "config"
SITES_DIR = CONFIG_DIR / "sites"

DATA_DIR = BASE_DIR / "data"

RAW_SCAN_DIR = DATA_DIR / "raw_scans"
RECORDING_DIR = DATA_DIR / "recordings"

VIDEO_DIR = BASE_DIR / "videos"
LOG_DIR = BASE_DIR / "logs"
TEST_DIR = BASE_DIR / "tests"


# ============================================================
# SITE CONFIGURATION
# ============================================================

DEFAULT_SITE_ID = "default_site"

DEFAULT_SITE_DIR = SITES_DIR / DEFAULT_SITE_ID

SITE_CONFIG_FILENAME = "site.json"
ZONE_CONFIG_FILENAME = "zones.json"


DEFAULT_COORDINATE_FRAME = "laser"


# ============================================================
# LIDAR CONFIGURATION - SLAMTEC SDK
# ============================================================

# Serial device connected to the RPLIDAR C1.
LIDAR_DEVICE = "/dev/rplidar"

# RPLIDAR C1 serial communication.
LIDAR_BAUDRATE = 460800

# Compiled ADM C++ bridge executable.
LIDAR_BRIDGE_PATH = (
    BASE_DIR
    / "hardware"
    / "rplidar_sdk"
    / "output"
    / "Linux"
    / "Release"
    / "adm_lidar_bridge"
)

# Bridge process startup and shutdown.
LIDAR_BRIDGE_STARTUP_TIMEOUT_S = 5.0
LIDAR_BRIDGE_SHUTDOWN_TIMEOUT_S = 12.0

# Scan reception and processing.
LIDAR_EXPECTED_RATE_HZ = 10.0
LIDAR_SCAN_TIMEOUT_S = 1.0

# Automatic bridge recovery: wait for a persistent interruption before
# restarting the bridge; retries use exponential backoff and a cooldown.
LIDAR_RECOVERY_TIMEOUT_S = 3.0
LIDAR_RECOVERY_MAX_ATTEMPTS = 5
LIDAR_RECOVERY_COOLDOWN_S = 60.0

# Maximum number of pending scans waiting for application processing.
LIDAR_SCAN_QUEUE_MAXSIZE = 5

# Coordinate frame used by the LiDAR and site zone configurations.
LIDAR_FRAME_ID = "laser"

# Valid measurement range.
LIDAR_MIN_RANGE_M = 0.15
LIDAR_MAX_RANGE_M = 16.0

# Valid measurement angle range.
LIDAR_MIN_ANGLE_DEG = -180.0
LIDAR_MAX_ANGLE_DEG = 180.0


# ============================================================
# DETECTION CONFIGURATION
# ============================================================

# Sensor at knee height (DEC-017) sees a visitor as two legs, often more
# than 0.20 m apart mid-stride; 0.35 m joins them into one shape. Two people
# closer than about 0.5 m may be seen as one. (0.45 m merged seat legs into
# phantom visitors in testing.)
CLUSTER_DISTANCE_THRESHOLD_M = 0.35

CLUSTER_MIN_POINTS = 3
CLUSTER_MAX_POINTS = 100


# ============================================================
# TRACKING CONFIGURATION
# ============================================================

TRACK_MAX_DISTANCE_M = 0.75

TRACK_MAX_MISSED_SCANS = 5

# A geometric person-candidate must show consistent net displacement
# before it is exposed to zone/buffer logic as a visitor track. This
# filters stationary room fixtures and small LiDAR centroid jitter.
TRACK_CONFIRMATION_SCANS = 4
TRACK_CONFIRMATION_DISPLACEMENT_M = 0.08
TRACK_CONFIRMATION_WINDOW_S = 2.5

TRACK_MIN_CONFIDENCE = 0.30

# A single leg can be about 0.10 m across at range (children too).
PERSON_MIN_WIDTH_M = 0.10
PERSON_MAX_WIDTH_M = 1.00

PERSON_MIN_MOVEMENT_SPEED_MPS = 0.05

# Velocity smoothing (0-1): weight of the newest measurement. Raw
# frame-to-frame velocity is noisy; a standing visitor was reported as
# "moving" in ~28% of scans.
TRACK_VELOCITY_SMOOTHING = 0.4

# Site-specific static-scene calibration and sensor-pose recovery.
CALIBRATION_SCANS = 30
CALIBRATION_GRID_M = 0.08
CALIBRATION_STATIC_RADIUS_M = 0.13
CALIBRATION_MAX_ALIGNMENT_ERROR_M = 0.22

# Share of calibration scans in which a spot must appear to become part of
# the room map (thin chair/desk legs are only hit on some scans). 0.2 of 30
# scans: anything still in view for about 0.6 s becomes part of the room, so
# calibrate with nobody in the sensor's view.
CALIBRATION_MIN_PRESENCE = 0.2

# Alignment must keep failing for this long before the system gives up and
# reports "recalibration required" (a brief disturbance, such as the sensor
# being touched or adjusted, must not stop the exhibit).
CALIBRATION_LOST_AFTER_S = 15.0

# While recalibration is required, re-check the room this often and resume
# automatically when the live scan matches the saved room map again.
CALIBRATION_RECOVERY_INTERVAL_S = 3.0

# While alignment is failing, retry at most this often. One attempt can take
# a few hundred milliseconds on the Pi, so retrying on every scan would
# starve the main loop.
CALIBRATION_RETRY_INTERVAL_S = 0.5


# ============================================================
# BUFFER CONFIGURATION
# ============================================================

DEFAULT_BUFFER_DISTANCE_M = 1.0

MIN_BUFFER_DISTANCE_M = 0.0
MAX_BUFFER_DISTANCE_M = 5.0


BUFFER_CANCEL_ON_EXIT = True

BUFFER_DIRECTION_SELECTION_ENABLED = True


# ============================================================
# ZONE MONITOR CONFIGURATION
# ============================================================

ZONE_ENTRY_CONFIRMATION_SCANS = 2

ZONE_EXIT_CONFIRMATION_SCANS = 2

# A visitor already inside a zone must move this far beyond its edge before
# the exit counts. Without it, a visitor standing on the edge re-entered the
# zone repeatedly as they swayed (7 entries a minute in simulation), and each
# entry could start the video again.
ZONE_EXIT_MARGIN_M = 0.15


# ============================================================
# VIDEO CONFIGURATION
# ============================================================


VIDEO_VOLUME = 0.0


# ============================================================
# GSTREAMER CONFIGURATION
# ============================================================

GSTREAMER_DISPLAY_SINK = "autovideosink"

GSTREAMER_PRELOAD_SINK = "fakesink"

GSTREAMER_STATE_TIMEOUT_S = 5.0


# ============================================================
# PLAYBACK CONTROLLER CONFIGURATION
# ============================================================


PLAYBACK_ALLOW_INTERRUPTION = False

PLAYBACK_DEFAULT_PRIORITY = 1


# Display output (FR11). "browser": a full-screen kiosk browser on the Pi's
# HDMI shows /public-display and swaps content without black frames or a
# visible desktop (install with ./install_kiosk.sh). "gstreamer": direct
# GStreamer output, which shows a gap between items. "auto": GStreamer when an
# HDMI screen is connected, otherwise browser (the previous behaviour).
VIDEO_OUTPUT_MODE = "browser"

# Queue watchdogs. A request at the head of the queue that cannot be started
# is failed after this long so it cannot block every request behind it.
PLAYBACK_START_TIMEOUT_S = 15.0
# Browser output: time allowed for the public display page to report
# "started" (includes MP4 download and any tap-to-start autoplay prompt).
BROWSER_START_TIMEOUT_S = 20.0
# Browser output: a playing video is abandoned if the public display page
# stops polling for this long (tab closed, browser crashed, network lost).
BROWSER_HEARTBEAT_TIMEOUT_S = 10.0


# ============================================================
# RECORDING CONFIGURATION
# ============================================================

# Media file types, used everywhere media is checked (one list, so the
# Media Manager, zones, adverts, idle screen and players always agree).
VIDEO_EXTENSIONS = frozenset({".mp4"})
IMAGE_EXTENSIONS = frozenset({".jpg", ".jpeg", ".png", ".webp", ".gif"})

# A one-line status summary is written to the log this often (seconds);
# 0 turns it off. Gives a timeline for long runs (brief 7.2.1).
RUNTIME_STATUS_INTERVAL_S = 10.0

# Visitor log (data/recordings/visits_YYYY-MM-DD.jsonl): days kept on the Pi.
VISITOR_LOG_RETENTION_DAYS = 90

# How long an image is shown when no duration is given.
IMAGE_DEFAULT_DURATION_S = 10.0


# ============================================================
# DASHBOARD CONFIGURATION
# ============================================================

DASHBOARD_HOST = "0.0.0.0"

DASHBOARD_PORT = 5000


# ============================================================
# APPLICATION CONFIGURATION
# ============================================================

APPLICATION_NAME = "ADM Interactive Display"

APPLICATION_VERSION = "1.0.0"

APPLICATION_LOG_LEVEL = "INFO"


# ============================================================
# LOGGING CONFIGURATION
# ============================================================

LOG_FILENAME = "adm_display.log"

LOG_FILE = LOG_DIR / LOG_FILENAME

LOG_MAX_BYTES = 5 * 1024 * 1024

LOG_BACKUP_COUNT = 3


# ============================================================
# DIRECTORY INITIALISATION
# ============================================================

REQUIRED_DIRECTORIES = (
    CONFIG_DIR,
    SITES_DIR,
    DEFAULT_SITE_DIR,
    DATA_DIR,
    RAW_SCAN_DIR,
    RECORDING_DIR,
    VIDEO_DIR,
    LOG_DIR,
    TEST_DIR,
)


def create_required_directories():
    """Create application directories when they are missing."""

    for directory in REQUIRED_DIRECTORIES:
        directory.mkdir(
            parents=True,
            exist_ok=True,
        )


# Create required directories when settings are imported.
create_required_directories()


# ============================================================
# BACKWARDS-COMPATIBLE SETTINGS
# ============================================================


MIN_MOVEMENT_SPEED_MPS = PERSON_MIN_MOVEMENT_SPEED_MPS

BUFFER_ENTRY_CONFIDENCE = TRACK_MIN_CONFIDENCE

VIDEO_DISPLAY_SINK = GSTREAMER_DISPLAY_SINK

VIDEO_PRELOAD_SINK = GSTREAMER_PRELOAD_SINK

VIDEO_STATE_TIMEOUT_S = GSTREAMER_STATE_TIMEOUT_S


LOG_LEVEL = APPLICATION_LOG_LEVEL

