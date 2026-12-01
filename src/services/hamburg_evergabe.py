"""Hamburg eVergabe (Healy Hudson) public subproject document discovery.

The supplier portal is an Angular app whose HTML carries only a short bootstrap
script. The public subproject details are exposed as JSON under
``/evergabe.bieter/api/supplier/subproject/<uuid>/details/<tenant>`` and require
the anonymous anti-forgery token embedded in the page (sent back as
``__RequestVerificationToken`` together with the ASP.NET session cookie).
Public attachments are then downloadable from
``/evergabe.bieter/api/supplier/subproject/<uuid>/attachment/<fileId>``; the
official notice PDF has a dedicated ``/attachment/contractnotice`` endpoint.
NDA-gated files stay behind authentication and are reported, never bypassed.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

from src.models.enums import DocumentGroup
from src.services.tender_documents import SUPPORTED_SUFFIXES, classify_document_group

__all__ = [
    "EvaAttachment",
    "HAMBURG_EVERGABE_HOST",
    "attachment_url",
    "canonical_hamburg_details_url",
    "collect_public_attachments",
    "contract_notice_url",
    "details_api_url",
    "extract_antiforgery_token",
    "is_hamburg_evergabe_url",
    "parse_hamburg_subproject",
]

HAMBURG_EVERGABE_HOST = "fbhh-evergabe.web.hamburg.de"
_DETAILS_RE = re.compile(
    r"/evergabe\.bieter/eva/supplierportal/(?P<tenant>[^/]+)/subproject/"
    r"(?P<identifier>[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})"
    r"(?:/details)?/?$",
    re.IGNORECASE,
)
_DEEPLINK_RE = re.compile(
    r"/evergabe\.bieter/api/supplier/external/deeplink/subproject/"
    r"(?P<identifier>[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})"
    r"(?:/[^/]*)?/?$",
    re.IGNORECASE,
)
_DEFAULT_TENANT = "fhh"
_TOKEN_RE = re.compile(r"auth_token\s*=\s*'([^']+)'")
_CATEGORY_ORDER = (
    "publication",
    "tenderDocuments",
    "attachmentToSpecificationOfServices",
    "furtherDocuments",
    "openingLog",
    "messages",
    "formsAndAttachments",
)
_SYNTHETIC_NAMES = {"core.contractnoticefilename", "contractnoticefilename"}


@dataclass(frozen=True, slots=True)
class EvaAttachment:
    """One public attachment entry of an eVergabe subproject."""

    url: str
    filename: str
    document_group: DocumentGroup
    byte_size: int | None = None
    external: bool = False
    requires_nda: bool = False


def _origin(url: str) -> str:
    parts = urlsplit(url)
    return f"{parts.scheme}://{parts.netloc}"


def _subproject_parts(url: str) -> tuple[str, str] | None:
    path = urlsplit(url).path
    match = _DETAILS_RE.search(path)
    if match is not None:
        return match.group("tenant"), match.group("identifier")
    deeplink = _DEEPLINK_RE.search(path)
    if deeplink is not None:
        return _DEFAULT_TENANT, deeplink.group("identifier")
    return None


def is_hamburg_evergabe_url(url: str | None) -> bool:
    if not url:
        return False
    parts = urlsplit(url)
    if parts.netloc.casefold() != HAMBURG_EVERGABE_HOST:
        return False
    return _subproject_parts(url) is not None


def parse_hamburg_subproject(url: str) -> tuple[str, str] | None:
    """Return ``(tenant, subproject uuid)`` for a detail or deeplink URL."""

    return _subproject_parts(url)


def canonical_hamburg_details_url(url: str | None) -> str | None:
    """Resolve a Hamburg subproject deeplink to the public detail page.

    The Hamburg scanner stores the supplier-portal deeplink
    (``/api/supplier/external/deeplink/subproject/<uuid>``) as
    ``source_reference``; that endpoint currently redirects to
    ``ErrorMessage.aspx?ErrorMessageKey=SubProject.NotAvailable``. The public
    detail page at ``/eva/supplierportal/<tenant>/subproject/<uuid>/details``
    still lists and serves the documents, so both forms must be recognised.
    """

    if not url:
        return None
    parts = _subproject_parts(url)
    if parts is None:
        return None
    tenant, identifier = parts
    return f"{_origin(url)}/evergabe.bieter/eva/supplierportal/{tenant}/subproject/{identifier}/details"


def subproject_identifier(url: str | None) -> str | None:
    if not url:
        return None
    parts = _subproject_parts(url)
    return parts[1] if parts is not None else None


def extract_antiforgery_token(html: str) -> str | None:
    match = _TOKEN_RE.search(html)
    return match.group(1) if match is not None else None


def details_api_url(page_url: str, tenant: str, identifier: str) -> str:
    return f"{_origin(page_url)}/evergabe.bieter/api/supplier/subproject/{identifier}/details/{tenant}"


def attachment_url(page_url: str, identifier: str, file_id: str) -> str:
    return f"{_origin(page_url)}/evergabe.bieter/api/supplier/subproject/{identifier}/attachment/{file_id}"


def contract_notice_url(page_url: str, identifier: str) -> str:
    return (
        f"{_origin(page_url)}/evergabe.bieter/api/supplier/subproject/{identifier}/attachment/contractnotice"
    )


def _flatten(items: Any) -> list[dict[str, Any]]:
    if not isinstance(items, list):
        return []
    found: list[dict[str, Any]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        found.append(item)
        children = item.get("children")
        if isinstance(children, list):
            found.extend(_flatten(children))
    return found


def _clean_filename(value: Any) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()


def _is_synthetic(filename: str) -> bool:
    lowered = filename.casefold()
    if lowered in _SYNTHETIC_NAMES or lowered.startswith("core."):
        return True
    return "." not in filename


def _attachment_name(
    filename: str,
    *,
    category: str,
    reference: str,
) -> str:
    if _is_synthetic(filename):
        if category == "publication":
            return f"Bekanntmachung-{reference or 'eVergabe'}.pdf"
        return f"{category}-{reference or 'eVergabe'}.pdf"
    return filename


def collect_public_attachments(
    payload: Any,
    *,
    page_url: str,
    identifier: str,
    reference: str = "",
) -> list[EvaAttachment]:
    """Map the public details JSON to downloadable attachments in category order."""

    if not isinstance(payload, dict):
        return []
    project_info = payload.get("projectInfo")
    project_number = ""
    if isinstance(project_info, dict):
        project_number = _clean_filename(project_info.get("projectNumber"))
    effective_reference = project_number or reference or identifier[:8]
    attachments = payload.get("projectAttachments")
    if not isinstance(attachments, dict):
        return []

    found: list[EvaAttachment] = []
    seen: set[str] = set()
    for category in _CATEGORY_ORDER:
        entries = _flatten(attachments.get(category))
        for entry in entries:
            raw_filename = _clean_filename(entry.get("fileName"))
            synthetic = _is_synthetic(raw_filename)
            filename = _attachment_name(
                raw_filename,
                category=category,
                reference=effective_reference,
            )
            external_link = _clean_filename(entry.get("externalLink"))
            requires_nda = bool(entry.get("isNDARequired"))
            file_id = _clean_filename(entry.get("fileId"))
            if external_link.startswith(("http://", "https://")):
                url = external_link
                external = True
            elif file_id:
                if category == "publication" and synthetic:
                    url = contract_notice_url(page_url, identifier)
                else:
                    url = attachment_url(page_url, identifier, file_id)
                external = False
            else:
                continue
            if url in seen:
                continue
            seen.add(url)
            size_value = entry.get("fileSize")
            byte_size = int(size_value) if isinstance(size_value, int | float) else None
            suffix = filename.rsplit(".", 1)[-1].casefold() if "." in filename else ""
            if suffix not in {item.lstrip(".") for item in SUPPORTED_SUFFIXES}:
                continue
            group = (
                DocumentGroup.ANNOUNCEMENT if category == "publication" else classify_document_group(filename)
            )
            found.append(
                EvaAttachment(
                    url=url,
                    filename=filename,
                    document_group=group,
                    byte_size=byte_size,
                    external=external,
                    requires_nda=requires_nda,
                )
            )
    return found
