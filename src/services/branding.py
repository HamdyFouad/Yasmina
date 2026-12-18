"""Persistent workspace branding for the custom logo."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from xml.etree.ElementTree import ParseError as XmlParseError

from defusedxml import ElementTree as SafeElementTree
from defusedxml.common import DefusedXmlException

from src.integrations.minio_client import ObjectStorageError

__all__ = [
    "BRANDING_LOGO_OBJECT",
    "BRANDING_META_OBJECT",
    "MAX_LOGO_BYTES",
    "BrandingMetadata",
    "BrandingValidationError",
    "ValidatedLogo",
    "delete_logo",
    "load_logo",
    "load_pdf_logo",
    "metadata_payload",
    "read_branding_metadata",
    "save_logo",
    "validate_logo_upload",
]

MAX_LOGO_BYTES = 2 * 1024 * 1024
BRANDING_LOGO_OBJECT = "branding/logo"
BRANDING_META_OBJECT = "branding/logo.json"
BRANDING_TAGLINE = "By H & A"

_ALLOWED_TYPES: dict[str, tuple[str, tuple[str, ...]]] = {
    "image/png": ("png", (".png",)),
    "image/jpeg": ("jpg", (".jpg", ".jpeg")),
    "image/webp": ("webp", (".webp",)),
    "image/svg+xml": ("svg", (".svg",)),
}

_GENERIC_DECLARED_TYPES = frozenset({"", "application/octet-stream", "binary/octet-stream"})

_DISALLOWED_SVG_TAGS = frozenset(
    {
        "script",
        "foreignobject",
        "iframe",
        "object",
        "embed",
        "image",
        "link",
        "meta",
        "base",
        "audio",
        "video",
        "canvas",
        "style",
        "handler",
    }
)
_MAX_SVG_ELEMENTS = 5_000
_SAFE_FILENAME_RE = re.compile(r"[^A-Za-z0-9._-]+")


class BrandingValidationError(ValueError):
    """Raised when an uploaded logo is not a safe supported image."""


@dataclass(frozen=True, slots=True)
class ValidatedLogo:
    data: bytes
    filename: str
    content_type: str
    extension: str
    sha256: str


@dataclass(frozen=True, slots=True)
class BrandingMetadata:
    filename: str
    content_type: str
    size: int
    sha256: str
    updated_at: str
    uploaded_by: str

    @property
    def version(self) -> str:
        return self.sha256[:16]


def _local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].lower()


def _validate_svg(data: bytes) -> None:
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise BrandingValidationError("SVG logos must be valid UTF-8") from exc
    lowered = text.casefold()
    for forbidden in ("<!doctype", "<!entity", "<?xml-stylesheet"):
        if forbidden in lowered:
            raise BrandingValidationError("SVG logos must not contain DTDs or stylesheet instructions")
    try:
        root = SafeElementTree.fromstring(text)
    except (XmlParseError, DefusedXmlException) as exc:
        raise BrandingValidationError(f"invalid SVG image: {exc}") from exc
    if _local_name(root.tag) != "svg":
        raise BrandingValidationError("SVG logo must have an <svg> root element")
    elements = list(root.iter())
    if len(elements) > _MAX_SVG_ELEMENTS:
        raise BrandingValidationError("SVG logo contains too many elements")
    for element in elements:
        tag = _local_name(element.tag)
        if tag in _DISALLOWED_SVG_TAGS:
            raise BrandingValidationError(f"SVG logo must not contain <{tag}> elements")
        for raw_name, raw_value in element.attrib.items():
            name = _local_name(raw_name)
            value = str(raw_value).strip()
            value_lower = value.casefold()
            if name.startswith("on"):
                raise BrandingValidationError("SVG logo must not contain event handlers")
            if name == "src":
                raise BrandingValidationError("SVG logo must not reference external resources")
            if name == "style" and (
                "url(" in value_lower
                or "expression(" in value_lower
                or "@import" in value_lower
                or "javascript:" in value_lower
            ):
                raise BrandingValidationError("SVG logo style contains an unsafe reference")
            if (name == "href" or name.endswith(":href")) and (not value.startswith("#") or len(value) < 2):
                raise BrandingValidationError("SVG logo links must be internal fragments")
            if "javascript:" in value_lower or "data:" in value_lower:
                raise BrandingValidationError("SVG logo contains an unsafe URI")
            if (
                name not in {"filter", "fill", "stroke", "marker-start", "marker-mid", "marker-end"}
                and "url(" in value_lower
                and not value_lower.startswith("url(#")
            ):
                raise BrandingValidationError("SVG logo contains an external URL reference")


def _looks_like_svg(data: bytes) -> bool:
    try:
        head = data[:512].decode("utf-8-sig").lstrip().casefold()
    except UnicodeDecodeError:
        return False
    return head.startswith("<svg") or (head.startswith("<?xml") and "<svg" in head)


def _detect_image_type(data: bytes) -> tuple[str, str] | None:
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png", "png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg", "jpg"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp", "webp"
    if _looks_like_svg(data):
        return "image/svg+xml", "svg"
    return None


def _normalise_filename(raw_name: str | None, extension: str) -> str:
    name = Path((raw_name or "").replace("\\", "/")).name.strip()
    if not name:
        return f"logo.{extension}"
    sanitized = _SAFE_FILENAME_RE.sub("-", name).strip(".-")[:120]
    if not sanitized:
        return f"logo.{extension}"
    if not sanitized.lower().endswith(f".{extension}") and not (
        extension == "jpg" and sanitized.lower().endswith(".jpeg")
    ):
        sanitized = f"{sanitized}.{extension}"
    return sanitized


def validate_logo_upload(
    data: bytes,
    *,
    filename: str | None,
    declared_content_type: str | None,
) -> ValidatedLogo:
    """Validate magic bytes, extension/content type and SVG safety (2 MB cap)."""

    if not data:
        raise BrandingValidationError("logo upload is empty")
    if len(data) > MAX_LOGO_BYTES:
        raise BrandingValidationError("upload exceeds 2 MB")
    original_suffix = Path((filename or "").replace("\\", "/")).suffix.lower()
    detected = _detect_image_type(data)
    if detected is None:
        raise BrandingValidationError("unsupported logo type; expected PNG, JPG, WebP or SVG")
    content_type, extension = detected
    allowed_suffixes = _ALLOWED_TYPES[content_type][1]
    if original_suffix:
        if original_suffix not in {suffix for _, suffixes in _ALLOWED_TYPES.values() for suffix in suffixes}:
            raise BrandingValidationError("unsupported logo file extension; expected PNG, JPG, WebP or SVG")
        if original_suffix not in allowed_suffixes:
            raise BrandingValidationError("logo file extension does not match the image content")
    declared = (declared_content_type or "").split(";", 1)[0].strip().casefold()
    if declared not in _GENERIC_DECLARED_TYPES:
        if declared == "image/jpg":
            declared = "image/jpeg"
        if declared != content_type:
            raise BrandingValidationError("logo content type does not match the image content")
    if content_type == "image/svg+xml":
        _validate_svg(data)
    return ValidatedLogo(
        data=data,
        filename=_normalise_filename(filename, extension),
        content_type=content_type,
        extension=extension,
        sha256=hashlib.sha256(data).hexdigest(),
    )


def metadata_payload(metadata: BrandingMetadata | None) -> dict[str, Any]:
    if metadata is None:
        return {
            "brand_name": "Yasmina",
            "tagline": BRANDING_TAGLINE,
            "has_custom_logo": False,
            "logo_url": None,
            "version": None,
            "filename": None,
            "content_type": None,
            "size": None,
            "updated_at": None,
        }
    return {
        "brand_name": "Yasmina",
        "tagline": BRANDING_TAGLINE,
        "has_custom_logo": True,
        "logo_url": "/api/v1/branding/logo",
        "version": metadata.version,
        "filename": metadata.filename,
        "content_type": metadata.content_type,
        "size": metadata.size,
        "updated_at": metadata.updated_at,
    }


def _decode_metadata(raw: bytes) -> BrandingMetadata | None:
    try:
        value = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None
    if not isinstance(value, dict):
        return None
    filename = value.get("filename")
    content_type = value.get("content_type")
    size = value.get("size")
    sha256 = value.get("sha256")
    updated_at = value.get("updated_at")
    uploaded_by = value.get("uploaded_by")
    if (
        not isinstance(filename, str)
        or not isinstance(content_type, str)
        or not isinstance(size, int)
        or not isinstance(sha256, str)
        or len(sha256) != 64
        or not isinstance(updated_at, str)
        or not isinstance(uploaded_by, str)
    ):
        return None
    if content_type not in _ALLOWED_TYPES:
        return None
    return BrandingMetadata(
        filename=filename,
        content_type=content_type,
        size=size,
        sha256=sha256,
        updated_at=updated_at,
        uploaded_by=uploaded_by,
    )


async def read_branding_metadata(storage: Any) -> BrandingMetadata | None:
    try:
        raw = await storage.get_bytes(BRANDING_META_OBJECT)
    except (ObjectStorageError, KeyError):
        return None
    return _decode_metadata(raw)


async def save_logo(
    storage: Any,
    validated: ValidatedLogo,
    *,
    uploaded_by: str,
) -> BrandingMetadata:
    metadata = BrandingMetadata(
        filename=validated.filename,
        content_type=validated.content_type,
        size=len(validated.data),
        sha256=validated.sha256,
        updated_at=datetime.now(UTC).isoformat(),
        uploaded_by=uploaded_by[:128],
    )
    await storage.put_bytes(BRANDING_LOGO_OBJECT, validated.data, validated.content_type)
    encoded = json.dumps(
        {
            "filename": metadata.filename,
            "content_type": metadata.content_type,
            "size": metadata.size,
            "sha256": metadata.sha256,
            "updated_at": metadata.updated_at,
            "uploaded_by": metadata.uploaded_by,
        },
        sort_keys=True,
    ).encode("utf-8")
    await storage.put_bytes(BRANDING_META_OBJECT, encoded, "application/json")
    return metadata


async def delete_logo(storage: Any) -> None:
    await storage.delete(BRANDING_LOGO_OBJECT)
    await storage.delete(BRANDING_META_OBJECT)


async def load_logo(storage: Any) -> tuple[BrandingMetadata, bytes] | None:
    metadata = await read_branding_metadata(storage)
    if metadata is None:
        return None
    try:
        data = await storage.get_bytes(BRANDING_LOGO_OBJECT)
    except (ObjectStorageError, KeyError):
        return None
    if len(data) != metadata.size or hashlib.sha256(data).hexdigest() != metadata.sha256:
        return None
    return metadata, data


async def load_pdf_logo(storage: Any | None) -> tuple[bytes, str] | None:
    """Return a raster logo suitable for ReportLab PDF headers, if configured."""

    if storage is None:
        return None
    try:
        loaded = await load_logo(storage)
    except Exception:
        return None
    if loaded is None:
        return None
    metadata, data = loaded
    if metadata.content_type not in {"image/png", "image/jpeg"}:
        return None
    return data, metadata.content_type
