"""Write files so they survive a sudden power cut (FR14, FR12).

Linux keeps new file data in memory for a few seconds before writing it to
the drive. If the power fails in that window, a file that was just written
(or renamed into place) can come back empty after the restart. This was seen
on the Pi with an under-rated supply: every site file written in one batch
came back as 0 bytes. These helpers write to a temporary file, force it to
the drive (fsync), rename it into place, then force the folder change too.
"""
from __future__ import annotations

import os
from pathlib import Path


def fsync_directory(directory: Path) -> None:
    """Make a rename or new file in this folder durable (best effort)."""
    try:
        fd = os.open(str(directory), os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        pass
    finally:
        os.close(fd)


def write_bytes_durable(path: Path, data: bytes) -> None:
    """Atomically replace `path` with `data`, durable across power loss."""
    path = Path(path)
    temporary = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    try:
        with open(temporary, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
        fsync_directory(path.parent)
    finally:
        if temporary.exists():
            try:
                temporary.unlink()
            except OSError:
                pass


def write_text_durable(path: Path, text: str, encoding: str = "utf-8") -> None:
    write_bytes_durable(path, text.encode(encoding))


def copy_durable(source: Path, destination: Path) -> None:
    """Copy a (small) file durably, e.g. a last-good configuration copy."""
    write_bytes_durable(destination, Path(source).read_bytes())
