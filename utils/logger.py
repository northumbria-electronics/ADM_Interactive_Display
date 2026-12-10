
"""
ADM Interactive Display
Application Logging Utility

Provides consistent console and rotating-file logging
for all ADM application modules.
"""

import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path
from threading import RLock

from config import settings


_lock = RLock()
_configured = False


def setup_logger(
    log_level: str | int | None = None,
    log_file: str | Path | None = None,
    max_bytes: int | None = None,
    backup_count: int | None = None,
) -> logging.Logger:
    """
    Configure the ADM application logger.

    Creates:
    - Console logging
    - Rotating file logging
    - A consistent timestamped log format

    Repeated calls do not add duplicate handlers.
    """

    global _configured

    with _lock:
        root_logger = logging.getLogger()

        if _configured:
            return root_logger

        selected_level = (
            log_level
            if log_level is not None
            else settings.LOG_LEVEL
        )

        if isinstance(selected_level, str):
            selected_level = getattr(
                logging,
                selected_level.upper(),
                None,
            )

        if (
            not isinstance(selected_level, int)
            or selected_level < 0
        ):
            raise ValueError(
                "Invalid logging level configuration."
            )

        selected_file = Path(
            log_file
            if log_file is not None
            else settings.LOG_FILE
        )

        selected_max_bytes = (
            max_bytes
            if max_bytes is not None
            else settings.LOG_MAX_BYTES
        )

        selected_backup_count = (
            backup_count
            if backup_count is not None
            else settings.LOG_BACKUP_COUNT
        )

        if (
            not isinstance(selected_max_bytes, int)
            or selected_max_bytes <= 0
        ):
            raise ValueError(
                "Log file size must be a positive integer."
            )

        if (
            not isinstance(selected_backup_count, int)
            or selected_backup_count < 0
        ):
            raise ValueError(
                "Log backup count cannot be negative."
            )

        formatter = logging.Formatter(
            fmt=(
                "%(asctime)s | %(levelname)-8s | "
                "%(name)s | %(message)s"
            ),
            datefmt="%Y-%m-%d %H:%M:%S",
        )

        root_logger.setLevel(selected_level)

        console_handler = logging.StreamHandler()
        console_handler.setLevel(selected_level)
        console_handler.setFormatter(formatter)

        root_logger.addHandler(console_handler)

        try:
            selected_file.parent.mkdir(
                parents=True,
                exist_ok=True,
            )

            file_handler = RotatingFileHandler(
                filename=selected_file,
                maxBytes=selected_max_bytes,
                backupCount=selected_backup_count,
                encoding="utf-8",
            )

            file_handler.setLevel(selected_level)
            file_handler.setFormatter(formatter)

            root_logger.addHandler(file_handler)

        except OSError:
            root_logger.removeHandler(console_handler)
            console_handler.close()

            raise

        _configured = True

        root_logger.info(
            "ADM logging configured. Log file: %s",
            selected_file,
        )

        return root_logger
