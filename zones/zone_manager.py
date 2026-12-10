
"""
ADM Interactive Display
Zone Manager

Loads, validates, selects and manages site-specific
zone configurations.
"""

import copy
import json
import logging
import math
import re
import threading
import time

from pathlib import Path
from typing import Any

from config import settings
from utils.calculations import calculate_polygon_area

logger = logging.getLogger("ADM.Zones.ZoneManager")


class ZoneManager:
    """Manage site configurations and their detection zones."""

    def __init__(
        self,
        sites_directory: str | Path | None = None,
        default_site_id: str | None = None,
        site_id: str | None = None,
    ) -> None:
        self.sites_directory = Path(
            sites_directory or settings.SITES_DIR
        ).expanduser().resolve()

        self.default_site_id = (
            site_id or default_site_id or settings.DEFAULT_SITE_ID
        )

        self._lock = threading.RLock()
        # (mtime_ns, size) of site.json and zones.json when last loaded, so a
        # running ADM picks up edits made by the dashboard (a separate
        # ZoneManager instance) or by hand. Previously zones changed in the
        # Zone Editor had no effect until ADM was restarted.
        self._file_signature = None
        self.config_warning: str | None = None
        self._last_change_check = 0.0
        self._reload_error_logged = False
        self.current_site_id: str | None = None
        self.site_config: dict[str, Any] = {}
        self.zones: dict[str, dict[str, Any]] = {}

        self.sites_directory.mkdir(
            parents=True,
            exist_ok=True,
        )

        if self.default_site_id:
            self.select_site(self.default_site_id, recover=True)

    @staticmethod
    def _validate_site_id(site_id: str) -> str:
        """Validate a site identifier before using it as a path."""

        if not isinstance(site_id, str):
            raise ValueError(
                "Site ID must be a string."
            )

        site_id = site_id.strip()

        if not re.fullmatch(
            r"[A-Za-z0-9_-]{1,64}",
            site_id,
        ):
            raise ValueError(
                "Site ID may contain only letters, numbers, "
                "underscores and hyphens."
            )

        return site_id

    @staticmethod
    def _validate_polygon(
        points: Any,
    ) -> list[list[float]]:
        """Validate and normalise a polygon."""

        if not isinstance(points, list) or len(points) < 3:
            raise ValueError(
                "A zone polygon requires at least three points."
            )

        polygon = []

        for point in points:
            if not isinstance(point, (list, tuple)) or len(point) != 2:
                raise ValueError(
                    "Each polygon point must contain X and Y coordinates."
                )

            try:
                x = float(point[0])
                y = float(point[1])
            except (TypeError, ValueError, OverflowError) as exc:
                raise ValueError(
                    "Polygon coordinates must be numeric."
                ) from exc

            if not math.isfinite(x) or not math.isfinite(y):
                raise ValueError(
                    "Polygon coordinates must be finite."
                )

            polygon.append([x, y])

        if len({(point[0], point[1]) for point in polygon}) < 3:
            raise ValueError(
                "A polygon requires at least three distinct points."
            )

        area = calculate_polygon_area(polygon)

        if not math.isfinite(area) or area <= 1e-9:
            raise ValueError(
                "Zone polygon area must be greater than zero."
            )

        return polygon

    @staticmethod
    def _validate_buffer(
        buffer_distance: Any,
    ) -> float:
        """Validate a zone buffer distance."""

        try:
            distance = float(buffer_distance)
        except (TypeError, ValueError, OverflowError) as exc:
            raise ValueError(
                "Buffer distance must be numeric."
            ) from exc

        minimum = float(settings.MIN_BUFFER_DISTANCE_M)
        maximum = float(settings.MAX_BUFFER_DISTANCE_M)

        if not math.isfinite(distance):
            raise ValueError(
                "Buffer distance must be finite."
            )

        if distance < minimum or distance > maximum:
            raise ValueError(
                f"Buffer distance must be between "
                f"{minimum} m and {maximum} m."
            )

        return distance

    @staticmethod
    def _validate_priority(priority: Any) -> int:
        """Validate a zone playback priority."""

        if isinstance(priority, bool):
            raise ValueError(
                "Zone priority must be an integer."
            )

        try:
            value = int(priority)
        except (TypeError, ValueError, OverflowError) as exc:
            raise ValueError(
                "Zone priority must be an integer."
            ) from exc

        if value < 0:
            raise ValueError(
                "Zone priority cannot be negative."
            )

        return value

    def _site_directory(self, site_id: str) -> Path:
        """Return the validated site directory."""

        site_id = self._validate_site_id(site_id)
        directory = (
            self.sites_directory / site_id
        ).resolve()

        if directory.parent != self.sites_directory:
            raise ValueError(
                "Invalid site directory."
            )

        return directory

    def _site_file_paths(
        self,
        site_id: str,
    ) -> tuple[Path, Path]:
        """Return site and zone configuration paths."""

        directory = self._site_directory(site_id)

        return (
            directory / settings.SITE_CONFIG_FILENAME,
            directory / settings.ZONE_CONFIG_FILENAME,
        )

    @staticmethod
    def _read_json(path: Path) -> dict[str, Any]:
        """Read a JSON configuration file."""

        try:
            with path.open("r", encoding="utf-8") as file:
                data = json.load(file)
        except (OSError, json.JSONDecodeError) as exc:
            raise ValueError(
                f"Unable to read configuration file: {path}"
            ) from exc

        if not isinstance(data, dict):
            raise ValueError(
                f"Configuration must contain a JSON object: {path}"
            )

        return data

    @staticmethod
    def _atomic_write_json(
        path: Path,
        data: dict[str, Any],
    ) -> None:
        """Write JSON through a temporary file and replace."""

        temporary_path = path.with_suffix(
            path.suffix + ".tmp"
        )

        try:
            with temporary_path.open(
                "w",
                encoding="utf-8",
            ) as file:
                json.dump(
                    data,
                    file,
                    indent=4,
                    allow_nan=False,
                )
                file.write("\n")
                file.flush()

            temporary_path.replace(path)

        except (OSError, TypeError, ValueError):
            try:
                temporary_path.unlink(missing_ok=True)
            except OSError:
                logger.exception(
                    "Unable to remove temporary configuration file."
                )
            raise

    def _validate_media(
        self,
        media: Any,
    ) -> dict[str, str] | None:
        """Validate one media-library assignment."""

        if media is None or media == "":
            return None

        # Support legacy configurations that stored a video filename as a string.
        if isinstance(media, str):
            filename = media.strip()
            media_type = "video"
        elif isinstance(media, dict):
            filename = media.get("filename")
            media_type = media.get("type")
        else:
            raise ValueError(
                "Media must be an object containing filename and type, or null."
            )

        if not isinstance(filename, str) or not filename.strip():
            raise ValueError("Media filename is required.")

        filename = filename.strip()

        # Only filenames from the central media library are accepted.
        if Path(filename).name != filename or filename in (".", ".."):
            raise ValueError(
                "Media must be selected from the central media library."
            )

        extension = Path(filename).suffix.lower()
        video_extensions = settings.VIDEO_EXTENSIONS
        image_extensions = settings.IMAGE_EXTENSIONS

        if extension in video_extensions:
            expected_type = "video"
        elif extension in image_extensions:
            expected_type = "image"
        else:
            raise ValueError(
                f"Unsupported zone media format: {extension or 'no extension'}."
            )

        if media_type is None:
            media_type = expected_type

        if media_type not in ("video", "image"):
            raise ValueError("Media type must be 'video' or 'image'.")

        if media_type != expected_type:
            raise ValueError(
                f"Media type does not match the extension of '{filename}'."
            )

        media_root = Path(settings.VIDEO_DIR).resolve()
        media_path = (media_root / filename).resolve()

        try:
            media_path.relative_to(media_root)
        except ValueError as exc:
            raise ValueError(
                "Media path cannot escape the media directory."
            ) from exc

        if not media_path.is_file():
            raise ValueError(
                f"Media file '{filename}' does not exist in the media library."
            )

        return {"filename": filename, "type": media_type}

    def _normalise_zone(
        self,
        zone_id: str,
        zone_data: dict[str, Any],
    ) -> dict[str, Any]:
        """Validate and normalise one zone definition."""

        if not isinstance(zone_id, str) or not zone_id.strip():
            raise ValueError(
                "Zone ID must be a non-empty string."
            )

        if not isinstance(zone_data, dict):
            raise ValueError(
                f"Zone '{zone_id}' must be a JSON object."
            )

        name = zone_data.get("name", zone_id)

        if not isinstance(name, str) or not name.strip():
            raise ValueError(
                f"Zone '{zone_id}' requires a valid name."
            )

        enabled = zone_data.get("enabled", True)

        if not isinstance(enabled, bool):
            raise ValueError(
                f"Zone '{zone_id}' enabled must be a boolean."
            )

        color = zone_data.get("color", "#00FF00")

        if not isinstance(color, str) or not color.strip():
            raise ValueError(
                f"Zone '{zone_id}' color must be a string."
            )

        # A missing or empty (None) buffer uses the site default.
        buffer_value = zone_data.get("buffer_distance_m")
        buffer_distance = self._validate_buffer(
            settings.DEFAULT_BUFFER_DISTANCE_M
            if buffer_value is None
            else buffer_value
        )

        # The Zone Editor sends "playback_priority"; stored zones also carry
        # "priority". Prefer the editor's value so an update is not silently
        # overridden by the old stored one; "priority" covers older files.
        priority = self._validate_priority(
            zone_data.get(
                "playback_priority",
                zone_data.get("priority", 1),
            )
        )

        polygon = self._validate_polygon(
            zone_data.get("points")
        )

        # Prefer the new schema; migrate legacy video assignments on load.
        if "media" in zone_data:
            media_data = zone_data.get("media")
        else:
            media_data = zone_data.get(
                "video_path",
                zone_data.get("video"),
            )

        media = self._validate_media(media_data)

        return {
            "id": zone_id,
            "name": name.strip(),
            "enabled": enabled,
            "color": color.strip(),
            "buffer_distance_m": buffer_distance,
            "media": media,
            # Backward-compatible absolute path used by BufferManager and ADM Core.
            "video_path": (
                str(Path(settings.VIDEO_DIR) / media["filename"])
                if media and media.get("type") == "video"
                else None
            ),
            "priority": priority,
            "playback_priority": priority,
            "points": polygon,
        }

    def _load_site_data(
        self,
        site_id: str,
    ) -> tuple[dict[str, Any], dict[str, dict[str, Any]]]:
        """Load and validate site and zone configuration."""

        site_file, zone_file = self._site_file_paths(
            site_id
        )

        if not site_file.is_file():
            raise FileNotFoundError(
                f"Site configuration not found: {site_file}"
            )

        if not zone_file.is_file():
            raise FileNotFoundError(
                f"Zone configuration not found: {zone_file}"
            )

        site_config = self._read_json(site_file)
        zone_config = self._read_json(zone_file)

        configured_site_id = site_config.get("site_id")

        if (
            configured_site_id is not None
            and configured_site_id != site_id
        ):
            raise ValueError(
                "Site ID in configuration does not match its directory."
            )

        zones_data = zone_config.get("zones", {})
        if isinstance(zones_data, list):
            converted = {}
            for item in zones_data:
                if not isinstance(item, dict) or "id" not in item:
                    raise ValueError("Each zone must be an object containing an id.")
                zone_id = str(item["id"])
                if zone_id in converted:
                    raise ValueError(f"Duplicate zone ID: {zone_id}")
                converted[zone_id] = item
            zones_data = converted

        if not isinstance(zones_data, dict):
            raise ValueError("Zone configuration must contain a zones object or list.")

        zones = {}

        for zone_id, zone_data in zones_data.items():
            zone = self._normalise_zone(
                zone_id,
                zone_data,
            )
            zones[zone_id] = zone

        return site_config, zones

    # ---- FR14: recoverable configuration --------------------------------
    GOOD_SUFFIX = ".good"

    def _keep_good_copies(self, site_id: str) -> None:
        """After a successful load, keep a last-known-good copy of each file."""
        import shutil

        for path in self._site_file_paths(site_id):
            good = path.with_name(path.name + self.GOOD_SUFFIX)
            try:
                if not good.is_file() or good.read_bytes() != path.read_bytes():
                    shutil.copy2(path, good)
            except OSError:
                logger.warning("Could not keep a last-good copy of %s", path)

    def _load_with_recovery(self, site_id: str):
        """Load a site; if a file is damaged, fall back to its last good copy.

        Damaged files are kept as '<name>.damaged-<time>' for inspection. If
        no good copy exists, the site starts with no zones so ADM still runs
        (and says so loudly) instead of failing to start.
        """
        import shutil

        try:
            return self._load_site_data(site_id)
        except Exception as first_error:
            logger.error("Site '%s' configuration could not be loaded: %s", site_id, first_error)
            restored = []
            stamp = time.strftime("%Y%m%d-%H%M%S")
            for path in self._site_file_paths(site_id):
                good = path.with_name(path.name + self.GOOD_SUFFIX)
                try:
                    self._read_json(path)
                    continue  # this file is fine
                except Exception:
                    pass
                if path.exists():
                    shutil.copy2(path, path.with_name(f"{path.name}.damaged-{stamp}"))
                if good.is_file():
                    shutil.copy2(good, path)
                    restored.append(path.name)
            if restored:
                try:
                    result = self._load_site_data(site_id)
                    self.config_warning = (
                        f"Configuration file(s) {', '.join(restored)} were damaged and "
                        "have been restored from the last good copy. Check the zones."
                    )
                    logger.error(self.config_warning)
                    return result
                except Exception as second_error:
                    logger.error("Last good copy also failed to load: %s", second_error)
            self.config_warning = (
                "Site configuration is damaged and no good copy was available; "
                "started with no zones. Recreate the zones in the Zone Editor."
            )
            logger.critical(self.config_warning)
            return {"site_id": site_id}, {}

    def select_site(self, site_id: str, recover: bool = False) -> dict[str, Any]:
        """Load and select a site.

        recover=True (startup) falls back to the last good configuration if a
        file is damaged; live reloads use recover=False and keep the current
        zones instead, so a save in progress is never overwritten.
        """

        site_id = self._validate_site_id(site_id)

        if recover:
            site_config, zones = self._load_with_recovery(site_id)
        else:
            site_config, zones = self._load_site_data(site_id)
            self.config_warning = None
        self._keep_good_copies(site_id)

        with self._lock:
            self.current_site_id = site_id
            self.site_config = site_config
            self.zones = zones
            self._file_signature = self._read_file_signature(site_id)

        logger.info(
            "Selected site '%s' with %d zones.",
            site_id,
            len(zones),
        )

        return self.get_site_info()

    def _read_file_signature(self, site_id: str):
        try:
            return tuple(
                (path.stat().st_mtime_ns, path.stat().st_size)
                for path in self._site_file_paths(site_id)
            )
        except OSError:
            return None

    def refresh_if_changed(self, min_interval_s: float = 1.0) -> bool:
        """Reload the selected site if its files changed on disk.

        Checked at most once per min_interval_s. A file that cannot be
        loaded (e.g. invalid JSON while being edited by hand) leaves the
        current zones in place.
        """
        now = time.monotonic()
        with self._lock:
            if now - self._last_change_check < min_interval_s:
                return False
            self._last_change_check = now
            site_id = self.current_site_id
            previous = self._file_signature
        if site_id is None:
            return False
        current = self._read_file_signature(site_id)
        if current is None or current == previous:
            return False
        try:
            self.select_site(site_id)
        except Exception as exc:
            if not self._reload_error_logged:
                logger.warning("Zone configuration changed but could not be loaded; keeping previous zones: %s", exc)
                self._reload_error_logged = True
            return False
        self._reload_error_logged = False
        logger.info("Zone configuration changed on disk; reloaded %d zone(s).", len(self.zones))
        return True

    def reload_site(self) -> dict[str, Any]:
        """Reload the currently selected site from disk."""

        with self._lock:
            site_id = self.current_site_id

        if site_id is None:
            raise RuntimeError(
                "No site is currently selected."
            )

        return self.select_site(site_id)

    def get_site_settings(self) -> dict[str, Any]:
        """Idle screen for the selected site."""
        from zones.site_settings import site_settings_from_config

        with self._lock:
            return site_settings_from_config(self.site_config)

    def update_site_settings(
        self,
        idle_media: Any = "unchanged",
    ) -> dict[str, Any]:
        """Validate and save the idle screen to site.json."""
        from zones.site_settings import normalise_idle_media

        with self._lock:
            site_id = self.current_site_id
            if site_id is None:
                raise RuntimeError("No site is currently selected.")
            site_file, _ = self._site_file_paths(site_id)
            data = self._read_json(site_file)
            if idle_media != "unchanged":
                data["idle_media"] = normalise_idle_media(
                    idle_media, media_root=settings.VIDEO_DIR
                )
            self._atomic_write_json(site_file, data)
            self.site_config = data
            self._file_signature = self._read_file_signature(site_id)
        logger.info("Site settings saved for '%s'.", site_id)
        return self.get_site_settings()

    def get_site_info(self) -> dict[str, Any]:
        """Return current site information."""

        with self._lock:
            return {
                "site_id": self.current_site_id,
                "site_config": copy.deepcopy(
                    self.site_config
                ),
                "zone_count": len(self.zones),
                "enabled_zone_count": sum(
                    1 for zone in self.zones.values()
                    if zone["enabled"]
                ),
            }

    def list_sites(self) -> list[dict[str, Any]]:
        """Return available site directories."""

        sites = []

        for directory in sorted(
            self.sites_directory.iterdir()
        ):
            if not directory.is_dir():
                continue

            site_id = directory.name

            try:
                self._validate_site_id(site_id)
                site_file, zone_file = self._site_file_paths(
                    site_id
                )

                if not site_file.is_file() or not zone_file.is_file():
                    continue

                site_config = self._read_json(site_file)

                sites.append({
                    "site_id": site_id,
                    "name": site_config.get(
                        "site_name",
                        site_id,
                    ),
                    "is_current": (
                        site_id == self.current_site_id
                    ),
                })

            except (ValueError, OSError):
                logger.warning(
                    "Skipping invalid site directory: %s",
                    directory,
                )

        return sites

    def get_zones(
        self,
        enabled_only: bool = False,
    ) -> list[dict[str, Any]]:
        """Return configured zones."""

        with self._lock:
            zones = copy.deepcopy(
                list(self.zones.values())
            )

        if enabled_only:
            zones = [
                zone for zone in zones
                if zone["enabled"]
            ]

        return zones

    def get_zone(
        self,
        zone_id: str,
    ) -> dict[str, Any] | None:
        """Return one zone by its ID."""

        with self._lock:
            zone = self.zones.get(zone_id)

            if zone is None:
                return None

            return copy.deepcopy(zone)

    def get_enabled_zones(self) -> list[dict[str, Any]]:
        """Return only enabled zones (reloading them if edited on disk)."""

        self.refresh_if_changed()
        return self.get_zones(enabled_only=True)

    def _save_zones(
        self,
        zones: dict[str, dict[str, Any]],
    ) -> None:
        """Persist the complete zone collection."""

        with self._lock:
            site_id = self.current_site_id

        if site_id is None:
            raise RuntimeError(
                "Cannot save zones without a selected site."
            )

        _, zone_file = self._site_file_paths(site_id)

        data = {
            "site_id": site_id,
            "coordinate_frame": settings.DEFAULT_COORDINATE_FRAME,
            "zones": {
                zone_id: {
                    key: copy.deepcopy(value)
                    for key, value in zone.items()
                    if key != "id"
                }
                for zone_id, zone in zones.items()
            },
        }

        self._atomic_write_json(
            zone_file,
            data,
        )

    def add_zone(
        self,
        zone_id: str,
        zone_data: dict[str, Any],
    ) -> dict[str, Any]:
        """Add a new zone and save the configuration."""

        with self._lock:
            if self.current_site_id is None:
                raise RuntimeError(
                    "No site is currently selected."
                )

            if zone_id in self.zones:
                raise ValueError(
                    f"Zone '{zone_id}' already exists."
                )

            zone = self._normalise_zone(
                zone_id,
                zone_data,
            )

            updated_zones = copy.deepcopy(self.zones)
            updated_zones[zone_id] = zone

            self._save_zones(updated_zones)
            self.zones = updated_zones

        logger.info(
            "Added zone '%s'.",
            zone_id,
        )

        return copy.deepcopy(zone)

    def update_zone(
        self,
        zone_id: str,
        updates: dict[str, Any],
    ) -> dict[str, Any]:
        """Update an existing zone and save the configuration."""

        if not isinstance(updates, dict):
            raise ValueError(
                "Zone updates must be a dictionary."
            )

        with self._lock:
            if zone_id not in self.zones:
                raise KeyError(
                    f"Zone '{zone_id}' does not exist."
                )

            updated_data = copy.deepcopy(
                self.zones[zone_id]
            )

            updated_data.update(updates)

            normalised = self._normalise_zone(
                zone_id,
                updated_data,
            )

            updated_zones = copy.deepcopy(self.zones)
            updated_zones[zone_id] = normalised

            self._save_zones(updated_zones)
            self.zones = updated_zones

        logger.info(
            "Updated zone '%s'.",
            zone_id,
        )

        return copy.deepcopy(normalised)

    def delete_zone(self, zone_id: str) -> bool:
        """Delete a zone and save the configuration."""

        with self._lock:
            if zone_id not in self.zones:
                return False

            updated_zones = copy.deepcopy(self.zones)
            del updated_zones[zone_id]

            self._save_zones(updated_zones)
            self.zones = updated_zones

        logger.info(
            "Deleted zone '%s'.",
            zone_id,
        )

        return True

    def update_buffer_distance(
        self,
        zone_id: str,
        buffer_distance_m: float,
    ) -> dict[str, Any]:
        """Update the buffer distance for a zone."""

        return self.update_zone(
            zone_id,
            {
                "buffer_distance_m": buffer_distance_m,
            },
        )

    def get_zone_count(self) -> int:
        """Return the total number of zones."""

        with self._lock:
            return len(self.zones)

    def get_enabled_zone_count(self) -> int:
        """Return the number of enabled zones."""

        with self._lock:
            return sum(
                1 for zone in self.zones.values()
                if zone["enabled"]
            )

    @property
    def site_id(self) -> str | None:
        return self.current_site_id

    @property
    def coordinate_frame(self) -> str:
        """Return the coordinate frame configured for the selected site."""

        with self._lock:
            return str(
                self.site_config.get(
                    "coordinate_frame",
                    settings.DEFAULT_COORDINATE_FRAME,
                )
            )

    def get_site_information(self) -> dict[str, Any]:
        return self.get_site_info()

    def get_all_zones(self) -> list[dict[str, Any]]:
        return self.get_zones()

    def get_current_site_id(self) -> str | None:
        """Return the selected site ID."""

        with self._lock:
            return self.current_site_id