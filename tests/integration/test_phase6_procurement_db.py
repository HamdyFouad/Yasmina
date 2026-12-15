"""Live PostgreSQL Phase 6: goods receipts, 3-way matching and standalone invoices."""

from __future__ import annotations

import os
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import delete, text

from src.config import Settings
from src.db import dispose_engine, get_session_factory
from src.generators.invoice_models import Invoice, InvoiceLine, InvoiceParty
from src.models.enums import (
    Currency,
    CustomerOfferStatus,
    InvoiceStatus,
    ProcurementProcedure,
    PurchaseOrderStatus,
    SupplierInvoiceStatus,
    SupplierQuoteStatus,
    TenderSourceFormat,
    TenderStatus,
    UnitOfMeasure,
)
from src.models.orm import (
    CustomerOffer,
    CustomerOfferLine,
    InvoiceEvent,
    InvoiceNumberSequence,
    InvoiceVatSplit,
    PurchaseOrder,
    Supplier,
    SupplierInvoice,
    SupplierQuote,
    SupplierQuoteLine,
    Tender,
)
from src.models.orm import (
    Invoice as InvoiceORM,
)
from src.models.orm import (
    InvoiceLine as InvoiceLineORM,
)
from src.repositories.invoice_repository import InvoiceRepository
from src.repositories.procurement_repository import (
    GoodsReceiptLineInput,
    ProcurementRepository,
    ProcurementValidationError,
    SupplierInvoiceInput,
    SupplierInvoiceLineInput,
)
from src.repositories.supplier_quote_repository import SupplierQuoteRepository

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
        jwt_secret_key="phase6-live-secret-with-32-bytes",
        api_admin_password="test-admin-password",
    )


async def test_goods_receipts_partial_then_full_and_3way_match() -> None:
    suffix = datetime.now(UTC).strftime("%H%M%S%f")
    factory = get_session_factory(settings())
    today = date.today()
    supplier_id = uuid4()
    tender_id = uuid4()
    offer_id = uuid4()
    quote_id = uuid4()
    po_id = None
    try:
        async with factory() as session:
            supplier = Supplier(
                id=supplier_id,
                name=f"RECV-SUP-{suffix}",
                email="receipt@example.de",
                country_code="DE",
            )
            tender = Tender(
                id=tender_id,
                tender_number=f"RECV-T-{suffix}",
                title="Receipt test",
                client_name="Stadt Muster",
                procedure=ProcurementProcedure.OPEN_PROCEDURE,
                source_format=TenderSourceFormat.GAEB_X83,
                submission_deadline=datetime.now(UTC) + timedelta(days=30),
                status=TenderStatus.PUBLISHED,
            )
            offer = CustomerOffer(
                id=offer_id,
                offer_number=f"RECV-O-{suffix}",
                customer_name="Stadt Muster",
                tender_id=tender_id,
                status=CustomerOfferStatus.APPROVED,
                currency=Currency.EUR,
                margin_rate=Decimal("0.2000"),
                total_net=Decimal("1200.00"),
                vat_rate=Decimal("0.1900"),
                total_vat=Decimal("228.00"),
                total_gross=Decimal("1428.00"),
                valid_until=today + timedelta(days=14),
                ed25519_approval_signature="a" * 128,
                approval_payload_hash="b" * 64,
                approved_by="admin",
                approved_at=datetime.now(UTC),
                owner="sales",
                lines=[
                    CustomerOfferLine(
                        position_number="1",
                        description="Handschuhe",
                        quantity=Decimal("10.0000"),
                        unit=UnitOfMeasure.KARTON,
                        cost_unit_price_net=Decimal("100.0000"),
                        margin_rate=Decimal("0.2000"),
                        unit_price_net=Decimal("120.0000"),
                        total_net=Decimal("1200.00"),
                        vat_rate=Decimal("0.1900"),
                    )
                ],
            )
            quote = SupplierQuote(
                id=quote_id,
                supplier_id=supplier_id,
                supplier_name=supplier.name,
                supplier_contact_email=supplier.email,
                quote_reference=f"RECV-Q-{suffix}",
                tender_id=tender_id,
                status=SupplierQuoteStatus.VALIDATED,
                currency=Currency.EUR,
                total_net=Decimal("200.00"),
                lines=[
                    SupplierQuoteLine(
                        supplier_quote_id=quote_id,
                        line_number=1,
                        description="Handschuhe",
                        quantity=Decimal("10.0000"),
                        unit=UnitOfMeasure.KARTON,
                        unit_price_net=Decimal("20.0000"),
                    )
                ],
            )
            session.add_all([supplier, tender])
            await session.flush()
            session.add_all([offer, quote])
            await session.commit()

        async with factory() as session:
            quotes = SupplierQuoteRepository(session)
            await quotes.accept(quote_id, actor="admin")
            procurement = ProcurementRepository(session)
            po = await procurement.create_purchase_order_from_quote(
                quote_id,
                requested_by="admin",
                customer_offer_id=offer_id,
            )
            po_id = po.id
            await procurement.transition_purchase_order(po.id, PurchaseOrderStatus.SENT)

            original_expected = po.expected_delivery_date
            assert original_expected is not None
            partial = await procurement.record_goods_receipt(
                po.id,
                (
                    GoodsReceiptLineInput(
                        purchase_order_line_id=po.lines[0].id,
                        received_quantity=Decimal("4.0000"),
                    ),
                ),
                delivery_date=today - timedelta(days=1),
                note="pallet 1",
            )
            assert partial.status == PurchaseOrderStatus.PARTIALLY_DELIVERED.value
            assert partial.lines[0].received_quantity == Decimal("4.0000")
            assert partial.delivered_at is None
            assert partial.expected_delivery_date == original_expected

            with pytest.raises(ProcurementValidationError):
                await procurement.record_goods_receipt(
                    po.id,
                    (
                        GoodsReceiptLineInput(
                            purchase_order_line_id=po.lines[0].id,
                            received_quantity=Decimal("7.0000"),
                        ),
                    ),
                )

            matching = await procurement.create_supplier_invoice(
                SupplierInvoiceInput(
                    purchase_order_id=po.id,
                    invoice_number=f"RECV-INV-{suffix}",
                    invoice_date=today,
                    total_net=Decimal("80.00"),
                    lines=(
                        SupplierInvoiceLineInput(
                            purchase_order_line_id=po.lines[0].id,
                            quantity=Decimal("4.0000"),
                            unit_price_net=Decimal("20.0000"),
                        ),
                    ),
                ),
                received_by="admin",
            )
            assert matching.status == SupplierInvoiceStatus.MATCHED.value
            assert matching.match_details["quantity_basis"] == "received"

            full_invoice = await procurement.create_supplier_invoice(
                SupplierInvoiceInput(
                    purchase_order_id=po.id,
                    invoice_number=f"RECV-INV-FULL-{suffix}",
                    invoice_date=today,
                    total_net=Decimal("200.00"),
                    lines=(
                        SupplierInvoiceLineInput(
                            purchase_order_line_id=po.lines[0].id,
                            quantity=Decimal("10.0000"),
                            unit_price_net=Decimal("20.0000"),
                        ),
                    ),
                ),
                received_by="admin",
            )
            assert full_invoice.status == SupplierInvoiceStatus.EXCEPTION.value
            assert "QUANTITY_MISMATCH" in full_invoice.exception_codes

            delivered = await procurement.record_goods_receipt(
                po.id,
                (
                    GoodsReceiptLineInput(
                        purchase_order_line_id=po.lines[0].id,
                        received_quantity=Decimal("6.0000"),
                    ),
                ),
            )
            assert delivered.status == PurchaseOrderStatus.DELIVERED.value
            assert delivered.lines[0].received_quantity == Decimal("10.0000")
            assert delivered.delivered_at is not None
            assert delivered.expected_delivery_date == original_expected
    finally:
        async with factory() as session:
            if po_id is not None:
                await session.execute(
                    delete(SupplierInvoice).where(SupplierInvoice.purchase_order_id == po_id)
                )
            await session.execute(delete(PurchaseOrder).where(PurchaseOrder.customer_offer_id == offer_id))
            await session.execute(delete(CustomerOffer).where(CustomerOffer.id == offer_id))
            await session.execute(delete(SupplierQuote).where(SupplierQuote.id == quote_id))
            await session.execute(delete(Tender).where(Tender.id == tender_id))
            await session.execute(delete(Supplier).where(Supplier.id == supplier_id))
            await session.commit()
        await dispose_engine()


