"""
ADM Interactive Display
Main Application

Connects the SLAMTEC SDK LiDAR interface, detection, tracking,
zone, buffer and video playback modules.

The ADM C++ bridge manages the RPLIDAR C1 hardware.
A thread-safe queue transfers scans into the main application
thread for sequential processing.
"""

import logging
from pathlib import Path
import queue
import signal
import threading
import time

from config import settings
from hardware.lidar_node import LidarNode
from detection.tracking import ObjectTracker
from detection.scene_calibration import SceneCalibration
from processing.scan_processor import ScanProcessor
from zones.zone_manager import ZoneManager
from zones.site_settings import idle_media_path
from recording.visitor_log import VisitorLog
from zones.zone_monitor import ZoneMonitor
from zones.buffer_manager import BufferManager
from video.playback_controller import PlaybackController
from video.video_preloader import VideoPreloader
from video.display_manager import display_manager
from video.browser_output import browser_output
from advertising.scheduler import ScheduledAdScheduler


logger = logging.getLogger("ADM.Main")


class ADMApplication:
    """Main controller for the ADM Interactive Display."""

    # Output that started the active video ("browser" or "gstreamer"). The
    # queue keeps polling that output until the video ends, even if the HDMI
    # connector state changes meanwhile (TVs often report "disconnected" in
    # standby). Previously the poll path followed the live HDMI state, so the
    # end of the video was never seen and the queue stopped permanently.
    _active_output = None
    # {"key": (track_id, zone_id), "since": t, "last_try": t} for the queue
    # head while it is being started on the GStreamer output.
    _start_attempt = None
    # True while visitor tracking is paused because the sensor is not
    # localised (no calibration yet, realigning, or drift detected).
    _tracking_paused = False

    # Idle (attract) content uses the normal queue at the lowest priority.
    IDLE_TRACK_ID = -1
    IDLE_ZONE_ID = "idle_loop"
    IDLE_IMAGE_HOLD_S = 3600.0

    # Idle screen setting (refreshed at most once a second).
    _site_settings = None
    _settings_checked_at = 0.0
    visitor_log = None
    _zone_entry_times = None
    _idle_suppressed_until = 0.0

    # Output mode is re-read at most once a second (it reads the HDMI state).
    _output_mode_cache = None
    _output_mode_read_at = 0.0

    # Periodic status line.
    scans_processed = 0
    _status_logged_at = 0.0
    _status_scans_at_last = 0

    def __init__(self, site_id=None):
        self.running = False
        self.initialised = False
        self._lock = threading.RLock()

        # Application modules
        self.zone_manager = ZoneManager(
            site_id=site_id or settings.DEFAULT_SITE_ID
        )

        self.scan_processor = ScanProcessor()
        self.object_tracker = ObjectTracker()
        self.scene_calibration = SceneCalibration(self.zone_manager.current_site_id)

        self.zone_monitor = ZoneMonitor(
            self.zone_manager
        )

        self.buffer_manager = BufferManager(
            self.zone_manager
        )

        self.playback_controller = PlaybackController()

        self.video_preloader = VideoPreloader(
            display_sink=getattr(
                settings,
                "GSTREAMER_DISPLAY_SINK",
                "autovideosink",
            ),
            state_timeout_s=settings.GSTREAMER_STATE_TIMEOUT_S,
        )

        # Site-specific scheduled advertisements share the normal playback queue.
        self.ad_scheduler = ScheduledAdScheduler(
            site_id=self.zone_manager.current_site_id,
            playback_controller=self.playback_controller,
        )

        # Visitor activity log (FR13 evidence; usage statistics).
        self.visitor_log = VisitorLog(site_id=self.zone_manager.current_site_id)
        self._zone_entry_times = {}

        # Runtime state
        self.preload_assignments = {}
        self.latest_tracks = []
        self.last_scan_result = None
        self.last_scan_received_time = None
        self.playback_error_count = 0
        self.last_playback_event = None

        # SDK LiDAR interface
        self.lidar_node = None

        # Thread-safe scan queue.
        queue_capacity = max(
            1,
            int(settings.LIDAR_SCAN_QUEUE_MAXSIZE),
        )

        self.scan_queue = queue.Queue(
            maxsize=queue_capacity
        )

        self.dropped_scan_count = 0

        # Autonomous LiDAR recovery state. Recovery is performed by a
        # single worker so video/scheduler polling remains responsive.
        self._recovery_lock = threading.RLock()
        self._recovery_thread = None
        self._recovery_in_progress = False
        self._recovery_started_at = None
        self._last_recovery_check = 0.0
        self._last_recovery_attempt = 0.0
        self._recovery_attempts = 0
        self._recovery_status = "STARTING"
        self._recovery_message = "Waiting for first LiDAR scans."
        self._recovery_max_attempts = int(
            getattr(settings, "LIDAR_RECOVERY_MAX_ATTEMPTS", 5)
        )
        self._recovery_timeout_s = max(
            3.0, float(getattr(settings, "LIDAR_RECOVERY_TIMEOUT_S", 3.0))
        )

        logger.info(
            "ADM application modules initialised."
        )

    # ========================================================
    # APPLICATION START
    # ========================================================

    def start(self):
        """Start the ADM application and SDK LiDAR bridge."""

        if self.running:
            logger.warning(
                "ADM application is already running."
            )
            return

        try:
            self.lidar_node = LidarNode(
                scan_callback=self._queue_scan
            )

            # Mark the application running before starting the
            # bridge so incoming scans can be accepted immediately.
            self.running = True

            self.lidar_node.start()

            self.initialised = True

            logger.info(
                "ADM Interactive Display started."
            )

            logger.info(
                "Active site: %s",
                self.zone_manager.site_id,
            )

            logger.info(
                "Configured zones: %d",
                self.zone_manager.get_zone_count(),
            )

            logger.info(
                "LiDAR SDK bridge started: device=%s baud=%d",
                settings.LIDAR_DEVICE,
                settings.LIDAR_BAUDRATE,
            )

        except Exception:
            logger.exception(
                "Unable to start ADM application."
            )

            self.stop()
            raise

    def _check_lidar_recovery(self):
        """Detect persistent scan loss and schedule a bounded bridge restart."""
        now = time.monotonic()
        if now - self._last_recovery_check < 0.5:
            return
        self._last_recovery_check = now

        with self._recovery_lock:
            if self._recovery_in_progress or not self.running or self.lidar_node is None:
                return
            if self._recovery_started_at is None:
                self._recovery_started_at = now
            last_scan = self.lidar_node.get_last_scan_time()
            reference_time = last_scan or self._recovery_started_at
            age = max(0.0, now - reference_time)
            if age <= self._recovery_timeout_s:
                if self._recovery_status in (
                    "STARTING", "RECOVERED", "WAITING_FOR_SCANS",
                    "WAITING_FOR_DEVICE", "RECOVERING", "FAULT",
                ):
                    self._recovery_status = "HEALTHY"
                    self._recovery_message = "Fresh LiDAR scans are being received."
                return

            # Never repeatedly restart a sensor while the USB/serial device
            # is physically absent. Wait for udev to recreate the configured
            # device node and then attempt a single controlled restart.
            if self.lidar_node.resolve_device() is None:
                self._recovery_status = "WAITING_FOR_DEVICE"
                self._recovery_message = (
                    f"LiDAR device {settings.LIDAR_DEVICE} is not present. "
                    "Reconnect the sensor; ADM will retry automatically."
                )
                return

            if self._recovery_attempts >= self._recovery_max_attempts:
                cooldown = float(
                    getattr(settings, "LIDAR_RECOVERY_COOLDOWN_S", 60.0)
                )
                if now - self._last_recovery_attempt < cooldown:
                    self._recovery_status = "FAULT"
                    self._recovery_message = (
                        "Automatic recovery reached its retry limit. "
                        "ADM will retry after the cooldown; check USB power, cable and device permissions."
                    )
                    return
                self._recovery_attempts = 0

            backoff = min(30.0, 2.0 ** self._recovery_attempts)
            if now - self._last_recovery_attempt < backoff:
                return

            self._recovery_attempts += 1
            self._last_recovery_attempt = now
            self._recovery_in_progress = True
            self._recovery_status = "RECOVERING"
            self._recovery_message = (
                f"Restarting LiDAR bridge (attempt {self._recovery_attempts}/"
                f"{self._recovery_max_attempts})."
            )
            worker = threading.Thread(
                target=self._recover_lidar_bridge,
                name="ADM-LiDAR-Recovery",
                daemon=True,
            )
            self._recovery_thread = worker
            worker.start()

    def _recover_lidar_bridge(self):
        """Restart the existing bridge object and verify fresh scans."""
        node = self.lidar_node
        try:
            if len(self.scene_calibration.reference) >= 30:
                self.scene_calibration.request_calibration("realign")
            node.stop()
            time.sleep(0.5)
            if not self.running:
                return
            if node.resolve_device() is None:
                raise RuntimeError(
                    f"LiDAR device {settings.LIDAR_DEVICE} is unavailable."
                )
            node.start()

            deadline = time.monotonic() + 12.0
            while self.running and time.monotonic() < deadline:
                if node.is_receiving_scans(timeout_s=1.5):
                    self._clear_scan_queue()
                    with self._lock:
                        self._reset_visitor_state("LiDAR recovery")
                    with self._recovery_lock:
                        self._recovery_attempts = 0
                        self._recovery_status = "RECOVERED"
                        self._recovery_message = (
                            "LiDAR bridge restarted and fresh scans confirmed. "
                            "Verifying room alignment before visitor triggers resume."
                        )
                    logger.info("LiDAR automatic recovery succeeded.")
                    return
                time.sleep(0.2)
            raise RuntimeError("Bridge restarted but fresh scans were not confirmed.")
        except Exception as exc:
            logger.exception("LiDAR automatic recovery failed.")
            with self._recovery_lock:
                self._recovery_status = "FAULT"
                self._recovery_message = str(exc)
        finally:
            with self._recovery_lock:
                self._recovery_in_progress = False
                self._recovery_thread = None

    # ========================================================
    # LIDAR SCAN QUEUE
    # ========================================================

    def _queue_scan(self, scan_data):
        """
        Receive a scan from the LiDAR reader thread.

        The reader thread does not execute the detection or
        video pipeline. It only places scan data into this queue.

        If the queue is full, the oldest pending scan is removed
        so that the application processes more recent measurements.
        """

        if not self.running:
            return

        try:
            self.scan_queue.put_nowait(scan_data)
            return

        except queue.Full:
            pass

        # Remove the oldest pending scan.
        try:
            self.scan_queue.get_nowait()
            self.dropped_scan_count += 1

        except queue.Empty:
            pass

        # Try to insert the newest scan.
        try:
            self.scan_queue.put_nowait(scan_data)

        except queue.Full:
            self.dropped_scan_count += 1

            logger.warning(
                "LiDAR scan queue is full. "
                "Incoming scan was discarded."
            )

    def _clear_scan_queue(self):
        """Discard pending scans during application shutdown."""

        while True:
            try:
                self.scan_queue.get_nowait()
                self.scan_queue.task_done()

            except queue.Empty:
                break

    # ========================================================
    # LIDAR SCAN PROCESSING
    # ========================================================

    def process_scan(self, scan_data):
        """Process one incoming LiDAR scan."""

        if not self.running:
            return

        try:
            with self._lock:


                self.last_scan_received_time = (
                    scan_data.get("received_time")
                )

                # Apply the saved site-frame pose and static-scene mask before
                # clustering. This uses the existing scan stream; no second
                # serial connection or LiDAR process is created.
                raw_points = scan_data.get("points")
                if raw_points is not None:
                    scan_data = dict(scan_data)
                    scan_data["points"] = self.scene_calibration.process_points(raw_points)

                scan_result = (
                    self.scan_processor.process_scan(
                        scan_data
                    )
                )

                # Do not treat a rejected scan as an empty scan.
                if scan_result is None:
                    return

                self.last_scan_result = scan_result

                timestamp = scan_result.get(
                    "received_time",
                    time.monotonic(),
                )

                person_candidates = (
                    scan_result["person_candidates"]
                )

                # Installer confirms the room is empty before starting initial calibration.
                # The calibration manager requires ten repeated observations
                # and persists the map under this site's configuration folder.
                if raw_points is not None:
                    self.scene_calibration.observe(
                        raw_points,
                        scene_clear=True,
                    )

                calibration_state = self.scene_calibration.get_status()
                if not calibration_state.get("localised", False):
                    # Never let scans in an unverified sensor coordinate
                    # frame enter visitor/zone/playback logic. Clear the
                    # visitor state once on entering this state: nothing
                    # reaches the tracker while paused, so clearing on every
                    # scan (10 Hz) only flooded the log.
                    if not self._tracking_paused:
                        self._reset_visitor_state("sensor not localised")
                        self._tracking_paused = True
                        logger.info(
                            "Visitor tracking paused until the sensor is "
                            "localised (calibration status: %s).",
                            calibration_state.get("status", "unknown"),
                        )
                    return

                if self._tracking_paused:
                    self._tracking_paused = False
                    logger.info("Sensor localised; visitor tracking resumed.")

                tracks = self.object_tracker.update(
                    person_candidates,
                    timestamp=timestamp,
                )

                self.latest_tracks = tracks

                buffer_events = (
                    self.buffer_manager.update(tracks)
                )

                self._sync_preload_requests(tracks)

                zone_events = (
                    self.zone_monitor.update(tracks, scan_time=timestamp)
                )

                self._handle_zone_events(zone_events)

                if buffer_events or zone_events:
                    logger.info(
                        "Scan %s: %d tracks, "
                        "%d buffer events, "
                        "%d zone events.",
                        scan_result["scan_number"],
                        len(tracks),
                        len(buffer_events),
                        len(zone_events),
                    )

        except Exception:
            logger.exception(
                "Error during LiDAR scan processing."
            )

    def _reset_visitor_state(self, reason):
        """Clear tracking and drop requests that belonged to cleared tracks.

        Resetting the tracker/zone monitor emits no ZONE_EXIT or TRACK_LOST
        events, so visitor requests already in the queue were never cancelled
        and later played to an empty room. Scheduled adverts (negative track
        IDs) and a video that is already playing are left alone.
        """
        self.object_tracker.reset()
        self.zone_monitor.reset()
        self.buffer_manager.reset()
        self.latest_tracks = []
        if self._zone_entry_times:
            self._zone_entry_times.clear()

        for track_id, assignment in list(self.preload_assignments.items()):
            try:
                self.video_preloader.cancel_preload(track_id, assignment["zone_id"])
            except Exception:
                logger.exception("Unable to cancel preload during reset.")
        self.preload_assignments.clear()

        removed = self.playback_controller.cancel_pending_where(
            lambda request: request["track_id"] >= 0
        )
        for request in removed:
            browser_output.withdraw(request["track_id"], request["zone_id"])
        if removed:
            logger.info(
                "Dropped %d queued visitor request(s) after tracking reset (%s).",
                len(removed), reason,
            )

    # ========================================================
    # PRELOAD DESTINATION MANAGEMENT
    # ========================================================

    def _sync_preload_requests(self, tracks):
        """Maintain one selected preload destination per track."""

        if self._current_output() == "browser":
            for track_id, assignment in list(self.preload_assignments.items()):
                self.video_preloader.cancel_preload(
                    track_id,
                    assignment["zone_id"],
                )
            self.preload_assignments.clear()
            return


        current_assignments = {}

        for track in tracks:

            track_id = track.get("track_id")

            if track_id is None:
                continue

            status = self.buffer_manager.get_track_buffer_status(
                track_id
            )

            if status is None:
                continue

            zone_id = status.get("zone_id")

            if zone_id is None:
                continue

            zone = self.zone_manager.get_zone(str(zone_id))

            if zone is None or not zone.get("enabled", True):
                continue

            video_path = zone.get("video_path") or zone.get("video")

            if not video_path:
                continue

            current_assignments[track_id] = {
                "zone_id": str(zone_id),
                "video_path": video_path,
                "priority": zone.get(
                    "priority",
                    zone.get("playback_priority", 1),
                ),
            }

        # Cancel previous or changed assignments.
        for track_id, previous in list(
            self.preload_assignments.items()
        ):

            current = current_assignments.get(track_id)

            if (
                current is None
                or current["zone_id"] != previous["zone_id"]
                or current["video_path"] != previous["video_path"]
            ):

                self.video_preloader.cancel_preload(
                    track_id,
                    previous["zone_id"],
                )

                self.preload_assignments.pop(
                    track_id,
                    None,
                )

                logger.info(
                    "Preload assignment released: "
                    "track=%s zone=%s",
                    track_id,
                    previous["zone_id"],
                )

        # Register new assignments.
        for track_id, current in current_assignments.items():

            if track_id in self.preload_assignments:
                continue

            accepted = self.video_preloader.request_preload(
                track_id=track_id,
                zone_id=current["zone_id"],
                video_path=current["video_path"],
            )

            if accepted:
                self.preload_assignments[track_id] = (
                    dict(current)
                )

                logger.info(
                    "Selected preload destination: "
                    "track=%s zone=%s video=%s",
                    track_id,
                    current["zone_id"],
                    current["video_path"],
                )

            else:
                logger.warning(
                    "Preload request could not be accepted: "
                    "track=%s zone=%s error=%s",
                    track_id,
                    current["zone_id"],
                    self.video_preloader.last_error,
                )

    # ========================================================
    # ACTUAL ZONE EVENTS
    # ========================================================

    def _handle_zone_events(self, events):
        """Handle confirmed actual-zone transitions."""

        for event in events:

            event_type = event.get("event")
            track_id = event.get("track_id")
            zone_id = event.get("zone_id")

            if event_type == "ZONE_ENTRY":
                self._handle_zone_entry(
                    track_id,
                    zone_id,
                    first_inside_scan_time=event.get("first_inside_scan_time"),
                )

            elif event_type == "ZONE_EXIT":
                self._handle_zone_exit(
                    track_id,
                    zone_id,
                )

            elif event_type == "TRACK_LOST":
                self._handle_track_lost(
                    track_id,
                    zone_id,
                )

            elif event_type == "ZONE_REMOVED":
                # Zone deleted or disabled while occupied: treat as an exit
                # so a queued video for it does not play later.
                self._handle_zone_exit(
                    track_id,
                    zone_id,
                )

    # ========================================================
    # IDLE SCREEN AND VISITOR LOG
    # ========================================================

    def _record(self, event, **details):
        if self.visitor_log is not None:
            self.visitor_log.record(event, **details)

    def _current_site_settings(self):
        """Idle screen setting, re-read at most once a second."""
        now = time.monotonic()
        if self._site_settings is not None and now - self._settings_checked_at < 1.0:
            return self._site_settings
        self._settings_checked_at = now
        try:
            self.zone_manager.refresh_if_changed(min_interval_s=1.0)
            self._site_settings = self.zone_manager.get_site_settings()
        except Exception:
            logger.exception("Could not read site settings; keeping previous.")
            if self._site_settings is None:
                self._site_settings = {"idle_media": None}
        return self._site_settings

    def _is_idle(self, request):
        return bool(request) and request.get("zone_id") == self.IDLE_ZONE_ID

    def _request_source(self, request):
        zone_id = str((request or {}).get("zone_id", ""))
        if zone_id == self.IDLE_ZONE_ID:
            return "idle"
        if zone_id.startswith("scheduled_ad:"):
            return "advert"
        return "zone"

    def _stop_active_output(self):
        """Stop whatever is on screen (used to hand over from the idle loop)."""
        if self._active_output == "browser":
            browser_output.clear()
        else:
            self.video_preloader.stop_playback()
        self._active_output = None

    def _manage_idle(self):
        """Keep the idle loop playing only when nothing else needs the screen."""
        pc = self.playback_controller
        site = self._current_site_settings()
        idle = site.get("idle_media")
        path = idle_media_path(idle)

        active = pc.get_active_request()
        pending = pc.get_pending_requests()
        real_waiting = any(not self._is_idle(r) for r in pending)
        want_idle = (
            path is not None
            and not real_waiting
            and time.monotonic() >= self._idle_suppressed_until
        )
        # Browser output with no public display page open: nothing to show
        # the idle loop on, so do not queue it (it would only time out).
        if want_idle and self._current_output() == "browser" and not self._is_idle(active):
            heartbeat = float(getattr(settings, "BROWSER_HEARTBEAT_TIMEOUT_S", 10.0))
            if browser_output.seconds_since_display_poll() > heartbeat:
                want_idle = False

        # Queued idle requests that are no longer wanted (or outdated).
        stale = [
            r for r in pending
            if self._is_idle(r) and (
                not want_idle
                or active is not None
                or r.get("video_path") != str(path)
            )
        ]
        if stale:
            pc.cancel_pending_where(self._is_idle)
            browser_output.withdraw(self.IDLE_TRACK_ID, self.IDLE_ZONE_ID)

        # A visitor or advert is waiting, or the idle media changed: stop the
        # idle loop at once.
        if self._is_idle(active) and (
            not want_idle or active.get("video_path") != str(path)
        ):
            logger.info("Idle screen handing over.")
            self._stop_active_output()
            pc.release_active_request(active["track_id"], active["zone_id"])
            active = None

        if want_idle and active is None and not pc.get_pending_requests():
            pc.request_playback(
                track_id=self.IDLE_TRACK_ID,
                zone_id=self.IDLE_ZONE_ID,
                video_path=str(path),
                priority=0,
                image_duration_s=(
                    self.IDLE_IMAGE_HOLD_S if idle and idle.get("type") == "image" else None
                ),
            )

    def _record_trigger_timing(self, request, shown_at, output, shown_source):
        """Log one 7.1.1 latency line when a zone video reaches the screen."""
        timing = (request or {}).get("timing")
        if not timing or self._request_source(request) != "zone":
            return

        def ms(later, earlier):
            if later is None or earlier is None:
                return None
            return round((later - earlier) * 1000.0, 1)

        self._record(
            "trigger_timing",
            zone_id=request.get("zone_id"),
            zone_name=timing.get("zone_name"),
            media=Path(str(request.get("video_path", ""))).name,
            output=output,
            shown_source=shown_source,
            waited_behind_other=timing.get("waited_behind_other"),
            first_inside_at=timing.get("first_inside"),
            confirmed_at=timing.get("confirmed"),
            queued_at=timing.get("queued"),
            shown_at=shown_at,
            detect_ms=ms(timing.get("confirmed"), timing.get("first_inside")),
            decide_ms=ms(timing.get("queued"), timing.get("confirmed")),
            display_ms=ms(shown_at, timing.get("queued")),
            total_ms=ms(shown_at, timing.get("first_inside")),
        )

    def _record_browser_shown(self, event):
        """Timing for the display page: its own swap time when trustworthy."""
        active = self.playback_controller.get_active_request()
        received = float(event.get("received_at") or time.time())
        shown, source = received, "server-receipt"
        detail = str(event.get("detail") or "")
        if detail.startswith("shown_at="):
            try:
                page_time = float(detail.split("=", 1)[1]) / 1000.0
                queued = ((active or {}).get("timing") or {}).get("queued") or received
                # Same machine, same clock: the page time must fall between
                # queueing and the server receiving the message.
                if queued - 0.5 <= page_time <= received + 0.5:
                    shown, source = page_time, "page-swap"
            except ValueError:
                pass
        self._record_trigger_timing(active, shown_at=shown, output="browser", shown_source=source)

    def _record_leave(self, track_id, zone_id):
        started = (self._zone_entry_times or {}).pop((track_id, zone_id), None)
        if started is None:
            return
        entered_at, zone_name = started
        self._record(
            "zone_leave",
            zone_id=zone_id,
            zone_name=zone_name,
            dwell_s=round(time.monotonic() - entered_at, 1),
        )

    def _handle_zone_entry(self, track_id, zone_id, first_inside_scan_time=None):
        """Request playback after confirmed zone entry."""

        # 7.1.1 measurement: wall-clock times of each stage.
        confirmed_at = time.time()
        first_inside_at = (
            confirmed_at - (time.monotonic() - float(first_inside_scan_time))
            if first_inside_scan_time is not None
            else None
        )

        zone = self.zone_manager.get_zone(zone_id)

        if zone is None:
            logger.warning(
                "Zone %s no longer exists.",
                zone_id,
            )
            return

        if not zone.get("enabled", True):
            return

        zone_name = zone.get("name") or zone_id
        if self._zone_entry_times is not None:
            self._zone_entry_times[(track_id, zone_id)] = (time.monotonic(), zone_name)
        self._record("zone_visit", zone_id=zone_id, zone_name=zone_name)

        if not (zone.get("video_path") or zone.get("video")):
            media = zone.get("media") or {}
            logger.warning(
                "Visitor entered zone %s but it has no video assigned%s; "
                "nothing will play. Assign an MP4 in the Zone Editor.",
                zone_id,
                " (images are not supported for zones)" if media.get("type") == "image" else "",
            )
            return

        active_before = self.playback_controller.get_active_request()
        waited = bool(
            (active_before is not None and not self._is_idle(active_before))
            or any(
                not self._is_idle(r)
                for r in self.playback_controller.get_pending_requests()
            )
        )
        result = self.playback_controller.request_playback(
            track_id=track_id,
            zone_id=zone_id,
            timing={
                "first_inside": first_inside_at,
                "confirmed": confirmed_at,
                "queued": time.time(),
                "zone_name": zone_name,
                # Another video was playing or queued: this trigger includes
                # queue waiting time, not just response time.
                "waited_behind_other": waited,
            },
            video_path=zone.get("video_path") or zone.get("video"),
            priority=zone.get(
                "priority",
                zone.get("playback_priority", 1),
            ),
        )

        status = result.get("status")

        logger.info(
            "Zone entry playback request: "
            "track=%s zone=%s status=%s",
            track_id,
            zone_id,
            status,
        )

        if result.get("accepted"):
            self._try_start_active_playback()

    def _cancel_track_playback(self, track_id, zone_id):
        """
        Cancel a matching pending request or an active request
        that has not started playing.

        Already-playing video is deliberately allowed to finish.
        """

        active = (
            self.playback_controller.get_active_request()
        )

        if (
            active is not None
            and active["track_id"] == track_id
            and active["zone_id"] == zone_id
        ):

            if str(active.get("status", "")).lower() == "playing":
                logger.info(
                    "Playback continues after track exit: "
                    "track=%s zone=%s",
                    track_id,
                    zone_id,
                )
                return

            # Remove this request's preload reference first.
            self.video_preloader.cancel_preload(
                track_id,
                zone_id,
            )

            self.playback_controller.release_active_request(
                track_id,
                zone_id,
            )

            logger.info(
                "Active starting request released: "
                "track=%s zone=%s",
                track_id,
                zone_id,
            )

            self._try_start_active_playback()
            return

        # No matching active request: cancel pending request.
        cancelled = (
            self.playback_controller.cancel_playback_request(
                track_id,
                zone_id,
            )
        )

        if cancelled:
            browser_output.withdraw(track_id, zone_id)
            logger.info(
                "Pending playback cancelled: "
                "track=%s zone=%s",
                track_id,
                zone_id,
            )

    def _handle_zone_exit(self, track_id, zone_id):
        """Handle confirmed exit from an actual zone."""

        self._record_leave(track_id, zone_id)
        self._cancel_track_playback(
            track_id,
            zone_id,
        )

    def _handle_track_lost(self, track_id, zone_id):
        """Clean up requests belonging to a lost track."""

        self._record_leave(track_id, zone_id)
        self._cancel_track_playback(
            track_id,
            zone_id,
        )

        assignment = self.preload_assignments.pop(
            track_id,
            None,
        )

        if assignment is not None:
            self.video_preloader.cancel_preload(
                track_id,
                assignment["zone_id"],
            )

        logger.warning(
            "Track lost: track=%s zone=%s",
            track_id,
            zone_id,
        )

    # ========================================================
    # PLAYBACK START
    # ========================================================

    def _current_output(self):
        """Output the queue should use now: pinned while a video is active."""
        if (
            self._active_output is not None
            and self.playback_controller.get_active_request() is not None
        ):
            return self._active_output
        self._active_output = None
        now = time.monotonic()
        if self._output_mode_cache is None or now - self._output_mode_read_at >= 1.0:
            try:
                mode = display_manager.get_status()["video_output_mode"]
                self._output_mode_cache = "browser" if mode == "browser" else "gstreamer"
            except Exception:
                logger.exception("Could not read the video output mode.")
                if self._output_mode_cache is None:
                    self._output_mode_cache = "browser"
            self._output_mode_read_at = now
        return self._output_mode_cache

    def _fail_request(self, track_id, zone_id, reason):
        """Fail a queued request so it can no longer block the queue."""
        if zone_id == self.IDLE_ZONE_ID:
            # Back off instead of retrying the idle screen every few seconds.
            self._idle_suppressed_until = time.monotonic() + 60.0
            logger.warning("Idle screen could not start (%s); retrying in 60 s.", reason)
            self.playback_controller.confirm_failed(track_id, zone_id, reason=reason)
            if self._start_attempt and self._start_attempt["key"] == (track_id, zone_id):
                self._start_attempt = None
            return
        if self.playback_controller.confirm_failed(track_id, zone_id, reason=reason):
            self.playback_error_count += 1
            self.last_playback_event = "ERROR"
            logger.error(
                "Playback request removed from queue: track=%s zone=%s: %s",
                track_id, zone_id, reason,
            )
        try:
            self.video_preloader.cancel_preload(track_id, zone_id)
        except Exception:
            logger.exception("Unable to cancel preload for failed request.")
        if self._start_attempt and self._start_attempt["key"] == (track_id, zone_id):
            self._start_attempt = None

    def _try_start_active_playback(self):
        """Start the highest-priority queued request when the output is idle.

        An already-playing request is never interrupted here. A request that
        cannot be started within its timeout is failed so that it cannot
        block every request queued behind it.
        """
        try:
            self._manage_idle()
        except Exception:
            logger.exception("Idle screen management failed.")

        active = self.playback_controller.get_active_request()
        if active is not None:
            return active.get("status") == "playing"

        output = self._current_output()
        now = time.monotonic()

        if output == "browser":
            return self._try_start_browser(now)

        # GStreamer output. Withdraw any browser hand-off left from before
        # HDMI came back, so the same request is not played twice.
        stale = browser_output.current()
        if stale is not None:
            browser_output.withdraw(stale["track_id"], stale["zone_id"])

        request = self.playback_controller.get_next_request()
        if request is None:
            self._start_attempt = None
            return False

        track_id = request["track_id"]
        zone_id = request["zone_id"]
        video_path = request["video_path"]
        key = (track_id, zone_id)

        if self._start_attempt is None or self._start_attempt["key"] != key:
            self._start_attempt = {"key": key, "since": now, "last_try": None}
        attempt = self._start_attempt

        timeout = float(getattr(settings, "PLAYBACK_START_TIMEOUT_S", 15.0))
        if now - attempt["since"] > timeout:
            self._fail_request(
                track_id, zone_id,
                f"Could not start within {timeout:.0f} s "
                f"({self.video_preloader.last_error or 'video not ready'})",
            )
            return False

        # Throttle retries: each failed attempt may rebuild a GStreamer
        # pipeline; previously this ran every loop iteration (~20 Hz).
        if attempt["last_try"] is not None and now - attempt["last_try"] < 0.5:
            return False
        attempt["last_try"] = now

        if not Path(str(video_path)).is_file():
            self._fail_request(track_id, zone_id, f"Video file not found: {video_path}")
            return False

        prepared = self.video_preloader.prepare_for_playback(
            track_id, zone_id, video_path
        )
        if not prepared or not self.video_preloader.is_ready(video_path):
            return False

        self.video_preloader.set_next_image_duration(request.get("image_duration_s"))
        started = self.video_preloader.play_preloaded(track_id, zone_id)
        if not started:
            logger.warning(
                "Playback could not start yet: track=%s zone=%s path=%s",
                track_id, zone_id, video_path,
            )
            return False

        confirmed = self.playback_controller.confirm_started(track_id, zone_id)
        if not confirmed:
            logger.error(
                "Player started but controller could not activate "
                "track=%s zone=%s; stopping unmanaged playback.",
                track_id, zone_id,
            )
            self.video_preloader.stop_playback()
            return False

        self._active_output = "gstreamer"
        self._start_attempt = None
        self._record_trigger_timing(
            self.playback_controller.get_active_request(),
            shown_at=time.time(),
            output="gstreamer",
            shown_source="player-playing",
        )
        logger.info(
            "Playback started: track=%s zone=%s priority=%s path=%s",
            track_id, zone_id, request.get("priority"), video_path,
        )
        return True

    def _try_start_browser(self, now):
        """Offer the queue head to the public display page."""
        timeout = float(getattr(settings, "BROWSER_START_TIMEOUT_S", 20.0))

        # A hand-off the page never confirmed (tab closed, autoplay blocked
        # with nobody to tap, MP4 failed to download) used to block the queue
        # forever. Fail it after the timeout.
        current = browser_output.current()
        if current is not None and now - current.get("offered_at", now) > timeout:
            browser_output.withdraw(current["track_id"], current["zone_id"])
            self._fail_request(
                current["track_id"], current["zone_id"],
                f"Public display did not start playback within {timeout:.0f} s",
            )
            current = None

        request = self.playback_controller.get_next_request()
        if request is None:
            return False

        if current is not None and (
            current["track_id"] != int(request["track_id"])
            or current["zone_id"] != str(request["zone_id"])
        ):
            # The page is still loading an earlier hand-off (e.g. a higher
            # priority request arrived meanwhile). Let it finish or time out.
            return False

        if not browser_output.offer(dict(request, loop=self._is_idle(request))):
            self._fail_request(
                request["track_id"], request["zone_id"],
                "Browser output could not load the MP4",
            )
            return False

        return True

    # ========================================================
    # VIDEO EVENT POLLING
    # ========================================================


    def _poll_video(self):
        """Check the active video output for playback events."""

        if self._current_output() == "browser":
            while True:
                event = browser_output.pop_event()
                if event is None:
                    break

                token = event["token"]
                track_id = event["track_id"]
                zone_id = event["zone_id"]
                kind = event["event"]

                if not browser_output.current_matches(token, track_id, zone_id):
                    continue

                if kind == "started":
                    already = self.playback_controller.get_active_request()
                    if (
                        already is not None
                        and already["track_id"] == track_id
                        and already["zone_id"] == zone_id
                    ):
                        # Repeated "started" (e.g. tap-to-start after an
                        # autoplay retry) for what is already playing.
                        self._active_output = "browser"
                    elif self.playback_controller.confirm_started(track_id, zone_id):
                        self._active_output = "browser"
                        self._record_browser_shown(event)
                    else:
                        browser_output.clear(token)
                        logger.error("Browser playback start was rejected.")

                elif kind == "ended":
                    browser_output.clear(token)
                    self._handle_playback_completion()

                elif kind in {"error", "stopped"}:
                    browser_output.clear(token)
                    reason = event.get("detail") or "Browser playback stopped"
                    active = self.playback_controller.get_active_request()
                    if active is not None and (
                        active.get("track_id") == track_id
                        and active.get("zone_id") == zone_id
                    ):
                        self._handle_playback_error(reason)
                    else:
                        # A browser can fail while the request is still pending,
                        # before the "started" event reaches ADM Core.
                        self.playback_controller.confirm_failed(
                            track_id, zone_id, reason=reason
                        )
                        self.last_playback_event = "ERROR"

            # Watchdog: a playing browser video whose page has gone away
            # (tab closed, browser crash, network loss) never sends "ended",
            # which used to hold the queue forever.
            active = self.playback_controller.get_active_request()
            if active is not None and self._active_output == "browser":
                heartbeat = float(getattr(settings, "BROWSER_HEARTBEAT_TIMEOUT_S", 10.0))
                silent = browser_output.seconds_since_display_poll()
                if silent > heartbeat or browser_output.current() is None:
                    browser_output.clear()
                    self._handle_playback_error(
                        "Public display stopped responding during playback"
                        if silent > heartbeat
                        else "Browser hand-off lost during playback"
                    )
                    return

            self._try_start_active_playback()
            return

        player = self.video_preloader.get_player()

        if player is None:
            self._try_start_active_playback()
            return

        try:
            result = player.poll()

            if isinstance(result, dict):
                if result.get("error"):
                    self._handle_playback_error(str(result["error"]))
                    return
                if result.get("eos"):
                    active = self.playback_controller.get_active_request()
                    if (
                        self._is_idle(active)
                        and not any(
                            not self._is_idle(r)
                            for r in self.playback_controller.get_pending_requests()
                        )
                        and player.restart_loop()
                    ):
                        return  # idle video loops seamlessly
                    self._handle_playback_completion()
                    return


        except Exception:
            logger.exception(
                "Error while polling the video player."
            )

            self._handle_playback_error(
                "Exception while polling GStreamer."
            )

        self._try_start_active_playback()

    # ========================================================
    # PLAYBACK COMPLETION AND FAILURE
    # ========================================================

    def _handle_playback_completion(self):
        """Release completed playback and advance the queue."""

        active = (
            self.playback_controller.get_active_request()
        )

        if active is None:
            return

        logger.info(
            "Video reached end of stream: zone=%s",
            active["zone_id"],
        )

        if not self._is_idle(active):
            self._record(
                "play_completed",
                media=Path(str(active.get("video_path", ""))).name,
                source=self._request_source(active),
                zone_id=active["zone_id"],
            )

        # Release the GStreamer pipeline first.
        self.video_preloader.finish_playback(prepare_next=False)

        next_request = (
            self.playback_controller.complete_playback(
                active["track_id"],
                active["zone_id"],
            )
        )

        self.last_playback_event = "COMPLETED"
        self._active_output = None

        if next_request is not None:
            logger.info(
                "Next playback request activated: zone=%s",
                next_request["zone_id"],
            )

        self._try_start_active_playback()

    def _handle_playback_error(self, error):
        """Handle a failed GStreamer playback request."""

        active = (
            self.playback_controller.get_active_request()
        )

        if active is None:
            return

        logger.error(
            "Playback error in zone %s: %s",
            active["zone_id"],
            error,
        )

        self.playback_error_count += 1

        if self._is_idle(active):
            self._idle_suppressed_until = time.monotonic() + 60.0

        self._record(
            "play_failed",
            media=Path(str(active.get("video_path", ""))).name,
            source=self._request_source(active),
            zone_id=active["zone_id"],
            reason=str(error)[:200],
        )

        self.video_preloader.finish_playback(prepare_next=False)

        # The failed request is the *active* one. confirm_failed() only
        # removes pending requests, so the active request was never cleared
        # and the queue stopped permanently after any playback error.
        self.playback_controller.fail_active(
            active["track_id"],
            active["zone_id"],
            reason=error,
        )

        self.last_playback_event = "ERROR"
        self._active_output = None

        self._try_start_active_playback()

    # ========================================================
    # APPLICATION STATUS
    # ========================================================

    def get_status(self):
        """Return a summary of the application state."""

        active_request = (
            self.playback_controller.get_active_request()
        )

        scan_age = None

        if self.last_scan_received_time is not None:
            scan_age = max(
                0.0,
                time.monotonic()
                - self.last_scan_received_time,
            )

        lidar_status = (
            self.lidar_node.get_status()
            if self.lidar_node is not None
            else {}
        )

        return {
            "running": self.running,
            "initialised": self.initialised,
            "calibration": self.scene_calibration.get_status(),

            "site": (
                self.zone_manager.get_site_information()
            ),

            "lidar": {
                "receiving": (
                    self.lidar_node.is_receiving_scans()
                    if self.lidar_node is not None
                    else False
                ),
                "scan_count": (
                    self.lidar_node.get_scan_count()
                    if self.lidar_node is not None
                    else 0
                ),
                "scan_rate_hz": lidar_status.get(
                    "scan_rate_hz",
                    0.0,
                ),
                "bridge_running": lidar_status.get(
                    "bridge_running",
                    False,
                ),
                "scan_age_seconds": scan_age,
                "queue_size": self.scan_queue.qsize(),
                "dropped_scans": self.dropped_scan_count,
                "recovery_status": self._recovery_status,
                "recovery_message": self._recovery_message,
                "recovery_attempts": self._recovery_attempts,
                "recovery_in_progress": self._recovery_in_progress,
            },

            "detection": {
                "processed_scans": (
                    self.scan_processor.processed_scan_count
                ),
                "rejected_scans": (
                    self.scan_processor.rejected_scan_count
                ),
                "active_tracks": len(self.latest_tracks),
            },

            "zones": {
                "zone_count": (
                    self.zone_manager.get_zone_count()
                ),
                "occupancy": (
                    self.zone_monitor.get_all_occupancy()
                ),
            },

            "playback": (
                self.playback_controller.get_status()
            ),

            "video": (
                self.video_preloader.get_status()
            ),

            "playback_errors": self.playback_error_count,
            "last_playback_event": self.last_playback_event,
            "active_request": active_request,
        }

    # ========================================================
    # APPLICATION STOP
    # ========================================================

    def stop(self):
        """Stop the SDK bridge and release application resources."""

        self.running = False

        recovery_thread = self._recovery_thread
        if recovery_thread is not None and recovery_thread.is_alive():
            recovery_thread.join(timeout=2.0)

        logger.info(
            "Stopping ADM Interactive Display..."
        )

        # Stop the bridge first so no new scans are received.
        try:
            if self.lidar_node is not None:
                self.lidar_node.stop()
                self.lidar_node = None

        except Exception:
            logger.exception(
                "Error stopping LiDAR SDK interface."
            )

        # Remove pending scans.
        try:
            self._clear_scan_queue()

        except Exception:
            logger.exception(
                "Error clearing LiDAR scan queue."
            )

        # Release video resources.
        try:
            browser_output.clear()
            self.video_preloader.close()

        except Exception:
            logger.exception(
                "Error closing video preloader."
            )

        # Reset application state.
        try:
            self.playback_controller.reset()
            self.zone_monitor.reset()
            self.buffer_manager.reset()
            self.object_tracker.reset()

            self.preload_assignments.clear()
            self.latest_tracks.clear()
            self._active_output = None
            self._start_attempt = None
            self._tracking_paused = False

            self.last_scan_result = None
            self.last_scan_received_time = None

        except Exception:
            logger.exception(
                "Error resetting application state."
            )

        self.initialised = False

        logger.info(
            "ADM Interactive Display stopped."
        )

    # ========================================================
    # MAIN EVENT LOOP
    # ========================================================

    def run(self):
        """
        Run the ADM event loop.

        The LiDAR reader thread places scans in the queue.
        This main thread processes scans and polls video playback.

        One scan is processed per loop iteration so video polling
        remains responsive.
        """

        try:
            self.start()

            if not self.running:
                return

            logger.info(
                "ADM main event loop started."
            )

            consecutive_errors = 0
            while self.running:
                try:
                    self._run_one_cycle()
                    consecutive_errors = 0
                except Exception:
                    # FR12: one unexpected error must not stop the display.
                    consecutive_errors += 1
                    logger.exception(
                        "Error in ADM main loop (continuing, %d in a row).",
                        consecutive_errors,
                    )
                    if consecutive_errors >= 50:
                        # Persistently failing: exit so the supervisor
                        # restarts ADM from a clean state.
                        logger.critical("ADM main loop failing repeatedly; restarting ADM.")
                        break
                    time.sleep(0.1)
        except KeyboardInterrupt:
            logger.info(
                "ADM application interrupted by user."
            )
        except Exception:
            logger.exception(
                "Unexpected error in ADM main event loop."
            )
        finally:
            self.stop()

    def _run_one_cycle(self):
        """One loop iteration: recovery check, one scan, adverts, video."""
        self._check_lidar_recovery()

        # Wait briefly for a scan, without blocking video event polling
        # for an extended period.
        try:
            scan_data = self.scan_queue.get(timeout=0.05)
        except queue.Empty:
            scan_data = None

        if scan_data is not None:
            try:
                # Scans that arrive during bridge recovery are discarded,
                # but must still be marked done.
                if not self._recovery_in_progress:
                    self.process_scan(scan_data)
                    self.scans_processed += 1
            finally:
                self.scan_queue.task_done()

        if self.running:
            try:
                self.ad_scheduler.poll()
            except Exception:
                logger.exception("Scheduled advertisement check failed.")
            self._poll_video()

        self._log_status()

    def _log_status(self):
        """One summary line every RUNTIME_STATUS_INTERVAL_S (7.2.1 timeline)."""
        interval = float(getattr(settings, "RUNTIME_STATUS_INTERVAL_S", 10.0))
        now = time.monotonic()
        if interval <= 0:
            return
        if not self._status_logged_at:
            # First cycle: start the measurement period, log nothing yet.
            self._status_logged_at = now
            self._status_scans_at_last = self.scans_processed
            return
        if now - self._status_logged_at < interval:
            return
        elapsed = now - self._status_logged_at
        self._status_logged_at = now
        try:
            scans = self.scans_processed - self._status_scans_at_last
            self._status_scans_at_last = self.scans_processed
            pc = self.playback_controller
            active = pc.get_active_request()
            status = pc.get_status()
            on_screen = "nothing"
            if active:
                on_screen = (
                    f"{self._request_source(active)}:"
                    f"{Path(str(active.get('video_path', ''))).name}"
                )
            try:
                calibration = self.scene_calibration.get_status().get("status", "?")
            except Exception:
                calibration = "?"
            logger.info(
                "Status: scans %.1f/s, scan queue %d, dropped %d, tracks %d, "
                "calibration %s, output %s, showing %s, waiting %d, "
                "played %d, failed %d, memory %d MB",
                scans / elapsed if elapsed > 0 else 0.0,
                self.scan_queue.qsize(),
                self.dropped_scan_count,
                len(self.latest_tracks),
                calibration,
                self._active_output or self._output_mode_cache or "?",
                on_screen,
                len(pc.get_pending_requests()),
                status.get("completed_count", 0),
                status.get("failed_count", 0),
                _resident_memory_mb(),
            )
        except Exception:
            logger.exception("Status line failed.")


def _resident_memory_mb():
    """Current memory use of this process in MB (Linux), or -1."""
    try:
        with open("/proc/self/statm", encoding="ascii") as handle:
            pages = int(handle.read().split()[1])
        import resource
        return int(pages * resource.getpagesize() / (1024 * 1024))
    except (OSError, ValueError, IndexError):
        return -1


# ============================================================
# ENTRY POINT
# ============================================================

def main():
    """Start the ADM Interactive Display application."""

    from utils.logger import setup_logger
    setup_logger()

    application = ADMApplication()

    def handle_shutdown_signal(signum, frame):
        logger.info(
            "Shutdown signal received: %s",
            signum,
        )

        application.running = False

    signal.signal(
        signal.SIGINT,
        handle_shutdown_signal,
    )

    signal.signal(
        signal.SIGTERM,
        handle_shutdown_signal,
    )

    application.run()


if __name__ == "__main__":
    main()
