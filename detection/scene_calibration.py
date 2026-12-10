"""Site-specific LiDAR static-scene calibration and sensor-pose recovery.

The reference map is built from repeated scans and persisted per site. Runtime
alignment uses a small, deterministic 2-D point-to-point ICP implementation;
low-confidence alignment is never silently accepted.
"""
from __future__ import annotations

import json
import logging
import math
import threading
import time
from pathlib import Path
from typing import Any

import numpy as np

from config import settings
from utils.durable_write import write_text_durable

log = logging.getLogger("ADM.SceneCalibration")


class SceneCalibration:
    def __init__(self, site_id: str):
        self.site_id = str(site_id)
        self.path = Path(settings.SITES_DIR) / self.site_id / "calibration.json"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self.required_scans = int(getattr(settings, "CALIBRATION_SCANS", 10))
        # Share of calibration scans in which a spot must be seen to become
        # part of the room map. Thin objects (chair and desk legs) are hit on
        # only some scans; leaving them out makes them appear as visitors.
        self.min_presence = float(getattr(settings, "CALIBRATION_MIN_PRESENCE", 0.6))
        self.cell = float(getattr(settings, "CALIBRATION_GRID_M", 0.08))
        self.static_radius = float(getattr(settings, "CALIBRATION_STATIC_RADIUS_M", 0.13))
        self.max_alignment_error = float(getattr(settings, "CALIBRATION_MAX_ALIGNMENT_ERROR_M", 0.22))
        self.samples: list[np.ndarray] = []
        self.completed_scans = 0
        self.initial_capture_started = False
        self.map_image_path = self.path.with_name("calibration_map.svg")
        self.reference = np.empty((0, 2), dtype=float)
        self.rotation = 0.0
        self.translation = np.zeros(2, dtype=float)
        self.status = "uncalibrated"
        self.reason = "No site calibration file exists."
        self.scans_since_alignment = 0
        self.drift_count = 0
        self.alignment_error = None
        self.last_calibration_time = None
        self.force_alignment = False
        # Robustness (FR7, FR12): give up only after sustained failure, and
        # keep re-checking afterwards so a disturbed sensor recovers by itself.
        self.lost_after_s = float(getattr(settings, "CALIBRATION_LOST_AFTER_S", 15.0))
        self.recovery_interval_s = float(getattr(settings, "CALIBRATION_RECOVERY_INTERVAL_S", 3.0))
        self.retry_interval_s = float(getattr(settings, "CALIBRATION_RETRY_INTERVAL_S", 0.5))
        self._failing_since = None
        self._next_recovery_at = 0.0
        self._next_retry_at = 0.0
        self._load()

    def _load(self):
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if data.get("site_id") != self.site_id:
                raise ValueError("Site ID does not match calibration file")
            pts = np.asarray(data.get("reference_points", []), dtype=float)
            if pts.ndim != 2 or pts.shape[1] != 2 or len(pts) < 30:
                raise ValueError("Calibration map is incomplete")
            self.reference = pts
            self.rotation = float(data.get("rotation_rad", 0.0))
            self.translation = np.asarray(data.get("translation", [0.0, 0.0]), dtype=float)
            if self.translation.shape != (2,):
                raise ValueError("Invalid saved transform")
            # Do not trust the previous sensor pose after a Pi reboot: the
            # sensor may have been physically moved while powered off.
            self.status = "localising"
            self.reason = "Saved site map loaded. Verifying current sensor pose before visitor tracking."
            self.force_alignment = True
            self.last_calibration_time = data.get("created_at")
            self.completed_scans = self.required_scans
            try:
                self._write_map_preview()
            except Exception:
                log.exception("Could not generate calibration map preview for site %s", self.site_id)
        except FileNotFoundError:
            pass
        except Exception as exc:
            self.status = "recalibration_required"
            self.reason = f"Saved calibration could not be loaded: {exc}"
            log.exception("Invalid calibration for site %s", self.site_id)

    @staticmethod
    def _transform(points: np.ndarray, angle: float, translation: np.ndarray) -> np.ndarray:
        c, s = math.cos(angle), math.sin(angle)
        r = np.array([[c, -s], [s, c]], dtype=float)
        return points @ r.T + translation

    def _nearest(self, source: np.ndarray, target: np.ndarray):
        # Bound memory and CPU on Raspberry Pi by deterministic point sampling.
        src = source[::max(1, len(source)//140)]
        tgt = self.reference[::max(1, len(self.reference)//1600)]
        delta = src[:, None, :] - tgt[None, :, :]
        d2 = np.einsum("ijk,ijk->ij", delta, delta)
        idx = np.argmin(d2, axis=1)
        return src, tgt[idx], np.sqrt(d2[np.arange(len(src)), idx])

    def _icp(self, points: np.ndarray):
        if len(points) < 30 or len(self.reference) < 30:
            return None
        # First try the current pose: the sensor has usually not moved, and a
        # global search started from centroids can converge to a wrong pose in
        # rooms where the sensor is near a wall (the scan's and the map's
        # centres of mass differ).
        start_t = np.asarray(self.translation, dtype=float)
        result = self._refine(points, self.rotation, start_t)
        if result is not None:
            # Accept only a small correction: a large jump from the current
            # pose (e.g. one wall slid along another) is not trustworthy here
            # and is left to the global search below.
            turn = abs(math.remainder(float(result[0]) - self.rotation, 2 * math.pi))
            shift = float(np.linalg.norm(np.asarray(result[1]) - start_t))
            if turn <= math.radians(20) and shift <= 0.5:
                return result
        # Global search for a sensor that has been moved or turned.
        src0 = points[::max(1, len(points)//140)]
        ref0 = self.reference[::max(1, len(self.reference)//1600)]
        best = None
        # Coarse 15-degree hypotheses cover the full circle; refinement below.
        for deg in range(-180, 180, 15):
            a = math.radians(deg)
            c, s = math.cos(a), math.sin(a)
            r = np.array([[c, -s], [s, c]])
            t = ref0.mean(axis=0) - src0.mean(axis=0) @ r.T
            moved = self._transform(src0, a, t)
            delta = moved[:, None, :] - ref0[None, :, :]
            d2 = np.einsum("ijk,ijk->ij", delta, delta)
            err = float(np.median(np.sqrt(np.min(d2, axis=1))))
            if best is None or err < best[0]:
                best = (err, a, t)
        _, angle, trans = best
        return self._refine(points, angle, trans)

    def _refine(self, points: np.ndarray, angle: float, trans: np.ndarray):
        """Iterative closest point from a starting pose; None if it does not fit."""
        trans = np.asarray(trans, dtype=float)
        for _ in range(8):
            moved = self._transform(points, angle, trans)
            src, dst, distances = self._nearest(moved, self.reference)
            keep = distances <= max(self.max_alignment_error, float(np.quantile(distances, .70)))
            src, dst = src[keep], dst[keep]
            if len(src) < 25:
                return None
            cs, cd = src.mean(axis=0), dst.mean(axis=0)
            u, _, vt = np.linalg.svd((src-cs).T @ (dst-cd))
            rr = vt.T @ u.T
            if np.linalg.det(rr) < 0:
                vt[-1, :] *= -1
                rr = vt.T @ u.T
            da = math.atan2(rr[1, 0], rr[0, 0])
            dt = cd - cs @ rr.T
            # Compose the incremental transform with the existing transform.
            angle += da
            trans = trans @ rr.T + dt
        moved = self._transform(points, angle, trans)
        _, _, distances = self._nearest(moved, self.reference)
        median = float(np.median(distances))
        inlier = float(np.mean(distances < self.max_alignment_error))
        if median > self.max_alignment_error or inlier < 0.30:
            return None
        return angle, trans, median, inlier

    def _write_map_preview(self):
        """Write a lightweight SVG visualisation of the saved XY reference map."""
        if len(self.reference) < 1:
            return

        width, height, margin = 900, 650, 45
        xs = self.reference[:, 0]
        ys = self.reference[:, 1]
        xmin, xmax = float(xs.min()), float(xs.max())
        ymin, ymax = float(ys.min()), float(ys.max())
        xspan = max(xmax - xmin, 0.1)
        yspan = max(ymax - ymin, 0.1)
        scale = min(
            (width - 2 * margin) / xspan,
            (height - 2 * margin) / yspan,
        )
        draw_w, draw_h = xspan * scale, yspan * scale
        left = (width - draw_w) / 2
        top = (height - draw_h) / 2

        circles = []
        for x, y in self.reference:
            px = left + (float(x) - xmin) * scale
            py = height - (top + (float(y) - ymin) * scale)
            circles.append(
                f'<circle cx="{px:.2f}" cy="{py:.2f}" r="2.1" '
                f'fill="#38bdf8" opacity="0.82"/>'
            )

        svg = (
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            f'<svg xmlns="http://www.w3.org/2000/svg" '
            f'width="{width}" height="{height}" viewBox="0 0 {width} {height}">\n'
            '<rect width="100%" height="100%" fill="#0b1722"/>\n'
            '<g stroke="#263746" stroke-width="1" opacity="0.8">'
            f'<path d="M {margin} {height/2:.0f} H {width-margin}"/>'
            f'<path d="M {width/2:.0f} {margin} V {height-margin}"/>'
            '</g>\n'
            '<g>' + ''.join(circles) + '</g>\n'
            f'<text x="{margin}" y="25" fill="#e5eef5" '
            'font-family="sans-serif" font-size="17">'
            f'Site reference map — {self.site_id}</text>\n'
            f'<text x="{margin}" y="{height-15}" fill="#9fb3c2" '
            'font-family="sans-serif" font-size="12">'
            f'{len(self.reference)} reference points · XY coordinates in metres</text>\n'
            '</svg>\n'
        )
        write_text_durable(self.map_image_path, svg)

    def _save(self):
        payload = {
            "schema_version": 1,
            "site_id": self.site_id,
            "created_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "method": "10-scan persistent occupancy map; 2-D ICP pose alignment",
            "grid_size_m": self.cell,
            "reference_points": self.reference.round(4).tolist(),
            "rotation_rad": self.rotation,
            "translation": self.translation.round(4).tolist(),
        }
        write_text_durable(self.path, json.dumps(payload, indent=2))
        self.last_calibration_time = payload["created_at"]
        try:
            self._write_map_preview()
        except Exception:
            log.exception("Could not generate calibration map preview for site %s", self.site_id)

    def start_initial_calibration(self):
        """Explicitly start a new site's clear-room reference-map capture."""
        with self.lock:
            if len(self.reference) >= 30:
                raise ValueError(
                    "A saved room map already exists. Use sensor realignment instead."
                )
            self.samples.clear()
            self.completed_scans = 0
            self.initial_capture_started = True
            self.force_alignment = False
            self.status = "calibrating"
            self.reason = (
                "Initial room calibration started. Keep the detection area empty "
                f"while {self.required_scans} LiDAR scans are collected."
            )
            return self.get_status()

    def _alignment_failed(self, now: float, recovering: bool) -> None:
        """Record a failed alignment; give up only after sustained failure."""
        self.drift_count += 1
        self.force_alignment = True
        if recovering:
            return  # stay in recalibration_required; the next check is scheduled
        if self._failing_since is None:
            self._failing_since = now
        failing_for = now - self._failing_since
        if failing_for >= self.lost_after_s and self.drift_count >= 15:
            self.status = "recalibration_required"
            self._next_recovery_at = now + self.recovery_interval_s
            self.reason = (
                "Sensor could not be localised against the saved room map for "
                f"{self.lost_after_s:.0f} s. Visitor triggers are paused; the system keeps "
                "re-checking and resumes by itself if the room matches again. If the sensor "
                "was moved, use Realign, or Replace Room Map and recalibrate. Zones are preserved."
            )
            log.warning("Sensor could not be localised for %.0f s; recalibration required.", failing_for)
        else:
            self.status = "aligning"
            self.reason = (
                "Sensor pose not yet confirmed against the saved room map "
                f"({failing_for:.0f} s); visitor triggers are paused."
            )

    def replace_map(self):
        """Set the saved room map aside so a new initial calibration can run.

        The old files are kept beside the new ones (calibration.json.replaced-<time>),
        and zones are not changed.
        """
        stamp = time.strftime("%Y%m%d-%H%M%S")
        with self.lock:
            for path in (self.path, self.map_image_path):
                if path.exists():
                    path.rename(path.with_name(f"{path.name}.replaced-{stamp}"))
            self.reference = np.empty((0, 2), dtype=float)
            self.rotation = 0.0
            self.translation = np.zeros(2, dtype=float)
            self.samples.clear()
            self.completed_scans = 0
            self.initial_capture_started = False
            self.force_alignment = False
            self.drift_count = 0
            self.alignment_error = None
            self._failing_since = None
            self.status = "uncalibrated"
            self.reason = ("Room map replaced. Clear the room and start initial room calibration. "
                           "Zones are unchanged; check them in Zone View afterwards.")
            log.info("Room map for site %s set aside (replaced-%s).", self.site_id, stamp)
            return self.get_status()

    def request_calibration(self, mode: str = "realign"):
        """Request pose realignment without replacing the site's reference map.

        The site map and zone coordinate frame are preserved. A new background
        map must not be created implicitly because doing so could invalidate
        every configured zone polygon.
        """
        if mode not in ("realign", "relocalise"):
            raise ValueError("Only safe pose realignment is supported.")
        with self.lock:
            if len(self.reference) < 30:
                raise ValueError(
                    "No saved room map exists. Complete initial room calibration first."
                )
            self.samples.clear()
            self.initial_capture_started = False
            self.force_alignment = True
            self.status = "aligning"
            self.reason = "Realigning the moved sensor against the saved site map. Keep the room as clear as practical."
            self.drift_count = 0
            self.scans_since_alignment = 0
            self._failing_since = None
            return self.get_status()

    def observe(self, points: Any, scene_clear: bool = True):
        """Collect a clear-scene sample if no valid map exists."""
        arr = np.asarray(points, dtype=float)
        if arr.ndim != 2 or arr.shape[1] != 2:
            return
        with self.lock:
            if (
                len(self.reference) >= 30
                or not self.initial_capture_started
                or self.status != "calibrating"
            ):
                return
            if not scene_clear:
                if self.status == "calibrating":
                    self.samples.clear()
                    self.completed_scans = 0
                    self.reason = (
                        "Foreground candidate detected. Capture reset; "
                        "waiting for an empty room."
                    )
                return
            if len(arr) < 30:
                return
            self.samples.append(arr[::max(1, len(arr)//600)].copy())
            self.completed_scans = len(self.samples)
            self.status = "calibrating"
            self.reason = f"Collecting clear-scene scans: {len(self.samples)}/{self.required_scans}."
            if len(self.samples) < self.required_scans:
                return
            # A grid cell is static only if observed in at least 60% of scans.
            counts: dict[tuple[int, int], list[np.ndarray]] = {}
            for scan in self.samples[-self.required_scans:]:
                seen = set()
                for p in scan:
                    key = (int(math.floor(p[0]/self.cell)), int(math.floor(p[1]/self.cell)))
                    if key not in seen:
                        counts.setdefault(key, []).append(p)
                        seen.add(key)
            threshold = max(3, math.ceil(self.required_scans * self.min_presence))
            cells = [np.mean(v, axis=0) for v in counts.values() if len(v) >= threshold]
            if len(cells) < 30:
                self.samples.clear()
                self.status = "recalibration_required"
                self.reason = "Not enough persistent room geometry. Keep the room clear and retry calibration."
                return
            self.reference = np.asarray(cells, dtype=float)
            self.rotation = 0.0
            self.translation = np.zeros(2, dtype=float)
            self._save()
            self.samples.clear()
            self.completed_scans = self.required_scans
            self.initial_capture_started = False
            self.force_alignment = True
            self.status = "localising"
            self.reason = (
                "Initial room reference map saved. Verifying the sensor pose "
                "against the new map before enabling visitor tracking and zone triggers."
            )
            log.info("Calibrated site %s with %d static cells", self.site_id, len(self.reference))

    def process_points(self, points: Any) -> np.ndarray:
        """Localise scan in the saved site frame, then mask static returns.

        Until pose confidence is established, return an empty scan so that
        unlocalised measurements cannot trigger zone playback.
        """
        arr = np.asarray(points, dtype=float)
        if arr.ndim != 2 or arr.shape[1] != 2 or not len(arr):
            return np.empty((0, 2), dtype=float)

        with self.lock:
            if len(self.reference) < 30 and self.status in ("uncalibrated", "calibrating"):
                # Pass raw points to geometric detection so calibration can
                # avoid learning while a visitor is in the room. Main runtime
                # separately suppresses all zone triggers until calibration.
                return arr
            now = time.monotonic()
            recovering = self.status == "recalibration_required"
            if recovering:
                # Keep trying, at a low rate: if the sensor was only disturbed
                # (touched, lifted, briefly blocked) the room will match again.
                if len(self.reference) < 30 or now < self._next_recovery_at:
                    return np.empty((0, 2), dtype=float)
                self._next_recovery_at = now + self.recovery_interval_s

            self.scans_since_alignment += 1
            must_align = (
                recovering
                or self.status in ("localising", "aligning")
                or self.force_alignment
                or self.scans_since_alignment >= 10
            )

            aligned = self._transform(arr, self.rotation, self.translation)
            if not must_align:
                sample = aligned[::max(1, len(aligned)//100)]
                _, _, dist = self._nearest(sample, self.reference)
                residual = float(np.median(dist)) if len(dist) else 999.0
                must_align = residual > self.max_alignment_error

            if must_align and not recovering and self._failing_since is not None:
                # Already failing: retry at a limited rate (CPU on the Pi).
                if now < self._next_retry_at:
                    return np.empty((0, 2), dtype=float)
                self._next_retry_at = now + self.retry_interval_s

            if must_align:
                estimate = self._icp(arr)
                self.scans_since_alignment = 0
                # Require both a low residual and a useful proportion of
                # reference overlap before committing the new transform.
                if (estimate is None
                        or estimate[2] > self.max_alignment_error
                        or estimate[3] < 0.30):
                    self._alignment_failed(now, recovering)
                    return np.empty((0, 2), dtype=float)

                angle, translation, error, overlap = estimate

                new_translation = np.asarray(translation, dtype=float)
                # Persist only when the pose was (re)established or has moved
                # noticeably. Periodic drift checks run roughly once a second
                # and must not rewrite calibration.json / the SVG each time
                # (SD-card wear and CPU on the Pi).
                pose_changed = (
                    abs(math.remainder(float(angle) - self.rotation, 2 * math.pi)) > math.radians(1.0)
                    or float(np.linalg.norm(new_translation - self.translation)) > 0.02
                )
                was_ready = self.status == "ready"
                if recovering:
                    log.info("Sensor localised against the saved room map again; visitor tracking resumed.")
                self._failing_since = None
                self.rotation = float(angle)
                self.translation = new_translation
                self.alignment_error = float(error)
                self.drift_count = 0
                self.force_alignment = False
                self.status = "ready"
                self.reason = "Sensor pose confirmed against the saved site map. Site zones remain in their original coordinate frame."
                if pose_changed or not was_ready:
                    self._save()

            aligned = self._transform(arr, self.rotation, self.translation)
            ref = self.reference[::max(1, len(self.reference)//1800)]
            delta = aligned[:, None, :] - ref[None, :, :]
            d2 = np.einsum("ijk,ijk->ij", delta, delta)
            nearest = np.sqrt(np.min(d2, axis=1))
            # Everything not part of the room map is foreground, however few
            # points: a visitor 3 m away in dark clothing returns only 4-6.
            # (A former floor of max(8, 3% of the scan) discarded such
            # visitors entirely, so only the zone nearest the sensor
            # triggered.) Noise is rejected later by cluster size, point
            # count and movement confirmation.
            return aligned[nearest > self.static_radius]

    def get_status(self):
        with self.lock:
            return {
                "site_id": self.site_id,
                "status": self.status,
                "reason": self.reason,
                "reference_points": int(len(self.reference)),
                "calibration_scans_collected": (
                    len(self.samples) if self.initial_capture_started else self.completed_scans
                ),
                "initial_capture_started": self.initial_capture_started,
                "map_image": (
                    self.map_image_path.name if self.map_image_path.exists() else None
                ),
                "calibration_scans_required": self.required_scans,
                "alignment_error_m": self.alignment_error,
                "drift_count": self.drift_count,
                "last_calibration_time": self.last_calibration_time,
                "calibration_file": str(self.path),
                "localised": self.status == "ready",
                "zone_triggers_enabled": self.status == "ready",
                "pose_rotation_rad": self.rotation,
                "pose_translation_m": self.translation.round(4).tolist(),
            }
