"""Zoho Mail OAuth2, encrypted token storage and public REST clients.

The module is deliberately dependency-light: OAuth state can use Redis when it
is configured and falls back to a bounded in-process store for local/CI use.
No raw token is ever written to logs or returned by the API.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
import secrets
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from email.utils import parseaddr
from typing import Any, Protocol
from urllib.parse import urlencode

import httpx
from cryptography.fernet import Fernet, InvalidToken

from src.config import Settings

__all__ = [
    "EmailOAuthStateError",
    "EmailOAuthStateStore",
    "EmailTokenCipher",
    "InMemoryOAuthStateStore",
    "OAuthToken",
    "RedisOAuthStateStore",
    "ZohoAccount",
    "ZohoAttachment",
    "ZohoUploadedAttachment",
    "ZohoFolder",
    "ZohoMailClient",
    "ZohoMailError",
    "ZohoMessageContent",
    "ZohoMessageSummary",
    "ZohoOAuthClient",
    "ZohoOAuthError",
    "build_oauth_state_store",
    "build_state_nonce",
    "is_expiring",
    "sign_oauth_state",
    "verify_oauth_state",
]

ZOHO_SCOPES = ("ZohoMail.accounts.READ", "ZohoMail.messages.ALL")


class EmailOAuthStateError(ValueError):
    """Raised for an invalid, expired or replayed OAuth state."""


class ZohoOAuthError(RuntimeError):
    """Raised when Zoho rejects an OAuth operation."""

    def __init__(self, message: str, *, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code


class ZohoMailError(RuntimeError):
    """Raised when the Zoho Mail REST API returns an error."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        error_code: str | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.error_code = error_code


class EmailTokenCipher:
    """Fernet encryption with a key derived from the configured secret."""

    def __init__(self, secret: str) -> None:
        raw = secret.strip()
        if not raw:
            raise ValueError("email token encryption key must not be empty")
        key = base64.urlsafe_b64encode(hashlib.sha256(raw.encode("utf-8")).digest())
        self._fernet = Fernet(key)

    def encrypt(self, value: str) -> str:
        return self._fernet.encrypt(value.encode("utf-8")).decode("ascii")

    def decrypt(self, value: str) -> str:
        try:
            return self._fernet.decrypt(value.encode("ascii")).decode("utf-8")
        except (InvalidToken, ValueError) as exc:
            raise ValueError("encrypted token cannot be decrypted") from exc

    @classmethod
    def from_settings(cls, settings: Settings) -> EmailTokenCipher:
        dedicated = settings.email_token_encryption_key
        material = (
            dedicated.get_secret_value()
            if dedicated is not None
            else settings.app_secret_key.get_secret_value()
        )
        return cls(material)


class EmailOAuthStateStore(Protocol):
    async def set(self, state: str, payload: dict[str, Any], *, ttl_seconds: int) -> None: ...
    async def pop(self, state: str) -> dict[str, Any] | None: ...


class InMemoryOAuthStateStore:
    """Small local/CI state store with the same one-time semantics as Redis."""

    def __init__(self, *, clock: Callable[[], float] | None = None) -> None:
        self._clock = clock or time.monotonic
        self._values: dict[str, tuple[float, dict[str, Any]]] = {}

    async def set(self, state: str, payload: dict[str, Any], *, ttl_seconds: int) -> None:
        self._prune()
        self._values[state] = (self._clock() + ttl_seconds, dict(payload))

    async def pop(self, state: str) -> dict[str, Any] | None:
        self._prune()
        value = self._values.pop(state, None)
        return value[1] if value is not None else None

    def _prune(self) -> None:
        now = self._clock()
        for key, (expires, _) in list(self._values.items()):
            if expires <= now:
                self._values.pop(key, None)


