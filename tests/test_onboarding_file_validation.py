from io import BytesIO

import pymupdf
import pytest
from fastapi import HTTPException, UploadFile
from PIL import Image
from starlette.datastructures import Headers

from core.onboarding_file_validation import MAX_ONBOARDING_FILE_BYTES, validate_onboarding_upload


def upload(name: str, media_type: str, content: bytes) -> UploadFile:
    return UploadFile(BytesIO(content), filename=name, headers=Headers({"content-type": media_type}))


@pytest.mark.parametrize(("image_format", "name", "media_type"), [
    ("PNG", "photo.png", "image/png"), ("JPEG", "photo.jpg", "image/jpeg"),
])
def test_recognizes_the_allowed_image_types(image_format, name, media_type):
    image = BytesIO()
    Image.new("RGB", (2, 2)).save(image, format=image_format)
    result = validate_onboarding_upload(upload(name, media_type, image.getvalue()))
    assert (result.filename, result.media_type, result.content) == (name, media_type, image.getvalue())


def test_checks_pdf_bytes_and_rejects_a_type_mismatch():
    with pymupdf.open() as pdf:
        pdf.new_page()
        content = pdf.tobytes()
    result = validate_onboarding_upload(upload("certificate.pdf", "application/pdf", content))
    assert (result.filename, result.media_type, result.content) == ("certificate.pdf", "application/pdf", content)
    with pytest.raises(HTTPException) as denied:
        validate_onboarding_upload(upload("certificate.png", "image/png", content))
    assert (denied.value.status_code, denied.value.detail) == (415, "File content does not match the upload type.")


def test_refuses_an_upload_over_ten_mib():
    content = b"%PDF-1.7\n" + b"a" * MAX_ONBOARDING_FILE_BYTES
    with pytest.raises(HTTPException) as denied:
        validate_onboarding_upload(upload("oversize.pdf", "application/pdf", content))
    assert (denied.value.status_code, denied.value.detail) == (413, "File exceeds the 10 MiB limit")
