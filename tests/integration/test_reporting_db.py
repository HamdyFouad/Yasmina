"""Live PostgreSQL reporting aggregate tests."""

from __future__ import annotations

import os
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import delete

from src.config import Settings
from src.db import dispose_engine, get_session_factory
from src.models.enums import (
    Currency,
    CustomerOfferStatus,
    InvoiceStatus,
    ProcurementProcedure,
    SupplierInvoiceStatus,
    TenderSourceFormat,
    TenderStatus,
    UnitOfMeasure,
)
from src.models.orm import (
    CustomerOffer,
    CustomerOfferLine,
    Invoice,
    PurchaseOrder,
    Supplier,
    SupplierInvoice,
    Tender,
)
from src.repositories.ops_repository import OpsRepository
from src.repositories.reporting_repository import ReportingRepository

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
        jwt_secret_key="reporting-live-secret-with-32-bytes",
        api_admin_password="test-admin-password",
    )


def offer(
    *,
    offer_id,
    tender_id,
    status: CustomerOfferStatus,
    total_net: Decimal,
    cost: Decimal,
    owner: str = "sales",
) -> CustomerOffer:
    return CustomerOffer(
        id=offer_id,
        offer_number=f"REP-{str(offer_id)[:8]}",
        customer_name="Stadt Muster",
        tender_id=tender_id,
        status=status,
        currency=Currency.EUR,
        margin_rate=Decimal("0.4000"),
        total_net=total_net,
        vat_rate=Decimal("0.1900"),
        total_vat=Decimal("190.00"),
        total_gross=total_net + Decimal("190.00"),
        valid_until=date.today() + timedelta(days=14),
        ed25519_approval_signature="a" * 128 if status == CustomerOfferStatus.ACCEPTED else None,
        approval_payload_hash="b" * 64 if status == CustomerOfferStatus.ACCEPTED else None,
        approved_by="admin" if status == CustomerOfferStatus.ACCEPTED else None,
        approved_at=datetime.now(UTC) if status == CustomerOfferStatus.ACCEPTED else None,
        owner=owner,
        lines=[
            CustomerOfferLine(
                position_number="1",
                description="Nitrilhandschuhe",
                quantity=Decimal("10.0000"),
                unit=UnitOfMeasure.KARTON,
                cost_unit_price_net=cost,
                margin_rate=Decimal("0.4000"),
                unit_price_net=Decimal("100.0000"),
                total_net=total_net,
                vat_rate=Decimal("0.1900"),
            )
        ],
    )


def invoice(
    *,
    offer_id,
    number: int,
    status: InvoiceStatus,
    total_net: Decimal,
    paid_amount: Decimal,
    due_date: date,
    owner: str | None = None,
    credited_amount: Decimal = Decimal("0.00"),
) -> Invoice:
    vat = (total_net * Decimal("0.19")).quantize(Decimal("0.01"))
    return Invoice(
        offer_id=offer_id,
        owner=owner,
        invoice_number=f"INV-2026-{number:04d}",
        invoice_year=2026,
        sequence_number=number,
        status=status,
        currency=Currency.EUR,
        issue_date=date(2026, 1, 1),
        due_date=due_date,
        seller_name="Yasmina GmbH",
        seller_street="Hauptstr. 1",
        seller_city="Berlin",
        seller_postal_code="10115",
        buyer_name="Stadt Muster",
        buyer_street="Rathausplatz 1",
        buyer_city="Regensburg",
        buyer_postal_code="93047",
        buyer_email="buyer@example.de",
        total_net=total_net,
        total_vat=vat,
        total_gross=total_net + vat,
        paid_amount=paid_amount,
        credited_amount=credited_amount,
    )


