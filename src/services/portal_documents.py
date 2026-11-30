"""Portal document-link and milestone helpers shared by scrapers and the API."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import unquote, urljoin, urlsplit

from bs4 import BeautifulSoup

from src.models.enums import DocumentGroup
from src.services.tender_documents import (
    SUPPORTED_SUFFIXES,
    classify_document_group,
)

__all__ = [
    "DocumentCandidate",
    "extract_document_candidates",
    "extract_documents_url",
    "extract_external_document_pages",
    "is_login_wall",
    "strip_session_id",
]

_SESSION_ID_RE = re.compile(r";jsessionid=[^/?#]*", re.IGNORECASE)


def strip_session_id(value: str) -> str:
    """Remove servlet path parameters from URLs and filenames."""

    return _SESSION_ID_RE.sub("", value)


def _sessionless_path(url: str) -> str:
    return strip_session_id(urlsplit(url).path)


_DOCUMENT_CONTAINER_HINTS = (
    "vergabeunterlagen",
    "ausschreibungsunterlagen",
    "teilnahmeunterlagen",
    "bewerbungsunterlagen",
    "angebotsunterlagen",
    "unterlagen",
    "dokumente",
    "download",
    "gesamtpaket",
    "documents",
    "document",
    "attachments",
)
_LOGIN_HINTS = (
    "bitte melden sie sich an",
    "bitte anmelden",
    "login erforderlich",
    "registrierung erforderlich",
    "registrieren sie sich",
    "passwort vergessen",
    "sign in to continue",
    "log in to continue",
    "please sign in",
    "please log in",
)
_LOGIN_URL_PARTS = ("login", "anmelden", "signin", "register", "registrier")
_EXTERNAL_PAGE_HINTS = (
    "vergabe",
    "ausschreibung",
    "tender",
    "procurement",
    "bekanntmachung",
    "submission",
)
_FILE_URL_RE = re.compile(
    r"https?://[^\s\"'<>]+?(?:\.zip|\.pdf|\.xlsx|\.xls|\.docx|\.x83|\.d83|\.x84)"
    r"(?:\?[^\s\"'<>]*)?",
    re.IGNORECASE,
)
_CLEAN_RE = re.compile(r"\s+")


@dataclass(frozen=True, slots=True)
class DocumentCandidate:
    url: str
    filename: str
    document_group: DocumentGroup


def _clean(value: str | None) -> str:
    return _CLEAN_RE.sub(" ", value or "").strip()


def _filename(url: str, label: str | None = None) -> str:
    path_name = unquote(Path(_sessionless_path(url)).name)
    if Path(path_name).suffix.casefold() in SUPPORTED_SUFFIXES:
        return path_name
    label_name = unquote(Path(_clean(label)).name)
    if Path(label_name).suffix.casefold() in SUPPORTED_SUFFIXES:
        return label_name
    suffix = Path(path_name).suffix or ""
    return f"{path_name or label_name or 'document'}{suffix}"


def _is_attachment(url: str, label: str | None = None) -> bool:
    path_suffix = Path(_sessionless_path(url)).suffix.casefold()
    if path_suffix in SUPPORTED_SUFFIXES:
        return True
    return Path(_clean(label)).suffix.casefold() in SUPPORTED_SUFFIXES


def extract_document_candidates(html: str, page_url: str) -> list[DocumentCandidate]:
    """Find direct tender-file links on a notice or documents page."""

    soup = BeautifulSoup(html, "html.parser")
    base_url = str(page_url)
    found: dict[str, DocumentCandidate] = {}

    def add(raw_url: str, label: str | None) -> None:
        raw_url = raw_url.strip()
        if not raw_url or raw_url.startswith(("#", "javascript:", "mailto:")):
            return
        absolute = urljoin(base_url, raw_url)
        lowered = absolute.casefold()
        if any(part in lowered for part in ("login", "anmelden", "signin", "register")):
            return
        if not _is_attachment(absolute, label):
            return
        device = urlsplit(absolute).netloc.casefold()
        if device.endswith("google.com") or device.endswith("facebook.com"):
            return
        filename = _filename(absolute, label)
        if not Path(filename).suffix:
            filename = f"{filename}.pdf"
        found.setdefault(
            absolute,
            DocumentCandidate(
                url=absolute,
                filename=filename,
                document_group=classify_document_group(filename),
            ),
        )

    for anchor in soup.select("a[href], [data-href], [data-url]"):
        raw_url = str(anchor.get("href") or anchor.get("data-href") or anchor.get("data-url") or "")
        label = _clean(anchor.get_text(" ", strip=True))
        add(raw_url, label)

    for match in _FILE_URL_RE.finditer(html):
        add(match.group(0), None)

    return list(found.values())


def extract_documents_url(html: str, page_url: str) -> str | None:
    """Find the buyer's ``Vergabeunterlagen`` / documents portal link."""

    soup = BeautifulSoup(html, "html.parser")
    base_url = str(page_url)
    candidates: list[tuple[int, str]] = []
    for anchor in soup.select("a[href], [data-href], [data-url]"):
        raw_url = str(anchor.get("href") or anchor.get("data-href") or anchor.get("data-url") or "").strip()
        if not raw_url or raw_url.startswith(("#", "javascript:", "mailto:")):
            continue
        absolute = urljoin(base_url, raw_url)
        if absolute == base_url or _is_attachment(absolute, _clean(anchor.get_text(" ", strip=True))):
            continue
        haystack = f"{absolute} {_clean(anchor.get_text(' ', strip=True))}".casefold()
        score = sum(2 for hint in _DOCUMENT_CONTAINER_HINTS if hint in haystack)
        if "vergabeunterlagen" in haystack or "ausschreibungsunterlagen" in haystack:
            score += 5
        if score > 0:
            candidates.append((score, absolute))
    if candidates:
        candidates.sort(key=lambda item: item[0], reverse=True)
        return candidates[0][1]

    # Some portals render the documents link only in JavaScript. A URL that
    # clearly points at a documents path is still safe to expose as a link.
    for match in re.finditer(
        r"https?://[^\s\"'<>]*(?:/documents?|/unterlagen|/vergabeunterlagen)[^\s\"'<>]*",
        html,
        re.IGNORECASE,
    ):
        return match.group(0)
    return None


