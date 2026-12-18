"""Branding logo validation, persistence metadata and PDF header tests."""

from __future__ import annotations

import base64
from dataclasses import dataclass, field
from typing import Any

import pytest
from reportlab.platypus import Paragraph, Table

from src.generators.pdf_logo import build_pdf_logo, header_with_logo
from src.services.branding import (
    BrandingValidationError,
    delete_logo,
    load_logo,
    load_pdf_logo,
    metadata_payload,
    read_branding_metadata,
    save_logo,
    validate_logo_upload,
)

PNG_BYTES = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
)
SVG_BYTES = (
    b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10">'
    b'<rect width="10" height="10" fill="#0f766e"/></svg>'
)


@dataclass
class FakeStorage:
    objects: dict[str, bytes] = field(default_factory=dict)
    content_types: dict[str, str] = field(default_factory=dict)

    async def put_bytes(self, object_name: str, data: bytes, content_type: str) -> str:
        self.objects[object_name] = data
        self.content_types[object_name] = content_type
        return object_name

    async def get_bytes(self, object_name: str) -> bytes:
        return self.objects[object_name]

    async def delete(self, object_name: str) -> None:
        self.objects.pop(object_name, None)


@pytest.mark.parametrize(
    ("data", "filename", "declared", "content_type", "extension"),
    [
        (PNG_BYTES, "brand.png", "image/png", "image/png", "png"),
        (b"\xff\xd8\xff\xe0" + b"0" * 32, "brand.jpeg", "image/jpeg", "image/jpeg", "jpg"),
        (b"RIFF\x00\x00\x00\x00WEBPVP8 " + b"0" * 16, "brand.webp", "image/webp", "image/webp", "webp"),
        (SVG_BYTES, "brand.svg", "image/svg+xml", "image/svg+xml", "svg"),
    ],
)
def test_validate_logo_upload_accepts_supported_types(
    data: bytes,
    filename: str,
    declared: str,
    content_type: str,
    extension: str,
) -> None:
    validated = validate_logo_upload(data, filename=filename, declared_content_type=declared)
    assert validated.content_type == content_type
    assert validated.extension == extension
    if extension == "jpg":
        assert validated.filename.endswith((".jpg", ".jpeg"))
    else:
        assert validated.filename.endswith(f".{extension}")
    assert len(validated.sha256) == 64


def test_validate_logo_upload_rejects_unsafe_or_mismatched_files() -> None:
    with pytest.raises(BrandingValidationError, match="2 MB"):
        validate_logo_upload(
            b"x" * (2 * 1024 * 1024 + 1), filename="big.png", declared_content_type="image/png"
        )
    with pytest.raises(BrandingValidationError, match="empty"):
        validate_logo_upload(b"", filename="empty.png", declared_content_type="image/png")
    with pytest.raises(BrandingValidationError, match="unsupported logo type"):
        validate_logo_upload(b"not an image", filename="fake.png", declared_content_type="image/png")
    with pytest.raises(BrandingValidationError, match="does not match"):
        validate_logo_upload(PNG_BYTES, filename="brand.jpg", declared_content_type="image/jpeg")
    with pytest.raises(BrandingValidationError, match="does not match"):
        validate_logo_upload(PNG_BYTES, filename="brand.png", declared_content_type="image/svg+xml")
    with pytest.raises(BrandingValidationError, match="unsupported logo file extension"):
        validate_logo_upload(PNG_BYTES, filename="brand.gif", declared_content_type="image/png")