async def test_reporting_aggregates_pipeline_margin_and_aging() -> None:
    factory = get_session_factory(settings())
    today = date.today()
    tender_id = uuid4()
    accepted_id = uuid4()
    rejected_id = uuid4()
    suffix = datetime.now(UTC).strftime("%H%M%S")
    sequence = 7000 + (int(suffix) % 2000)
    try:
        async with factory() as session:
            tender = Tender(
                id=tender_id,
                tender_number=f"REP-T-{suffix}",
                title="Reporting aggregate test",
                client_name="Stadt Muster",
                procedure=ProcurementProcedure.OPEN_PROCEDURE,
                source_format=TenderSourceFormat.GAEB_X83,
                submission_deadline=datetime.now(UTC) + timedelta(days=30),
                status=TenderStatus.PUBLISHED,
                owner="sales",
            )
            accepted = offer(
                offer_id=accepted_id,
                tender_id=tender_id,
                status=CustomerOfferStatus.ACCEPTED,
                total_net=Decimal("1000.00"),
                cost=Decimal("60.0000"),
            )
            rejected = offer(
                offer_id=rejected_id,
                tender_id=tender_id,
                status=CustomerOfferStatus.REJECTED,
                total_net=Decimal("500.00"),
                cost=Decimal("50.0000"),
            )
            session.add(tender)
            await session.flush()
            session.add_all([accepted, rejected])
            await session.flush()
            session.add_all(
                [
                    invoice(
                        offer_id=accepted_id,
                        number=sequence,
                        status=InvoiceStatus.PAID,
                        total_net=Decimal("1000.00"),
                        paid_amount=Decimal("1190.00"),
                        due_date=today - timedelta(days=45),
                    ),
                    invoice(
                        offer_id=rejected_id,
                        number=sequence + 1,
                        status=InvoiceStatus.OVERDUE,
                        total_net=Decimal("500.00"),
                        paid_amount=Decimal("0.00"),
                        due_date=today - timedelta(days=20),
                    ),
                ]
            )
            await session.commit()

        async with factory() as session:
            repository = ReportingRepository(session)
            summary = await repository.summary()
            margins = await repository.margins()
            aging = await repository.aging(today=today)

            assert summary.win_loss.won_count == 1
            assert summary.win_loss.lost_count == 1
            assert summary.win_loss.win_rate == Decimal("0.5000")
            assert summary.conversion.total_tenders == 1
            assert summary.conversion.tenders_with_offers == 1
            assert summary.conversion.offer_conversion_rate == Decimal("0.5000")
            assert summary.conversion.tender_win_rate == Decimal("1.0000")
            accepted_stage = next(stage for stage in summary.pipeline if stage.status == "ACCEPTED")
            assert accepted_stage.count == 1
            assert accepted_stage.total_net == Decimal("1000.00")

            customer = next(row for row in margins["customers"] if row.label == "Stadt Muster")
            assert customer.revenue_net == Decimal("1500.00")
            assert customer.cost_net == Decimal("1100.00")
            assert customer.margin_net == Decimal("400.00")

            assert aging.paid_total == Decimal("1190.00")
            assert aging.overdue_total == Decimal("595.00")
            assert aging.outstanding_total == Decimal("595.00")
            assert any(bucket.label == "1–30 days" for bucket in aging.buckets)
            assert any(bucket.label == "31–60 days" for bucket in aging.buckets)

        async with factory() as session:
            await session.execute(delete(Invoice).where(Invoice.offer_id.in_((accepted_id, rejected_id))))
            await session.execute(
                delete(CustomerOffer).where(CustomerOffer.id.in_((accepted_id, rejected_id)))
            )
            await session.execute(delete(Tender).where(Tender.id == tender_id))
            await session.commit()
    finally:
        await dispose_engine()


async def test_reporting_aging_includes_standalone_invoices_and_owner_scope() -> None:
    factory = get_session_factory(settings())
    today = date.today()
    suffix = datetime.now(UTC).strftime("%H%M%S")
    sequence = 9000 + (int(suffix) % 900)
    standalone_owner = f"standalone-{suffix}"
    other_owner = f"other-{suffix}"
    try:
        async with factory() as session:
            standalone = invoice(
                offer_id=None,
                number=sequence,
                status=InvoiceStatus.OVERDUE,
                total_net=Decimal("200.00"),
                paid_amount=Decimal("0.00"),
                due_date=today - timedelta(days=10),
                owner=standalone_owner,
            )
            other = invoice(
                offer_id=None,
                number=sequence + 1,
                status=InvoiceStatus.PAID,
                total_net=Decimal("100.00"),
                paid_amount=Decimal("119.00"),
                due_date=today - timedelta(days=5),
                owner=other_owner,
            )
            session.add_all([standalone, other])
            await session.flush()
            invoice_ids = (standalone.id, other.id)
            await session.commit()

        async with factory() as session:
            repository = ReportingRepository(session)
            own_aging = await repository.aging(owner=standalone_owner, today=today)
            own_summary = await repository.summary(owner=standalone_owner)
            other_aging = await repository.aging(owner=other_owner, today=today)
            everyone_aging = await repository.aging(today=today)
            ops = OpsRepository(session)
            ops_own_summary = await ops.summary(owner=standalone_owner)
            ops_everyone_summary = await ops.summary()

            assert ops_own_summary["invoices"] == 1
            assert ops_own_summary["overdue_invoices"] == 1
            assert ops_own_summary["gross_invoiced"] == "238.00"
            assert ops_own_summary["gross_paid"] == "0"
            assert ops_everyone_summary["invoices"] >= 2
            assert ops_everyone_summary["overdue_invoices"] >= 1

            assert own_aging.invoice_count == 1
            assert own_aging.overdue_total == Decimal("238.00")
            assert own_aging.outstanding_total == Decimal("238.00")
            assert own_aging.paid_total == Decimal("0.00")
            assert own_summary.gross_invoiced == Decimal("238.00")
            assert own_summary.outstanding == Decimal("238.00")
            assert own_summary.overdue_amount == Decimal("238.00")

            assert other_aging.invoice_count == 1
            assert other_aging.paid_total == Decimal("119.00")
            assert other_aging.overdue_total == Decimal("0.00")
            assert other_aging.outstanding_total == Decimal("0.00")
            assert everyone_aging.invoice_count >= 2
            assert everyone_aging.paid_total >= Decimal("119.00")
            assert everyone_aging.overdue_total >= Decimal("238.00")

        async with factory() as session:
            await session.execute(delete(Invoice).where(Invoice.id.in_(invoice_ids)))
            await session.commit()
    finally:
        await dispose_engine()


