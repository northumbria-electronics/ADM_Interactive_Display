
"""
ADM Interactive Display
Media Manager API

Central media library for videos and images.
Media is stored in the existing project videos directory.
"""

import asyncio
import json
import logging
import mimetypes
import os
import re
import threading
import uuid

from pathlib import Path, PurePosixPath

from fastapi import APIRouter, File, HTTPException, UploadFile
from fastapi.responses import FileResponse


from config import settings
from utils.durable_write import fsync_directory


logger = logging.getLogger("ADM.Dashboard.Media")

router = APIRouter(prefix="/api/media", tags=["Media Manager"])

MEDIA_DIR = settings.VIDEO_DIR

VIDEO_EXTENSIONS = settings.VIDEO_EXTENSIONS
IMAGE_EXTENSIONS = settings.IMAGE_EXTENSIONS

ALLOWED_EXTENSIONS = VIDEO_EXTENSIONS | IMAGE_EXTENSIONS

MAX_UPLOAD_BYTES = 500 * 1024 * 1024
CHUNK_SIZE = 1024 * 1024

_media_lock = threading.RLock()


def _ensure_media_directory():
    MEDIA_DIR.mkdir(parents=True, exist_ok=True)


def _validate_filename(filename: str) -> str:
    """Accept a safe filename only, never a path."""

    if not filename or not isinstance(filename, str):
        raise HTTPException(400, "A filename is required.")

    # Browser filenames may contain Windows path separators.
    filename = filename.replace("\\", "/")

    if "/" in filename:
        raise HTTPException(400, "Directory paths are not allowed.")

    if filename in {".", ".."} or filename.startswith("."):
        raise HTTPException(400, "Invalid filename.")

    if not re.fullmatch(r"[A-Za-z0-9 _().-]{1,180}", filename):
        raise HTTPException(
            400,
            "Filename contains unsupported characters."
        )

    extension = Path(filename).suffix.lower()

    if extension not in ALLOWED_EXTENSIONS:
        raise HTTPException(400, "Unsupported media format.")

    return filename


def _safe_media_path(filename: str) -> Path:
    """Resolve a media filename safely inside the media directory."""

    filename = _validate_filename(filename)

    root = MEDIA_DIR.resolve()
    path = (root / filename).resolve()

    if path.parent != root:
        raise HTTPException(400, "Invalid media path.")

    if not path.is_file():
        raise HTTPException(404, "Media file not found.")

    return path


def _unique_filename(filename: str) -> str:
    """Generate a non-conflicting filename without overwriting."""

    original = Path(filename)
    candidate = filename
    counter = 1

    while (MEDIA_DIR / candidate).exists():
        candidate = f"{original.stem} ({counter}){original.suffix}"
        counter += 1

    return candidate


def _collect_references(value, location, references):
    """
    Recursively find media references in site configuration JSON.

    This is deliberately conservative: a media file is protected if
    any supported media-reference field points to that filename.
    """

    reference_keys = {
        "video",
        "video_path",
        "image",
        "image_path",
        "media",
        "media_path",
        # Scheduled adverts (advertisements.json).
        "media_filename",
    }

    if isinstance(value, dict):
        for key, child in value.items():
            # Current zone format: "media": {"filename": "...", "type": ...}.
            # Previously not recognised, so in-use zone videos could be
            # deleted from the Media page.
            if (
                key.lower() in ("media", "idle_media")
                and isinstance(child, dict)
                and isinstance(child.get("filename"), str)
            ):
                child_name = child["filename"].strip().replace("\\", "/")
                if child_name:
                    references.append({
                        "location": location,
                        "reference": child_name,
                    })

            if key.lower() in reference_keys and isinstance(child, str):
                normalised = child.strip().replace("\\", "/")

                if normalised:
                    references.append({
                        "location": location,
                        "reference": normalised,
                    })

            _collect_references(child, location, references)

    elif isinstance(value, list):
        for child in value:
            _collect_references(child, location, references)


def _find_media_references(filename: str) -> list:
    """Find every configured site that references a media file."""

    references = []
    sites_root = settings.SITES_DIR

    if not sites_root.exists():
        return references

    for site_directory in sites_root.iterdir():
        if not site_directory.is_dir():
            continue

        for config_file in site_directory.rglob("*.json"):
            try:
                with config_file.open("r", encoding="utf-8") as file:
                    data = json.load(file)

            except (OSError, json.JSONDecodeError) as exc:
                # Fail safely: do not permit deletion if a site
                # configuration cannot be inspected.
                raise HTTPException(
                    503,
                    f"Cannot verify media references because "
                    f"{config_file.name} could not be read."
                ) from exc

            found = []
            _collect_references(
                data,
                site_directory.name,
                found,
            )

            for reference in found:
                stored_reference = reference["reference"]
                reference_name = PurePosixPath(
                    stored_reference
                ).name

                if (
                    stored_reference == filename
                    or reference_name == filename
                ):
                    references.append({
                        "site_id": site_directory.name,
                        "reference": stored_reference,
                    })

    return references


