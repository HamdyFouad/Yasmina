"""Two-hop public document harvesting in the generic HTML portal scraper."""

from __future__ import annotations

import httpx

from src.config import Settings
from src.scrapers.html_portal import HTMLPortalScraper


class FakeStorage:
    def __init__(self) -> None:
        self.objects: dict[str, bytes] = {}

    async def put_bytes(self, object_name: str, data: bytes, content_type: str) -> str:
        self.objects[object_name] = data
        return object_name


def make_settings() -> Settings:
    return Settings(
        _env_file=None,
        database_url=None,
        scraper_harvest_attachments=True,
        scraper_max_attachments=10,
        scraper_request_delay_seconds=0,
        scraper_max_retries=0,
    )


async def test_html_portal_follows_documents_link_and_groups_files() -> None:
    listing = """
    <html><body>
      <article class="tender">
        <h2><a href="/detail/1">Hygienepapier Lieferung</a></h2>
        <span>Auftraggeber: Stadt Muster</span>
        <span>Abgabefrist: 01.02.2026</span>
        <span>CPV: 39830000</span>
      </article>
    </body></html>
    """
    detail = """
    <html><body>
      <h1>Hygienepapier Lieferung</h1>
      <p>Auftraggeber: Stadt Muster</p>
      <p>Abgabefrist: 01.02.2026</p>
      <p>CPV: 39830000</p>
      <a href="/documents/42">Vergabeunterlagen</a>
    </body></html>
    """
    documents = """
    <html><body>
      <a href="/files/Bekanntmachung.pdf">Bekanntmachung</a>
      <a href="/files/Leistungsverzeichnis.xlsx">Leistungsverzeichnis</a>
      <a href="/login">Anmelden</a>
    </body></html>
    """

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/":
            return httpx.Response(200, text=listing, headers={"Content-Type": "text/html"})
        if request.url.path == "/detail/1":
            return httpx.Response(200, text=detail, headers={"Content-Type": "text/html"})
        if request.url.path == "/documents/42":
            return httpx.Response(200, text=documents, headers={"Content-Type": "text/html"})
        if request.url.path.endswith(".pdf"):
            return httpx.Response(
                200, content=b"%PDF-1.7 notice", headers={"Content-Type": "application/pdf"}
            )
        if request.url.path.endswith(".xlsx"):
            return httpx.Response(
                200,
                content=b"xlsx",
                headers={"Content-Type": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"},
            )
        return httpx.Response(404)

    storage = FakeStorage()
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        scraper = HTMLPortalScraper(
            make_settings(),
            storage,  # type: ignore[arg-type]
            client=client,
            user_agents=["YasminaTest/1.0"],
            start_url="https://portal.example/",
        )
        discovered = await scraper.discover(max_pages=1)

    assert len(discovered) == 1
    tender = discovered[0]
    assert tender.documents_url == "https://portal.example/documents/42"
    assert {attachment.document_group for attachment in tender.attachments} == {
        "announcement",
        "further_documents",
    }
    assert {attachment.filename for attachment in tender.attachments} == {
        "Bekanntmachung.pdf",
        "Leistungsverzeichnis.xlsx",
    }
    assert len([name for name in storage.objects if "/attachments/" in name]) == 2
    assert tender.metadata["documents_url"] == "https://portal.example/documents/42"
