"""Offline Zoho OAuth/client, state and encryption tests."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest

from src.config import Settings
from src.services.email_oauth import (
    EmailOAuthStateError,
    EmailTokenCipher,
    InMemoryOAuthStateStore,
    RedisOAuthStateStore,
    ZohoMailClient,
    ZohoMailError,
    ZohoOAuthClient,
    build_state_nonce,
    verify_oauth_state,
)


def settings() -> Settings:
    return Settings(
        _env_file=None,
        database_url=None,
        app_env="test",
        jwt_secret_key="email-oauth-jwt-secret-with-32-bytes",
        api_admin_password="test-admin-password",
        app_secret_key="email-oauth-state-secret",
        email_token_encryption_key="email-oauth-token-secret",
        zoho_oauth_client_id="zoho-client-id",
        zoho_oauth_client_secret="zoho-client-secret",
    )


def test_token_cipher_round_trip_and_tamper_rejection() -> None:
    config = settings()
    cipher = EmailTokenCipher.from_settings(config)
    encrypted = cipher.encrypt("access-token-value")
    assert "access-token-value" not in encrypted
    assert cipher.decrypt(encrypted) == "access-token-value"
    with pytest.raises(ValueError):
        cipher.decrypt(encrypted[:-2] + "xx")
    other = EmailTokenCipher("different-secret")
    with pytest.raises(ValueError):
        other.decrypt(encrypted)


@pytest.mark.asyncio
async def test_oauth_state_is_signed_one_time_and_expires() -> None:
    config = settings()
    nonce, state = build_state_nonce(config)
    assert verify_oauth_state(state, config) == nonce
    with pytest.raises(EmailOAuthStateError):
        verify_oauth_state(state + "x", config)

    now = [100.0]
    store = InMemoryOAuthStateStore(clock=lambda: now[0])
    await store.set(nonce, {"actor": "admin"}, ttl_seconds=10)
    assert await store.pop(nonce) == {"actor": "admin"}
    assert await store.pop(nonce) is None

    await store.set("expired", {"actor": "admin"}, ttl_seconds=10)
    now[0] += 11
    assert await store.pop("expired") is None


@pytest.mark.asyncio
async def test_redis_state_store_is_one_time_and_passes_ttl() -> None:
    class FakeRedis:
        def __init__(self) -> None:
            self.values: dict[str, str] = {}
            self.ttls: list[int] = []

        async def set(self, key: str, value: str, *, ex: int) -> None:
            self.values[key] = value
            self.ttls.append(ex)

        async def getdel(self, key: str) -> str | None:
            return self.values.pop(key, None)

    client = FakeRedis()
    store = RedisOAuthStateStore(client)
    await store.set("nonce", {"actor": "admin"}, ttl_seconds=600)
    assert client.ttls == [600]
    assert await store.pop("nonce") == {"actor": "admin"}
    assert await store.pop("nonce") is None


@pytest.mark.asyncio
async def test_zoho_oauth_authorization_exchange_and_refresh() -> None:
    config = settings()
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(
            200,
            json={
                "access_token": "access-1",
                "refresh_token": "refresh-1",
                "expires_in": 3600,
                "scope": "ZohoMail.accounts.READ,ZohoMail.messages.ALL",
                "token_type": "Bearer",
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        oauth = ZohoOAuthClient(config, client=client)
        url = oauth.authorization_url("signed-state")
        parts = urlsplit(url)
        query = parse_qs(parts.query)
        assert parts.scheme == "https"
        assert parts.netloc == "accounts.zoho.eu"
        assert parts.path == "/oauth/v2/auth"
        assert query["response_type"] == ["code"]
        assert query["access_type"] == ["offline"]
        assert query["prompt"] == ["consent"]
        assert query["scope"] == ["ZohoMail.accounts.READ,ZohoMail.messages.ALL"]
        assert query["redirect_uri"] == [config.zoho_oauth_redirect_uri]
        assert query["state"] == ["signed-state"]

        token = await oauth.exchange_code("auth-code")
        assert token.access_token == "access-1"
        assert token.refresh_token == "refresh-1"
        assert token.expires_at > datetime.now(UTC)
        form = parse_qs(requests[-1].content.decode())
        assert form["grant_type"] == ["authorization_code"]
        assert form["code"] == ["auth-code"]
        assert form["client_id"] == ["zoho-client-id"]

        refreshed = await oauth.refresh("refresh-1")
        assert refreshed.access_token == "access-1"
        form = parse_qs(requests[-1].content.decode())
        assert form["grant_type"] == ["refresh_token"]
        assert form["refresh_token"] == ["refresh-1"]


@pytest.mark.asyncio
async def test_zoho_mail_client_parses_accounts_messages_and_send_reply() -> None:
    config = settings()
    sent: list[dict[str, object]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        assert request.headers["Authorization"] == "Zoho-oauthtoken access-1"
        if path == "/api/accounts":
            return httpx.Response(
                200,
                json={
                    "data": [
                        {
                            "accountId": "42",
                            "primaryEmailAddress": "sales@oneeuro.net",
                            "displayName": "Sales",
                        }
                    ]
                },
            )
        if path == "/api/accounts/42/folders":
            return httpx.Response(
                200,
                json={
                    "data": [
                        {"folderId": "inbox", "folderName": "Inbox", "folderType": "inbox"},
                        {"folderId": "sent", "folderName": "Sent", "folderType": "sent"},
                    ]
                },
            )
        if path == "/api/accounts/42/messages/view":
            return httpx.Response(
                200,
                json={
                    "data": [
                        {
                            "messageId": "m-1",
                            "threadId": "t-1",
                            "folderId": "inbox",
                            "fromAddress": "Supplier Name <supplier@example.de>",
                            "toAddress": "sales@oneeuro.net",
                            "ccAddress": "Not Provided",
                            "subject": "RFQ TENDER-1",
                            "summary": "Our offer",
                            "receivedTime": "1760000000000",
                            "status": "unread",
                            "hasAttachment": "0",
                        }
                    ]
                },
            )
        if path == "/api/accounts/42/folders/inbox/messages/m-1/content":
            return httpx.Response(
                200,
                json={"data": {"content": "<p>Hello <b>offer</b></p>", "subject": "RFQ TENDER-1"}},
            )
        if path == "/api/accounts/42/folders/inbox/messages/m-1/attachmentinfo":
            return httpx.Response(
                200,
                json={
                    "data": {
                        "attachments": [
                            {
                                "attachmentId": "a-1",
                                "attachmentName": "quote.pdf",
                                "attachmentSize": 12,
                            }
                        ]
                    }
                },
            )
        if path == "/api/accounts/42/folders/inbox/messages/m-1/attachments/a-1":
            return httpx.Response(200, content=b"%PDF-1.4 test")
        if request.method == "POST":
            sent.append(json.loads(request.content))
            return httpx.Response(200, json={"data": {"messageId": "sent-1"}})
        return httpx.Response(404)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        mail = ZohoMailClient(config, client=client)
        accounts = await mail.accounts("access-1")
        assert accounts[0].account_id == "42"
        assert accounts[0].email_address == "sales@oneeuro.net"

        folders = await mail.folders("access-1", "42")
        assert [folder.folder_id for folder in folders] == ["inbox", "sent"]

        messages = await mail.messages("access-1", "42", folder_id="inbox")
        assert messages[0].message_id == "m-1"
        assert messages[0].to_emails == ("sales@oneeuro.net",)
        assert messages[0].cc_emails == ()
        assert messages[0].from_email == "supplier@example.de"
        assert messages[0].from_name == "Supplier Name"
        assert messages[0].received_at == datetime(2025, 10, 9, 8, 53, 20, tzinfo=UTC)
        assert messages[0].is_unread is True
        assert messages[0].has_attachments is False

        content = await mail.message_content("access-1", "42", "m-1", folder_id="inbox")
        assert content.html == "<p>Hello <b>offer</b></p>"

        attachments = await mail.attachment_info("access-1", "42", "inbox", "m-1")
        assert [(item.attachment_id, item.name, item.size) for item in attachments] == [
            ("a-1", "quote.pdf", 12)
        ]
        assert await mail.download_attachment("access-1", "42", "inbox", "m-1", "a-1") == (b"%PDF-1.4 test")

        await mail.send(
            "access-1",
            "42",
            from_address="sales@oneeuro.net",
            to_address="supplier@example.de",
            subject="RFQ TENDER-1",
            content="<p>Hello</p>",
        )
        assert sent[-1]["toAddress"] == "supplier@example.de"
        assert sent[-1]["fromAddress"] == "sales@oneeuro.net"

        await mail.reply(
            "access-1",
            "42",
            "m-1",
            from_address="sales@oneeuro.net",
            to_address="supplier@example.de",
            subject="Re: RFQ TENDER-1",
            content="<p>Reply</p>",
        )
        assert sent[-1]["action"] == "reply"


@pytest.mark.asyncio
async def test_zoho_mail_error_includes_api_error_code() -> None:
    config = settings()

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            401,
            json=[2, {"msg": "Error while processing!", "errorCode": "INVALID_OAUTHSCOPE"}],
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        mail = ZohoMailClient(config, client=client)
        with pytest.raises(ZohoMailError) as raised:
            await mail.messages("access-1", "42")

    assert raised.value.status_code == 401
    assert raised.value.error_code == "INVALID_OAUTHSCOPE"
    assert "INVALID_OAUTHSCOPE" in str(raised.value)