async def test_standalone_invoice_is_owner_scoped_and_hash_chained() -> None:
    suffix = datetime.now(UTC).strftime("%H%M%S%f")
    factory = get_session_factory(settings())
    owner = f"standalone-{suffix}"
    invoice = Invoice(
        invoice_number="PENDING",
        issue_date=date.today(),
        due_date=date.today() + timedelta(days=14),
        seller=InvoiceParty(
            name="Yasmina GmbH",
            street="Hauptstr. 1",
            city="Berlin",
            postal_code="10115",
            vat_id="DE123456789",
            email="sales@example.com",
        ),
        buyer=InvoiceParty(
            name=f"Standalone Buyer {suffix}",
            street="Kundenstr. 1",
            city="Berlin",
            postal_code="10115",
            email="buyer@example.com",
        ),
        lines=[
            InvoiceLine(
                line_id=1,
                name="Standalone service",
                quantity=Decimal("2"),
                unit=UnitOfMeasure.STUECK,
                unit_price=Decimal("50.00"),
                line_total=Decimal("100.00"),
                vat_rate=Decimal("0.19"),
            )
        ],
        total_net=Decimal("100.00"),
        total_vat=Decimal("19.00"),
        total_gross=Decimal("119.00"),
    )
    stored_id = None
    year = date.today().year
    try:
        async with factory() as session:
            repository = InvoiceRepository(session)
            stored = await repository.create(
                invoice,
                offer_id=None,
                actor=owner,
                owner=owner,
            )
            stored_id = stored.id
            assert stored.offer_id is None
            assert stored.owner == owner
            assert stored.invoice.invoice_number.startswith("INV-")
            assert stored.status is InvoiceStatus.ISSUED
            assert await repository.verify_event_chain(stored.id) is True
            listed = await repository.list(owner=owner, limit=10)
            assert any(item.id == stored.id for item in listed)
            other = await repository.list(owner="someone-else", limit=100)
            assert all(item.id != stored.id for item in other)
    finally:
        if stored_id is not None:
            async with factory() as session:
                await session.execute(
                    text("ALTER TABLE invoice_events DISABLE TRIGGER trg_invoice_events_append_only")
                )
                try:
                    await session.execute(delete(InvoiceEvent).where(InvoiceEvent.invoice_id == stored_id))
                finally:
                    await session.execute(
                        text("ALTER TABLE invoice_events ENABLE TRIGGER trg_invoice_events_append_only")
                    )
                await session.execute(delete(InvoiceVatSplit).where(InvoiceVatSplit.invoice_id == stored_id))
                await session.execute(delete(InvoiceLineORM).where(InvoiceLineORM.invoice_id == stored_id))
                await session.execute(delete(InvoiceORM).where(InvoiceORM.id == stored_id))
                await session.execute(delete(InvoiceNumberSequence).where(InvoiceNumberSequence.year == year))
                await session.commit()
        await dispose_engine()