class RedisOAuthStateStore:
    """Redis-backed one-time state store with a TTL."""

    def __init__(self, client: Any, *, prefix: str = "yasmina:email-oauth:state:") -> None:
        self._client = client
        self._prefix = prefix

    async def set(self, state: str, payload: dict[str, Any], *, ttl_seconds: int) -> None:
        await self._client.set(
            f"{self._prefix}{state}",
            json.dumps(payload, separators=(",", ":")),
            ex=ttl_seconds,
        )

    async def pop(self, state: str) -> dict[str, Any] | None:
        key = f"{self._prefix}{state}"
        getdel = getattr(self._client, "getdel", None)
        if getdel is not None:
            raw = await getdel(key)
        else:
            raw = await self._client.get(key)
            if raw is not None:
                await self._client.delete(key)
        if raw is None:
            return None
        if isinstance(raw, bytes):
            raw = raw.decode("utf-8")
        try:
            value = json.loads(raw)
        except ValueError:
            return None
        return value if isinstance(value, dict) else None


def build_oauth_state_store(settings: Settings) -> EmailOAuthStateStore:
    if settings.redis_url:
        try:
            import redis.asyncio as redis
        except ImportError as exc:  # pragma: no cover - optional dependency
            raise RuntimeError("redis package is required when REDIS_URL is configured") from exc
        client = redis.from_url(settings.redis_url, decode_responses=True)
        return RedisOAuthStateStore(client)
    return InMemoryOAuthStateStore()


def _state_key(nonce: str) -> str:
    return hashlib.sha256(nonce.encode("utf-8")).hexdigest()


def sign_oauth_state(nonce: str, settings: Settings) -> str:
    secret = settings.app_secret_key.get_secret_value().encode("utf-8")
    return hmac.new(secret, nonce.encode("utf-8"), hashlib.sha256).hexdigest()


def build_state_nonce(settings: Settings) -> tuple[str, str]:
    nonce = secrets.token_urlsafe(32)
    signed = f"{nonce}.{sign_oauth_state(nonce, settings)}"
    return _state_key(nonce), signed


def verify_oauth_state(state: str, settings: Settings) -> str:
    try:
        nonce, signature = state.split(".", 1)
    except ValueError as exc:
        raise EmailOAuthStateError("invalid OAuth state") from exc
    expected = sign_oauth_state(nonce, settings)
    if not hmac.compare_digest(signature, expected):
        raise EmailOAuthStateError("invalid OAuth state signature")
    return _state_key(nonce)


@dataclass(frozen=True, slots=True)
class OAuthToken:
    access_token: str
    refresh_token: str | None
    expires_at: datetime
    scopes: tuple[str, ...] = ZOHO_SCOPES
    token_type: str = "Bearer"


@dataclass(frozen=True, slots=True)
class ZohoAccount:
    account_id: str
    email_address: str
    display_name: str | None


@dataclass(frozen=True, slots=True)
class ZohoFolder:
    folder_id: str
    name: str
    folder_type: str | None


@dataclass(frozen=True, slots=True)
class ZohoAttachment:
    attachment_id: str
    name: str
    size: int | None = None
    inline: bool = False


@dataclass(frozen=True, slots=True)
class ZohoUploadedAttachment:
    """Reference returned by Zoho's upload-attachment endpoint."""

    store_name: str
    attachment_name: str
    attachment_path: str


@dataclass(frozen=True, slots=True)
class ZohoMessageSummary:
    message_id: str
    thread_id: str | None
    folder_id: str | None
    from_email: str
    from_name: str | None
    to_emails: tuple[str, ...]
    cc_emails: tuple[str, ...]
    subject: str
    summary: str
    received_at: datetime
    is_unread: bool
    has_attachments: bool


@dataclass(frozen=True, slots=True)
class ZohoMessageContent:
    message_id: str
    html: str | None
    text: str | None
    subject: str | None = None
    folder_id: str | None = None
    attachments: tuple[ZohoAttachment, ...] = ()