async def test_reporting_aging_paid_overdue_and_gross_with_partials_and_credits() -> None:
    factory = get_session_factory(settings())
    today = date.today()
    suffix = datetime.now(UTC).strftime("%H%M%S")
    sequence = 5000 + (int(suffix) % 1000)
    owner = f"credit-owner-{suffix}"
    try:
        async with factory() as session:
            partial_paid = invoice(
                offer_id=None,
                number=sequence,
                status=InvoiceStatus.PARTIALLY_PAID,
                total_net=Decimal("100.00"),
                paid_amount=Decimal("50.00"),
                due_date=today - timedelta(days=10),
                owner=owner,
            )
            partial_credit = invoice(
                offer_id=None,
                number=sequence + 1,
                status=InvoiceStatus.PARTIALLY_CREDITED,
                total_net=Decimal("100.00"),
                paid_amount=Decimal("0.00"),
                credited_amount=Decimal("19.00"),
                due_date=today - timedelta(days=20),
                owner=owner,
            )
            cancelled = invoice(
                offer_id=None,
                number=sequence + 2,
                status=InvoiceStatus.CANCELLED,
                total_net=Decimal("50.00"),
                paid_amount=Decimal("0.00"),
                due_date=today - timedelta(days=30),
                owner=owner,
            )
            session.add_all([partial_paid, partial_credit, cancelled])
            await session.flush()
            await session.commit()

        async with factory() as session:
            repository = ReportingRepository(session)
            aging = await repository.aging(owner=owner, today=today)
            summary = await repository.summary(owner=owner)
            ops_summary = await OpsRepository(session).summary(owner=owner)

            assert aging.invoice_count == 2
            assert aging.paid_total == Decimal("50.00")
            assert aging.overdue_total == Decimal("169.00")
            assert aging.outstanding_total == Decimal("169.00")
            assert summary.gross_invoiced == Decimal("219.00")
            assert summary.outstanding == Decimal("169.00")
            assert summary.overdue_amount == Decimal("169.00")
            assert ops_summary["invoices"] == 2
            assert ops_summary["gross_invoiced"] == "219.00"
            assert ops_summary["gross_paid"] == "50.00"
    finally:
        async with factory() as session:
            await session.execute(delete(Invoice).where(Invoice.owner == owner))
            await session.commit()
        await dispose_engine()