def _media_information(path: Path) -> dict:
    """Create media information for the library interface."""

    extension = path.suffix.lower()
    media_type = (
        "video" if extension in VIDEO_EXTENSIONS else "image"
    )

    references = _find_media_references(path.name)

    return {
        "filename": path.name,
        "type": media_type,
        "extension": extension,
        "size_bytes": path.stat().st_size,
        "size_mb": round(path.stat().st_size / (1024 * 1024), 2),
        "url": f"/api/media/{path.name}",
        "referenced": bool(references),
        "referenced_by": sorted({
            item["site_id"] for item in references
        }),
        "can_delete": not references,
    }


@router.get("")
async def list_media():
    """Return the central media library."""

    _ensure_media_directory()

    def read_library():
        items = []

        for path in MEDIA_DIR.iterdir():
            if not path.is_file():
                continue

            if path.suffix.lower() not in ALLOWED_EXTENSIONS:
                continue

            try:
                items.append(_media_information(path))
            except OSError:
                logger.warning("Unable to inspect media file: %s", path)

        return sorted(
            items,
            key=lambda item: item["filename"].lower()
        )

    items = await asyncio.to_thread(read_library)

    return {
        "media": items,
        "count": len(items),
        "video_count": sum(
            item["type"] == "video" for item in items
        ),
        "image_count": sum(
            item["type"] == "image" for item in items
        ),
    }


@router.post("/upload")
async def upload_media(files: list[UploadFile] = File(...)):
    """Upload multiple video and image files."""

    _ensure_media_directory()

    if not files:
        raise HTTPException(400, "Select at least one file.")

    uploaded = []
    errors = []

    for upload in files:
        original_name = upload.filename or ""

        try:
            # Validate the original browser filename.
            filename = _validate_filename(original_name)
            validated_name = filename

            with _media_lock:
                filename = _unique_filename(filename)

            destination = MEDIA_DIR / filename
            temporary = MEDIA_DIR / f".upload-{uuid.uuid4().hex}.tmp"

            total_bytes = 0

            try:
                with temporary.open("xb") as output:
                    while True:
                        chunk = await upload.read(CHUNK_SIZE)

                        if not chunk:
                            break

                        total_bytes += len(chunk)

                        if total_bytes > MAX_UPLOAD_BYTES:
                            raise HTTPException(
                                413,
                                f"{original_name} exceeds the "
                                f"500 MB upload limit."
                            )

                        output.write(chunk)

                    # Durable before it is committed (power-loss safety).
                    output.flush()
                    os.fsync(output.fileno())

                if total_bytes == 0:
                    raise HTTPException(
                        400,
                        f"{original_name} is empty."
                    )

                with _media_lock:
                    # Recheck uniqueness immediately before committing,
                    # starting from the already-validated name.
                    filename = _unique_filename(validated_name)
                    destination = MEDIA_DIR / filename
                    os.replace(temporary, destination)
                    fsync_directory(MEDIA_DIR)

                uploaded.append({
                    "filename": filename,
                    "type": (
                        "video"
                        if destination.suffix.lower()
                        in VIDEO_EXTENSIONS
                        else "image"
                    ),
                    "size_bytes": total_bytes,
                    "message": "Uploaded successfully.",
                })

                logger.info("Media uploaded: %s", filename)

            finally:
                if temporary.exists():
                    temporary.unlink(missing_ok=True)

        except HTTPException as exc:
            errors.append({
                "filename": original_name,
                "error": exc.detail,
            })

        except OSError:
            logger.exception("Media upload failed: %s", original_name)

            errors.append({
                "filename": original_name,
                "error": "Unable to save this file.",
            })

        finally:
            await upload.close()

    return {
        "uploaded": uploaded,
        "errors": errors,
        "uploaded_count": len(uploaded),
        "error_count": len(errors),
    }


@router.get("/{filename}")
async def preview_media(filename: str):
    """Serve a video or image for browser preview."""

    path = _safe_media_path(filename)

    media_type, _ = mimetypes.guess_type(path.name)

    if media_type is None:
        media_type = "application/octet-stream"

    return FileResponse(
        path=path,
        media_type=media_type,
        headers={
            "Cache-Control": "no-cache",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.delete("/{filename}")
async def delete_media(filename: str):
    """Delete media only when no configured site references it."""

    _ensure_media_directory()

    with _media_lock:
        path = _safe_media_path(filename)

        references = _find_media_references(filename)

        if references:
            sites = sorted({
                item["site_id"] for item in references
            })

            raise HTTPException(
                status_code=409,
                detail={
                    "message": (
                        "This media file is assigned to one or "
                        "more site configurations and cannot be deleted."
                    ),
                    "referenced_by": sites,
                },
            )

        try:
            path.unlink()

        except OSError as exc:
            logger.exception("Unable to delete media: %s", filename)

            raise HTTPException(
                500,
                "Unable to delete the media file."
            ) from exc

    logger.info("Media deleted: %s", filename)

    return {
        "message": "Media deleted successfully.",
        "filename": filename,
    }