def _attachments_from(data: dict[str, Any]) -> list[ZohoAttachment]:
    """Parse Zoho attachment rows from content/attachmentinfo payloads."""

    rows = data.get("attachments")
    if not isinstance(rows, list):
        return []
    result: list[ZohoAttachment] = []
    for item in rows:
        if not isinstance(item, dict):
            continue
        attachment_id = _first(item, "attachmentId", "attachment_id", "id")
        name = _first(item, "attachmentName", "attachment_name", "name")
        if attachment_id is None or name is None:
            continue
        size_raw = _first(item, "attachmentSize", "attachment_size", "size")
        try:
            size = int(size_raw) if size_raw is not None else None
        except (TypeError, ValueError):
            size = None
        result.append(
            ZohoAttachment(
                attachment_id=str(attachment_id),
                name=str(name),
                size=size,
                inline=_as_bool(_first(item, "isInline", "inline", "is_inline")),
            )
        )
    return result


def _scope_list(raw: str | None) -> tuple[str, ...]:
    if not raw:
        return ZOHO_SCOPES
    values = tuple(part for part in raw.replace(",", " ").split() if part)
    return values or ZOHO_SCOPES


def _as_datetime(value: Any) -> datetime:
    if isinstance(value, (int, float)):
        seconds = float(value)
        if seconds > 10_000_000_000:
            seconds /= 1000.0
        return datetime.fromtimestamp(seconds, tz=UTC)
    if isinstance(value, str) and value.strip():
        raw = value.strip()
        try:
            numeric = float(raw)
        except ValueError:
            pass
        else:
            if numeric > 10_000_000_000:
                numeric /= 1000.0
            return datetime.fromtimestamp(numeric, tz=UTC)
        try:
            return datetime.fromisoformat(raw.replace("Z", "+00:00")).astimezone(UTC)
        except ValueError:
            pass
    return datetime.now(UTC)


def _as_bool(value: Any, *, default: bool = False) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value != 0
    if isinstance(value, str):
        normalized = value.strip().casefold()
        if normalized in {"1", "true", "yes", "y", "unread"}:
            return True
        if normalized in {"0", "false", "no", "n", "read", "not provided", ""}:
            return False
    return default


def _first(mapping: dict[str, Any], *keys: str) -> Any:
    for key in keys:
        if mapping.get(key) not in (None, ""):
            return mapping[key]
    return None


def _address_list(value: Any) -> tuple[str, ...]:
    if value is None:
        return ()
    if isinstance(value, str):
        matches = re.findall(r"[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}", value, re.IGNORECASE)
        return tuple(dict.fromkeys(matches))
    if isinstance(value, list):
        result: list[str] = []
        for item in value:
            if isinstance(item, str):
                result.extend(_address_list(item))
            elif isinstance(item, dict):
                address = _first(item, "email", "address", "emailAddress")
                if address:
                    result.append(str(address))
        return tuple(dict.fromkeys(result))
    return ()


def _display_name(value: Any) -> str | None:
    if not isinstance(value, str) or "@" not in value:
        return None
    name, _address = parseaddr(value)
    return name.strip() or None


def _response_error(response: httpx.Response) -> ZohoMailError:
    error_code: str | None = None
    description: str | None = None
    try:
        payload = response.json()
    except ValueError:
        payload = None
    if isinstance(payload, list):
        for item in payload:
            if isinstance(item, dict):
                error_code = str(item.get("errorCode") or "") or error_code
                description = str(item.get("msg") or item.get("message") or "") or description
    elif isinstance(payload, dict):
        status = payload.get("status")
        if isinstance(status, dict):
            description = str(status.get("description") or "") or description
        data = payload.get("data")
        if isinstance(data, dict):
            error_code = str(data.get("errorCode") or "") or error_code
            description = str(data.get("moreInfo") or data.get("message") or "") or description
        error_code = str(payload.get("errorCode") or "") or error_code
        description = str(payload.get("message") or "") or description
    message = f"Zoho Mail API returned {response.status_code}"
    if error_code:
        message += f" ({error_code})"
    if description:
        message += f": {description[:300]}"
    return ZohoMailError(message, status_code=response.status_code, error_code=error_code or None)