async def test_reporting_actual_margin_reuses_procurement_rules_and_owner_scope() -> None:
    factory = get_session_factory(settings())
    today = date.today()
    suffix = datetime.now(UTC).strftime("%H%M%S%f")
    owner = f"sales-actual-{suffix}"
    other_owner = f"sales-other-{suffix}"
    supplier_id = uuid4()
    own_offer_id = uuid4()
    other_offer_id = uuid4()
    own_po_id = uuid4()
    other_po_id = uuid4()
    try:
        async with factory() as session:
            supplier = Supplier(
                id=supplier_id,
                name=f"ACTUAL-SUP-{suffix}",
                email="actual@example.de",
                country_code="DE",
            )
            own_offer = offer(
                offer_id=own_offer_id,
                tender_id=None,
                status=CustomerOfferStatus.ACCEPTED,
                total_net=Decimal("1000.00"),
                cost=Decimal("60.0000"),
                owner=owner,
            )
            other_offer = offer(
                offer_id=other_offer_id,
                tender_id=None,
                status=CustomerOfferStatus.ACCEPTED,
                total_net=Decimal("500.00"),
                cost=Decimal("25.0000"),
                owner=other_owner,
            )
            session.add(supplier)
            await session.flush()
            session.add_all([own_offer, other_offer])
            await session.flush()
            own_po = PurchaseOrder(
                id=own_po_id,
                po_number=f"PO-ACT-{suffix[-8:]}",
                supplier_id=supplier_id,
                supplier_name=supplier.name,
                customer_offer_id=own_offer_id,
                order_date=today,
                total_net=Decimal("700.00"),
                requested_by=owner,
            )
            other_po = PurchaseOrder(
                id=other_po_id,
                po_number=f"PO-OTH-{suffix[-8:]}",
                supplier_id=supplier_id,
                supplier_name=supplier.name,
                customer_offer_id=other_offer_id,
                order_date=today,
                total_net=Decimal("100.00"),
                requested_by=other_owner,
            )
            session.add_all([own_po, other_po])
            await session.flush()
            session.add_all(
                [
                    SupplierInvoice(
                        purchase_order_id=own_po_id,
                        supplier_id=supplier_id,
                        supplier_name=supplier.name,
                        po_number=own_po.po_number,
                        invoice_number=f"ACT-INV-{suffix}",
                        invoice_date=today,
                        total_net=Decimal("700.00"),
                        vat_rate=Decimal("0.1900"),
                        total_vat=Decimal("133.00"),
                        total_gross=Decimal("833.00"),
                        status=SupplierInvoiceStatus.APPROVED,
                        received_by=owner,
                    ),
                    SupplierInvoice(
                        purchase_order_id=own_po_id,
                        supplier_id=supplier_id,
                        supplier_name=supplier.name,
                        po_number=own_po.po_number,
                        invoice_number=f"ACT-REJ-{suffix}",
                        invoice_date=today,
                        total_net=Decimal("999.00"),
                        vat_rate=Decimal("0.1900"),
                        total_vat=Decimal("189.81"),
                        total_gross=Decimal("1188.81"),
                        status=SupplierInvoiceStatus.REJECTED,
                        received_by=owner,
                    ),
                    SupplierInvoice(
                        purchase_order_id=other_po_id,
                        supplier_id=supplier_id,
                        supplier_name=supplier.name,
                        po_number=other_po.po_number,
                        invoice_number=f"ACT-OTH-{suffix}",
                        invoice_date=today,
                        total_net=Decimal("100.00"),
                        vat_rate=Decimal("0.1900"),
                        total_vat=Decimal("19.00"),
                        total_gross=Decimal("119.00"),
                        status=SupplierInvoiceStatus.APPROVED,
                        received_by=other_owner,
                    ),
                ]
            )
            await session.commit()

        async with factory() as session:
            repository = ReportingRepository(session)
            own = await repository.actual_margin(owner=owner)
            other = await repository.actual_margin(owner=other_owner)
            everyone = await repository.actual_margin()

            # Own offer: quoted cost 600 / margin 400 (40%); actual cost 700 / margin 300 (30%).
            assert own.offer_count == 1
            assert own.realized_offer_count == 1
            assert own.quoted_revenue_net == Decimal("1000.00")
            assert own.quoted_cost_net == Decimal("600.00")
            assert own.quoted_margin_net == Decimal("400.00")
            assert own.quoted_margin_rate == Decimal("0.4000")
            assert own.actual_cost_net == Decimal("700.00")
            assert own.actual_margin_net == Decimal("300.00")
            assert own.actual_margin_rate == Decimal("0.3000")
            assert own.margin_variance_net == Decimal("-100.00")
            assert own.margin_variance_rate == Decimal("-0.1000")
            assert own.invoice_count == 1

            assert other.offer_count == 1
            assert other.actual_cost_net == Decimal("100.00")
            assert other.actual_margin_net == Decimal("400.00")
            assert everyone.offer_count >= 2
            assert everyone.quoted_cost_net >= Decimal("700.00")

        async with factory() as session:
            await session.execute(
                delete(SupplierInvoice).where(SupplierInvoice.purchase_order_id.in_((own_po_id, other_po_id)))
            )
            await session.execute(delete(PurchaseOrder).where(PurchaseOrder.id.in_((own_po_id, other_po_id))))
            await session.execute(
                delete(CustomerOffer).where(CustomerOffer.id.in_((own_offer_id, other_offer_id)))
            )
            await session.execute(delete(Supplier).where(Supplier.id == supplier_id))
            await session.commit()
    finally:
        await dispose_engine()