def extract_external_document_pages(
    html: str,
    page_url: str,
    *,
    limit: int = 3,
) -> list[str]:
    """Find external procurement/buyer pages referenced by a notice.

    Only links on another host are returned: same-host documents pages are
    already fetched through ``documents_url``, while external buyer portals are
    followed one level deep so their public document listings and ZIP packages
    can be harvested. Login/registration links and direct file links are
    excluded; robots.txt enforcement happens in the scraper itself.
    """

    soup = BeautifulSoup(html, "html.parser")
    base_url = str(page_url)
    base_host = urlsplit(base_url).netloc.casefold()
    found: list[str] = []
    seen: set[str] = set()
    for anchor in soup.select("a[href], [data-href], [data-url]"):
        raw_url = str(anchor.get("href") or anchor.get("data-href") or anchor.get("data-url") or "")
        raw_url = raw_url.strip()
        if not raw_url or raw_url.startswith(("#", "javascript:", "mailto:")):
            continue
        absolute = strip_session_id(urljoin(base_url, raw_url))
        parts = urlsplit(absolute)
        if parts.scheme not in {"http", "https"}:
            continue
        if parts.netloc.casefold() == base_host:
            continue
        if any(part in absolute.casefold() for part in _LOGIN_URL_PARTS):
            continue
        label = _clean(anchor.get_text(" ", strip=True))
        if _is_attachment(absolute, label):
            continue
        haystack = f"{absolute} {label}".casefold()
        if not any(hint in haystack for hint in (*_DOCUMENT_CONTAINER_HINTS, *_EXTERNAL_PAGE_HINTS)):
            continue
        if absolute in seen:
            continue
        seen.add(absolute)
        found.append(absolute)
        if len(found) >= limit:
            break
    return found


def is_login_wall(
    html: str,
    *,
    status_code: int | None = None,
    final_url: str | None = None,
) -> bool:
    """Return true for a public page that is actually a login/registration wall."""

    if status_code is not None and status_code in {401, 403}:
        return True
    if final_url is not None:
        lowered_url = final_url.casefold()
        if any(part in lowered_url for part in _LOGIN_URL_PARTS):
            return True
    lowered = html.casefold()
    if any(hint in lowered for hint in _LOGIN_HINTS):
        return True
    soup = BeautifulSoup(html, "html.parser")
    has_password = soup.select_one("input[type='password']") is not None
    has_login_word = any(word in lowered for word in ("anmelden", "login", "sign in", "log in"))
    return has_password and has_login_word
