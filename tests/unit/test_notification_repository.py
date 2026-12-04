"""Notification repository aggregation, deep links and unresolved counts."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any
from uuid import uuid4

from src.repositories.notification_repository import NotificationRepository


class _Result:
    def __init__(self, row: Any, values: tuple[int, ...]) -> None:
        self._row = row
        self._values = values

    def one(self) -> tuple[int, ...]:
        return self._values

    def first(self) -> Any:
        return self._row


class _Session:
    def __init__(self) -> None:
        self.calls = 0
        self.message_id = uuid4()
        self.account_id = uuid4()

    async def execute(self, statement: Any) -> _Result:
        self.calls += 1
        if self.calls == 1:
            return _Result(None, (0, 1, 1, 1, 0, 1))
        return _Result(SimpleNamespace(id=self.message_id, account_id=self.account_id), ())


async def test_alerts_deep_link_to_the_exact_remediation_surface() -> None:
    session = _Session()
    payload = await NotificationRepository(session).notifications()  # type: ignore[arg-type]

    alerts = {alert["id"]: alert for alert in payload["alerts"]}
    assert payload["count"] == 4
    assert payload["total_count"] == 4
    assert alerts["clamav-quarantine"]["href"] == "/ops/workers#ingestion-quarantine"
    assert alerts["dead-letter"]["href"] == "/ops/workers#ingestion-dead-letter"
    assert alerts["outbox-failures"]["href"] == "/ops/outbox?status=failed"
    assert alerts["supplier-replies"]["href"] == (
        f"/email-accounts?filter=supplier&account={session.account_id}&message={session.message_id}"
    )