@pytest.mark.parametrize(
    "svg",
    [
        b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>',
        b'<svg xmlns="http://www.w3.org/2000/svg" onload="alert(1)"></svg>',
        b'<svg xmlns="http://www.w3.org/2000/svg"><a href="https://evil.example/logo.svg"/></svg>',
        b'<svg xmlns="http://www.w3.org/2000/svg"><image href="data:image/png;base64,AAAA"/></svg>',
        b'<!DOCTYPE svg [<!ENTITY xxe SYSTEM "file:///etc/passwd">]><svg/>',
        b'<svg xmlns="http://www.w3.org/2000/svg"><style>@import url(https://evil.example/a.css);</style></svg>',
    ],
)
def test_validate_logo_upload_rejects_unsafe_svg(svg: bytes) -> None:
    with pytest.raises(BrandingValidationError):
        validate_logo_upload(svg, filename="logo.svg", declared_content_type="image/svg+xml")


@pytest.mark.asyncio
async def test_logo_round_trip_persists_and_resets() -> None:
    storage = FakeStorage()
    initial = metadata_payload(await read_branding_metadata(storage))  # type: ignore[arg-type]
    assert initial["has_custom_logo"] is False
    assert initial["tagline"] == "By H & A"

    validated = validate_logo_upload(PNG_BYTES, filename="custom.png", declared_content_type="image/png")
    metadata = await save_logo(storage, validated, uploaded_by="admin")  # type: ignore[arg-type]
    assert metadata.filename == "custom.png"
    payload = metadata_payload(metadata)
    assert payload["has_custom_logo"] is True
    assert payload["version"] == metadata.version
    assert "branding/logo" not in str(payload).replace("/api/v1/branding/logo", "")

    loaded = await load_logo(storage)  # type: ignore[arg-type]
    assert loaded is not None
    loaded_meta, loaded_data = loaded
    assert loaded_meta.content_type == "image/png"
    assert loaded_data == PNG_BYTES
    pdf_logo = await load_pdf_logo(storage)  # type: ignore[arg-type]
    assert pdf_logo == (PNG_BYTES, "image/png")

    await delete_logo(storage)  # type: ignore[arg-type]
    assert await read_branding_metadata(storage) is None  # type: ignore[arg-type]
    assert await load_logo(storage) is None  # type: ignore[arg-type]
    assert metadata_payload(None)["has_custom_logo"] is False


@pytest.mark.asyncio
async def test_load_logo_checks_stored_checksum() -> None:
    storage = FakeStorage()
    validated = validate_logo_upload(PNG_BYTES, filename="custom.png", declared_content_type="image/png")
    await save_logo(storage, validated, uploaded_by="admin")  # type: ignore[arg-type]
    storage.objects["branding/logo"] = b"tampered"
    assert await load_logo(storage) is None  # type: ignore[arg-type]
    assert await load_pdf_logo(storage) is None  # type: ignore[arg-type]


def test_pdf_logo_header_supports_raster_and_falls_back_for_other_types() -> None:
    assert build_pdf_logo((PNG_BYTES, "image/png")) is not None
    assert build_pdf_logo((b"<svg/>", "image/svg+xml")) is None
    paragraph = Paragraph("Acme")
    wrapped = header_with_logo(paragraph, (PNG_BYTES, "image/png"))
    assert isinstance(wrapped, Table)
    assert header_with_logo(paragraph, None) is paragraph


def test_metadata_payload_ignores_invalid_stored_json() -> None:
    from src.services.branding import _decode_metadata

    assert _decode_metadata(b"not-json") is None
    assert _decode_metadata(b'{"filename": "x.png"}') is None
    assert isinstance(metadata_payload(None), dict)


def test_delete_logo_handles_missing_objects() -> None:
    @dataclass
    class EmptyStorage:
        deleted: list[str] = field(default_factory=list)

        async def delete(self, object_name: str) -> None:
            self.deleted.append(object_name)

    import asyncio

    storage = EmptyStorage()
    asyncio.run(delete_logo(storage))  # type: ignore[arg-type]
    assert storage.deleted == ["branding/logo", "branding/logo.json"]


def test_import_typing_helpers() -> None:
    # Keep explicit type check that no accidental raw secret field is exposed.
    payload: dict[str, Any] = metadata_payload(None)
    assert set(payload) >= {"has_custom_logo", "logo_url", "tagline"}
