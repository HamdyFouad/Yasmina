"""Live PostgreSQL Phase 7C: offer line pricing mode/discount persistence."""

from __future__ import annotations

import os
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import delete

from src.config import Settings
from src.db import dispose_engine, get_session_factory
from src.models.enums import (
    Currency,
    CustomerOfferStatus,
    MarginMode,
    UnitOfMeasure,
)
from src.models.orm import CustomerOffer as CustomerOfferORM
from src.models.schemas import CustomerOffer, CustomerOfferLine, q2
from src.repositories.offer_repository import OfferRepository

DATABASE_URL = os.getenv("YASMINA_TEST_DATABASE_URL")

pytestmark = pytest.mark.skipif(
    not DATABASE_URL,
    reason="set YASMINA_TEST_DATABASE_URL to run PostgreSQL integration tests",
)


def settings() -> Settings:
    assert DATABASE_URL is not None
    return Settings(
        _env_file=None,
        database_url=DATABASE_URL,
        app_env="test",
        jwt_secret_key="phase7c-live-secret-with-32-bytes",
        api_admin_password="test-admin-password",
    )


async def test_offer_repository_roundtrips_gross_margin_and_discount() -> None:
    suffix = datetime.now(UTC).strftime("%H%M%S%f")
    factory = get_session_factory(settings())
    offer_id = None
    try:
        async with factory() as session:
            repository = OfferRepository(session)
            line = CustomerOfferLine(
                position_number="1.1",
                description="Nitrilhandschuhe blau Gr. M",
                quantity=Decimal("10.0000"),
                unit=UnitOfMeasure.KARTON,
                cost_unit_price_net=Decimal("100.0000"),
                margin_rate=Decimal("0.2000"),
                margin_mode=MarginMode.GROSS,
                discount_rate=Decimal("0.1000"),
                unit_price_net=Decimal("112.5000"),
                total_net=Decimal("1125.00"),
                vat_rate=Decimal("0.1900"),
            )
            vat = q2(line.total_net * line.vat_rate)
            offer = CustomerOffer(
                offer_number=f"P7C-O-{suffix}",
                customer_name="Stadt Muster",
                status=CustomerOfferStatus.DRAFT,
                currency=Currency.EUR,
                lines=[line],
                margin_rate=Decimal("0.2000"),
                total_net=line.total_net,
                vat_rate=Decimal("0.1900"),
                total_vat=vat,
                total_gross=q2(line.total_net + vat),
                valid_until=date.today() + timedelta(days=30),
            )
            await repository.save(offer)
            offer_id = offer.id

            loaded = await repository.get(offer.id)
            assert loaded is not None
            stored_line = loaded.offer.lines[0]
            assert stored_line.margin_mode is MarginMode.GROSS
            assert stored_line.margin_rate == Decimal("0.2000")
            assert stored_line.discount_rate == Decimal("0.1000")
            assert stored_line.unit_price_net == Decimal("112.5000")
            assert loaded.offer.total_net == Decimal("1125.00")
            assert loaded.offer.total_vat == Decimal("213.75")
            assert loaded.offer.total_gross == Decimal("1338.75")
    finally:
        if offer_id is not None:
            async with factory() as session:
                await session.execute(delete(CustomerOfferORM).where(CustomerOfferORM.id == offer_id))
                await session.commit()
        await dispose_engine()