class ZohoOAuthClient:
    """Official Zoho OAuth2 authorization/token/revoke client."""

    def __init__(
        self,
        settings: Settings,
        *,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self.settings = settings
        self._owns_client = client is None
        self._client = client or httpx.AsyncClient(
            timeout=settings.zoho_mail_timeout_seconds,
            follow_redirects=False,
        )

    @property
    def configured(self) -> bool:
        return self.settings.zoho_oauth_configured

    def authorization_url(self, state: str) -> str:
        if not self.configured:
            raise ZohoOAuthError("Zoho OAuth client is not configured")
        params = {
            "scope": ",".join(ZOHO_SCOPES),
            "client_id": self.settings.zoho_oauth_client_id or "",
            "response_type": "code",
            "access_type": "offline",
            "prompt": "consent",
            "redirect_uri": self.settings.zoho_oauth_redirect_uri,
            "state": state,
        }
        return f"{self.settings.zoho_accounts_domain.rstrip('/')}/oauth/v2/auth?{urlencode(params)}"

    async def _token_request(self, data: dict[str, str]) -> OAuthToken:
        url = f"{self.settings.zoho_accounts_domain.rstrip('/')}/oauth/v2/token"
        try:
            response = await self._client.post(url, data=data)
        except httpx.HTTPError as exc:
            raise ZohoOAuthError(f"Zoho token endpoint unavailable: {exc}") from exc
        if not 200 <= response.status_code < 300:
            raise ZohoOAuthError(
                f"Zoho token endpoint returned {response.status_code}",
                status_code=response.status_code,
            )
        try:
            payload = response.json()
        except ValueError as exc:
            raise ZohoOAuthError("Zoho token endpoint returned invalid JSON") from exc
        if not isinstance(payload, dict) or not payload.get("access_token"):
            error = payload.get("error") if isinstance(payload, dict) else None
            raise ZohoOAuthError(f"Zoho token exchange failed: {error or 'missing access_token'}")
        expires_in = int(payload.get("expires_in") or 3600)
        return OAuthToken(
            access_token=str(payload["access_token"]),
            refresh_token=(str(payload["refresh_token"]) if payload.get("refresh_token") else None),
            expires_at=datetime.now(UTC) + timedelta(seconds=max(60, expires_in)),
            scopes=_scope_list(str(payload.get("scope") or "")),
            token_type=str(payload.get("token_type") or "Bearer"),
        )

    async def exchange_code(self, code: str) -> OAuthToken:
        return await self._token_request(
            {
                "grant_type": "authorization_code",
                "client_id": self.settings.zoho_oauth_client_id or "",
                "client_secret": (
                    self.settings.zoho_oauth_client_secret.get_secret_value()
                    if self.settings.zoho_oauth_client_secret
                    else ""
                ),
                "redirect_uri": self.settings.zoho_oauth_redirect_uri,
                "code": code,
            }
        )

    async def refresh(self, refresh_token: str) -> OAuthToken:
        return await self._token_request(
            {
                "grant_type": "refresh_token",
                "client_id": self.settings.zoho_oauth_client_id or "",
                "client_secret": (
                    self.settings.zoho_oauth_client_secret.get_secret_value()
                    if self.settings.zoho_oauth_client_secret
                    else ""
                ),
                "refresh_token": refresh_token,
            }
        )

    async def revoke(self, token: str) -> None:
        url = f"{self.settings.zoho_accounts_domain.rstrip('/')}/oauth/v2/token/revoke"
        try:
            response = await self._client.post(url, data={"token": token})
        except httpx.HTTPError:
            return
        if response.status_code >= 500:
            return

    async def close(self) -> None:
        if self._owns_client:
            await self._client.aclose()


class ZohoMailClient:
    """Zoho Mail REST API client for accounts, folders, messages and sending."""

    def __init__(
        self,
        settings: Settings,
        *,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self.settings = settings
        self._owns_client = client is None
        self._client = client or httpx.AsyncClient(
            timeout=settings.zoho_mail_timeout_seconds,
            follow_redirects=False,
        )

    def _url(self, path: str) -> str:
        return f"{self.settings.zoho_mail_api_base.rstrip('/')}/{path.lstrip('/')}"

    async def _request(
        self,
        method: str,
        path: str,
        access_token: str,
        *,
        json: dict[str, Any] | None = None,
        params: dict[str, Any] | None = None,
    ) -> Any:
        headers = {
            "Authorization": f"Zoho-oauthtoken {access_token}",
            "Accept": "application/json",
        }
        try:
            response = await self._client.request(
                method,
                self._url(path),
                headers=headers,
                json=json,
                params=params,
            )
        except httpx.HTTPError as exc:
            raise ZohoMailError(f"Zoho Mail API unavailable: {exc}") from exc
        if not 200 <= response.status_code < 300:
            raise _response_error(response)
        if not response.content:
            return {}
        try:
            return response.json()
        except ValueError as exc:
            raise ZohoMailError("Zoho Mail API returned invalid JSON") from exc

    async def _request_bytes(
        self,
        method: str,
        path: str,
        access_token: str,
        *,
        params: dict[str, Any] | None = None,
    ) -> bytes:
        headers = {
            "Authorization": f"Zoho-oauthtoken {access_token}",
            "Accept": "application/octet-stream",
        }
        try:
            response = await self._client.request(
                method,
                self._url(path),
                headers=headers,
                params=params,
                follow_redirects=True,
            )
        except httpx.HTTPError as exc:
            raise ZohoMailError(f"Zoho Mail API unavailable: {exc}") from exc
        if not 200 <= response.status_code < 300:
            raise _response_error(response)
        return response.content

    @staticmethod
    def _data(payload: Any) -> Any:
        if isinstance(payload, dict) and "data" in payload:
            return payload["data"]
        return payload

    async def accounts(self, access_token: str) -> list[ZohoAccount]:
        payload = self._data(await self._request("GET", "accounts", access_token))
        rows = payload if isinstance(payload, list) else [payload] if isinstance(payload, dict) else []
        accounts: list[ZohoAccount] = []
        for item in rows:
            if not isinstance(item, dict):
                continue
            account_id = _first(item, "accountId", "account_id", "id")
            email = _first(
                item,
                "primaryEmailAddress",
                "emailAddress",
                "email",
                "accountEmail",
            )
            if account_id is None or email is None:
                continue
            display_name = _first(item, "displayName", "accountName", "name")
            accounts.append(
                ZohoAccount(
                    account_id=str(account_id),
                    email_address=str(email).strip(),
                    display_name=str(display_name) if display_name else None,
                )
            )
        return accounts

    async def folders(self, access_token: str, account_id: str) -> list[ZohoFolder]:
        payload = self._data(await self._request("GET", f"accounts/{account_id}/folders", access_token))
        rows = payload if isinstance(payload, list) else []
        folders: list[ZohoFolder] = []
        for item in rows:
            if not isinstance(item, dict):
                continue
            folder_id = _first(item, "folderId", "folder_id", "id")
            name = _first(item, "folderName", "name", "displayName")
            if folder_id is None or name is None:
                continue
            folders.append(
                ZohoFolder(
                    folder_id=str(folder_id),
                    name=str(name),
                    folder_type=_first(item, "folderType", "type", "folderTypeName"),
                )
            )
        return folders

    async def messages(
        self,
        access_token: str,
        account_id: str,
        *,
        folder_id: str | None = None,
        limit: int = 50,
        start: int = 1,
        include_sent: bool = True,
        include_to: bool = True,
        include_archive: bool = False,
    ) -> list[ZohoMessageSummary]:
        params: dict[str, Any] = {"limit": limit, "start": start}
        if folder_id:
            params["folderId"] = folder_id
        if include_sent:
            params["includesent"] = "true"
        if include_to:
            params["includeto"] = "true"
        if include_archive:
            params["includearchive"] = "true"
        payload = self._data(
            await self._request(
                "GET",
                f"accounts/{account_id}/messages/view",
                access_token,
                params=params,
            )
        )
        rows = payload if isinstance(payload, list) else []
        result: list[ZohoMessageSummary] = []
        for item in rows:
            if not isinstance(item, dict):
                continue
            message_id = _first(item, "messageId", "message_id", "id")
            if message_id is None:
                continue
            raw_from = str(_first(item, "fromAddress", "from_address", "fromEmail", "from") or "")
            parsed_from = _address_list(raw_from)
            is_unread_raw = _first(item, "isUnread", "is_unread", "unread")
            if is_unread_raw is None:
                is_unread = str(_first(item, "status", "read") or "").strip().casefold() in {
                    "0",
                    "unread",
                    "false",
                }
            else:
                is_unread = _as_bool(is_unread_raw)
            result.append(
                ZohoMessageSummary(
                    message_id=str(message_id),
                    thread_id=(
                        str(_first(item, "threadId", "thread_id"))
                        if _first(item, "threadId", "thread_id") is not None
                        else None
                    ),
                    folder_id=(
                        str(_first(item, "folderId", "folder_id"))
                        if _first(item, "folderId", "folder_id") is not None
                        else folder_id
                    ),
                    from_email=parsed_from[0] if parsed_from else raw_from,
                    from_name=(
                        str(_first(item, "fromName", "from_name", "senderName", "sender"))
                        if _first(item, "fromName", "from_name", "senderName", "sender") is not None
                        else _display_name(raw_from)
                    ),
                    to_emails=_address_list(_first(item, "toAddress", "to_address", "to", "toEmails")),
                    cc_emails=_address_list(_first(item, "ccAddress", "cc_address", "cc", "ccEmails")),
                    subject=str(_first(item, "subject", "messageSubject") or ""),
                    summary=str(_first(item, "summary", "snippet", "preview") or ""),
                    received_at=_as_datetime(
                        _first(
                            item,
                            "receivedTime",
                            "received_time",
                            "receivedAt",
                            "sentDateInGMT",
                            "date",
                        )
                    ),
                    is_unread=is_unread,
                    has_attachments=_as_bool(
                        _first(item, "hasAttachment", "has_attachments", "hasAttachments")
                    ),
                )
            )
        return result

    async def message_content(
        self,
        access_token: str,
        account_id: str,
        message_id: str,
        *,
        folder_id: str | None = None,
    ) -> ZohoMessageContent:
        path = (
            f"accounts/{account_id}/folders/{folder_id}/messages/{message_id}/content"
            if folder_id
            else f"accounts/{account_id}/messages/{message_id}/content"
        )
        payload = self._data(
            await self._request(
                "GET",
                path,
                access_token,
                params={"includeBlockContent": "true"},
            )
        )
        item = payload if isinstance(payload, dict) else {}
        return ZohoMessageContent(
            message_id=message_id,
            html=(
                str(_first(item, "content", "html", "body"))
                if _first(item, "content", "html", "body")
                else None
            ),
            text=(
                str(_first(item, "text", "textContent", "plainText"))
                if _first(item, "text", "textContent", "plainText")
                else None
            ),
            subject=(
                str(_first(item, "subject", "messageSubject"))
                if _first(item, "subject", "messageSubject")
                else None
            ),
            folder_id=(
                str(_first(item, "folderId", "folder_id")) if _first(item, "folderId", "folder_id") else None
            ),
            attachments=tuple(_attachments_from(item)),
        )

    async def attachment_info(
        self,
        access_token: str,
        account_id: str,
        folder_id: str,
        message_id: str,
        *,
        include_inline: bool = False,
    ) -> list[ZohoAttachment]:
        payload = self._data(
            await self._request(
                "GET",
                f"accounts/{account_id}/folders/{folder_id}/messages/{message_id}/attachmentinfo",
                access_token,
                params={"includeInline": "true" if include_inline else "false"},
            )
        )
        data = payload if isinstance(payload, dict) else {}
        return _attachments_from(data)

    async def download_attachment(
        self,
        access_token: str,
        account_id: str,
        folder_id: str,
        message_id: str,
        attachment_id: str,
    ) -> bytes:
        return await self._request_bytes(
            "GET",
            f"accounts/{account_id}/folders/{folder_id}/messages/{message_id}/attachments/{attachment_id}",
            access_token,
        )

    async def send(
        self,
        access_token: str,
        account_id: str,
        *,
        from_address: str,
        to_address: str,
        subject: str,
        content: str,
        cc_address: str | None = None,
        attachments: tuple[ZohoUploadedAttachment, ...] = (),
    ) -> dict[str, Any]:
        body: dict[str, Any] = {
            "fromAddress": from_address,
            "toAddress": to_address,
            "subject": subject,
            "content": content,
            "mailFormat": "html",
        }
        if cc_address:
            body["ccAddress"] = cc_address
        if attachments:
            body["attachments"] = [
                {
                    "storeName": item.store_name,
                    "attachmentName": item.attachment_name,
                    "attachmentPath": item.attachment_path,
                }
                for item in attachments
            ]
        payload = await self._request(
            "POST",
            f"accounts/{account_id}/messages",
            access_token,
            json=body,
        )
        data = self._data(payload)
        return data if isinstance(data, dict) else {"raw": payload}

    async def upload_attachment(
        self,
        access_token: str,
        account_id: str,
        *,
        filename: str,
        data: bytes,
    ) -> ZohoUploadedAttachment:
        """Upload one outbound attachment and return its send-time reference."""

        headers = {
            "Authorization": f"Zoho-oauthtoken {access_token}",
            "Accept": "application/json",
            "Content-Type": "application/octet-stream",
        }
        try:
            response = await self._client.request(
                "POST",
                self._url(f"accounts/{account_id}/messages/attachments"),
                headers=headers,
                params={"fileName": filename, "isInline": "false"},
                content=data,
            )
        except httpx.HTTPError as exc:
            raise ZohoMailError(f"Zoho Mail API unavailable: {exc}") from exc
        if not 200 <= response.status_code < 300:
            raise _response_error(response)
        try:
            payload = response.json()
        except ValueError as exc:
            raise ZohoMailError("Zoho attachment upload returned invalid JSON") from exc
        item = self._data(payload)
        if isinstance(item, list):
            item = item[0] if item else None
        if not isinstance(item, dict):
            raise ZohoMailError("Zoho attachment upload returned no attachment reference")
        store_name = _first(item, "storeName", "store_name")
        attachment_name = _first(item, "attachmentName", "attachment_name")
        attachment_path = _first(item, "attachmentPath", "attachment_path")
        if not (store_name and attachment_name and attachment_path):
            raise ZohoMailError("Zoho attachment upload response is incomplete")
        return ZohoUploadedAttachment(
            store_name=str(store_name),
            attachment_name=str(attachment_name),
            attachment_path=str(attachment_path),
        )

    async def save_draft(
        self,
        access_token: str,
        account_id: str,
        *,
        from_address: str,
        to_address: str,
        subject: str,
        content: str,
        cc_address: str | None = None,
    ) -> dict[str, Any]:
        """Best-effort Zoho draft save; never sends the message."""

        body: dict[str, Any] = {
            "mode": "draft",
            "fromAddress": from_address,
            "toAddress": to_address,
            "subject": subject,
            "content": content,
            "mailFormat": "html",
        }
        if cc_address:
            body["ccAddress"] = cc_address
        payload = await self._request(
            "POST",
            f"accounts/{account_id}/messages",
            access_token,
            json=body,
        )
        data = self._data(payload)
        return data if isinstance(data, dict) else {"raw": payload}

    async def reply(
        self,
        access_token: str,
        account_id: str,
        message_id: str,
        *,
        from_address: str,
        to_address: str,
        subject: str,
        content: str,
        cc_address: str | None = None,
    ) -> dict[str, Any]:
        body: dict[str, Any] = {
            "action": "reply",
            "fromAddress": from_address,
            "toAddress": to_address,
            "subject": subject,
            "content": content,
            "mailFormat": "html",
        }
        if cc_address:
            body["ccAddress"] = cc_address
        payload = await self._request(
            "POST",
            f"accounts/{account_id}/messages/{message_id}",
            access_token,
            json=body,
        )
        data = self._data(payload)
        return data if isinstance(data, dict) else {"raw": payload}

    async def close(self) -> None:
        if self._owns_client:
            await self._client.aclose()


def is_expiring(expires_at: datetime, *, skew_seconds: int = 90) -> bool:
    return expires_at <= datetime.now(UTC) + timedelta(seconds=skew_seconds)
