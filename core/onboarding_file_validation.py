"""In-memory format checks before the onboarding scan/storage boundary."""

import re
from dataclasses import dataclass
from io import BytesIO
from pathlib import PurePosixPath

import pymupdf
from fastapi import HTTPException, UploadFile
from PIL import Image

from core.file_storage import MIB, read_upload

MAX_ONBOARDING_FILE_BYTES = 10 * MIB
_IMAGE_PIXEL_LIMIT = 25_000_000
_TYPE_BY_SUFFIX = {
    ".pdf": "application/pdf",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
}


@dataclass(frozen=True, slots=True)
class ValidatedUpload:
    content: bytes
    filename: str
    media_type: str


def _matches_expected(content: bytes, media_type: str) -> bool:
    if media_type == "application/pdf":
        if not content.startswith(b"%PDF-") or not content.rstrip().endswith(b"%%EOF"):
            return False
        try:
            with pymupdf.open(stream=content, filetype="pdf") as pdf:
                return not pdf.is_repaired and not pdf.needs_pass and pdf.page_count > 0
        except (RuntimeError, ValueError):
            return False

    try:
        with Image.open(BytesIO(content), formats=["PNG", "JPEG"]) as image:
            expected = "PNG" if media_type == "image/png" else "JPEG"
            if image.format != expected or image.width * image.height > _IMAGE_PIXEL_LIMIT:
                return False
            if expected == "JPEG":
                image.load()
            else:
                image.verify()
            return True
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
        return False


def validate_onboarding_upload(upload: UploadFile) -> ValidatedUpload:
    """Validate bytes only; callers still need antimalware before storage or preview."""
    basename = PurePosixPath((upload.filename or "").replace("\\", "/")).name
    filename = re.sub(r"[\x00-\x1f\x7f]", "", basename).strip()
    media_type = _TYPE_BY_SUFFIX.get(PurePosixPath(filename).suffix.lower())
    if not filename or len(filename) > 160 or media_type is None:
        raise HTTPException(415, "Only PDF, PNG and JPEG files are allowed.")
    declared = (upload.content_type or "").split(";", 1)[0].strip().lower()
    if declared not in {"", "application/octet-stream", media_type}:
        raise HTTPException(415, "File content does not match the upload type.")
    content = read_upload(upload, MAX_ONBOARDING_FILE_BYTES)
    if not _matches_expected(content, media_type):
        raise HTTPException(415, "File content does not match the upload type.")
    return ValidatedUpload(content, filename, media_type)
