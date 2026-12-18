"""Hardened ERPNext REST client.

The client only speaks the documented Frappe ``/api/resource`` API. Mutations are
idempotent where ERPNext offers a natural key:

* ``Item`` is looked up by ``item_code`` before create/update.
* ``Supplier`` and ``Customer`` are looked up by their display name.
* ``Quotation`` is looked up by a deterministic ``title`` containing the Yasmina
  offer number (ERPNext 15 has no customer-reference field on Quotation).

Transient transport failures, HTTP 429 and HTTP 5xx are retried with exponential
backoff. Validation errors (4xx) are never retried.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date
from decimal import Decimal
from typing import TYPE_CHECKING, Any
from urllib.parse import quote

import httpx

from src.config import Settings
from src.generators.invoice_models import Invoice, vat_tax_groups
from src.models.enums import UnitOfMeasure
from src.models.schemas import CustomerOffer, q2
from src.repositories.invoice_repository import StoredInvoice
from src.repositories.procurement_repository import PurchaseOrderView, SupplierInvoiceView
from src.services.approval_service import verify_offer_signature

if TYPE_CHECKING:
    from src.repositories.credit_note_repository import StoredCreditNote

__all__ = [
    "ERPItem",
    "ERPNextClient",
    "ERPNextError",
    "ERPNextNotConfigured",
    "ERPQuotation",
    "ERPSyncResult",
    "erp_uom",
    "item_code_for_offer_line",
    "credit_note_payload",
    "item_payload",
    "payment_entry_payload",
    "purchase_invoice_payload",
    "purchase_order_payload",
    "quotation_payload",
    "quotation_title",
    "sales_invoice_payload",
    "sales_order_payload",
    "supplier_payload",
]

_RETRY_STATUSES = frozenset({408, 425, 429, 500, 502, 503, 504})
_DUPLICATE_STATUSES = frozenset({409, 417})
_MAX_ITEM_CODE_LENGTH = 140


class ERPNextError(RuntimeError):
    """Raised when ERPNext rejects a request or cannot be reached."""

    def __init__(self, message: str, *, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code


class ERPNextNotConfigured(ERPNextError):
    """Raised when ERPNext credentials have not been provisioned."""


@dataclass(frozen=True, slots=True)
class ERPItem:
    """Canonical item data sent to ERPNext."""

    item_code: str
    item_name: str
    unit: UnitOfMeasure
    description: str | None = None
    item_group: str | None = None


@dataclass(frozen=True, slots=True)
class ERPSyncResult:
    doctype: str
    name: str
    created: bool


@dataclass(frozen=True, slots=True)
class ERPQuotation:
    name: str
    title: str
    created: bool
    payload: Mapping[str, Any]

    def as_dict(self) -> dict[str, Any]:
        return {
            "quotation_name": self.name,
            "title": self.title,
            "created": self.created,
        }


def erp_uom(unit: UnitOfMeasure) -> str:
    """Map Yasmina units to the UOM names shipped with a standard ERPNext site."""

    return {
        UnitOfMeasure.STUECK: "Nos",
        UnitOfMeasure.PACK: "Box",
        UnitOfMeasure.KARTON: "Carton",
        UnitOfMeasure.PALETTE: "Pallet",
        UnitOfMeasure.ROLLE: "Roll",
        UnitOfMeasure.KILOGRAMM: "Kg",
        UnitOfMeasure.LITER: "Litre",
        UnitOfMeasure.METER: "Meter",
        UnitOfMeasure.QUADRATMETER: "Square Meter",
        UnitOfMeasure.NOT_APPLICABLE: "Nos",
    }[unit]


def _safe_code(value: str) -> str:
    normalized = "".join(char if char.isalnum() else "-" for char in value.upper())
    while "--" in normalized:
        normalized = normalized.replace("--", "-")
    return normalized.strip("-") or "ITEM"


def item_code_for_offer_line(offer_number: str, position_number: str) -> str:
    """Deterministic ERPNext item code for one offer line."""

    code = f"YAS-{_safe_code(offer_number)}-{_safe_code(position_number)}"
    return code[:_MAX_ITEM_CODE_LENGTH].rstrip("-")


def quotation_title(offer: CustomerOffer) -> str:
    """Deterministic title used as the ERPNext idempotency key for a quotation."""

    return f"Yasmina {offer.offer_number} | {offer.customer_name}"[:140]


def _decimal(value: Decimal) -> str:
    return format(value, "f")


def _vat_percent(rate: Decimal) -> Decimal:
    return q2(rate * Decimal("100"))


def _negative_money(value: Decimal) -> Decimal:
    amount = q2(abs(value))
    return -amount if amount != Decimal("0.00") else Decimal("0.00")


def _tax_rows(
    groups: Sequence[tuple[Decimal, Decimal, Decimal]],
    *,
    account_head: str,
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    multiple_rates = len({rate for rate, _, _ in groups}) > 1
    charge_type = "Actual" if multiple_rates else "On Net Total"
    running_total = Decimal("0.00")
    for rate, taxable, tax in groups:
        percent = _vat_percent(rate)
        running_total = q2(running_total + taxable + tax)
        rows.append(
            {
                "charge_type": charge_type,
                "account_head": account_head,
                "description": f"VAT {_decimal(percent)}%",
                "rate": _decimal(percent),
                "tax_amount": _decimal(q2(tax)),
                "total": _decimal(running_total),
            }
        )
    return rows


def _offer_tax_groups(offer: CustomerOffer) -> list[tuple[Decimal, Decimal, Decimal]]:
    grouped: dict[Decimal, Decimal] = {}
    for line in offer.lines:
        grouped[line.vat_rate] = grouped.get(line.vat_rate, Decimal("0.00")) + line.total_net
    rows: list[tuple[Decimal, Decimal, Decimal]] = []
    for rate in sorted(grouped):
        taxable = q2(grouped[rate])
        rows.append((rate, taxable, q2(taxable * rate)))
    return rows


def item_payload(item: ERPItem) -> dict[str, Any]:
    return {
        "item_code": item.item_code[:_MAX_ITEM_CODE_LENGTH],
        "item_name": item.item_name[:140],
        "item_group": item.item_group,
        "stock_uom": erp_uom(item.unit),
        "description": item.description or item.item_name,
        "is_stock_item": False,
        "is_sales_item": True,
        "is_purchase_item": True,
    }


def supplier_payload(name: str, email: str | None = None) -> dict[str, Any]:
    payload: dict[str, Any] = {"supplier_name": name, "supplier_type": "Company"}
    if email:
        payload["email_id"] = email
    return payload


def quotation_payload(
    offer: CustomerOffer,
    *,
    company: str,
    selling_price_list: str,
    quotation_series: str = "SAL-QTN-.YYYY.-",
    output_tax_account: str = "VAT",
) -> dict[str, Any]:
    """Map a signed ``CustomerOffer`` onto an ERPNext Quotation document."""

    approved_day: date = (
        offer.approved_at.astimezone(UTC).date()
        if offer.approved_at is not None
        else offer.created_at.astimezone(UTC).date()
    )
    items: list[dict[str, Any]] = []
    for line in sorted(offer.lines, key=lambda entry: entry.position_number):
        code = item_code_for_offer_line(offer.offer_number, line.position_number)
        percent = _vat_percent(line.vat_rate)
        line_tax = q2(line.total_net * line.vat_rate)
        items.append(
            {
                "item_code": code,
                "item_name": line.description[:140],
                "description": line.description,
                "qty": _decimal(line.quantity),
                "uom": erp_uom(line.unit),
                "rate": _decimal(line.unit_price_net),
                "amount": _decimal(line.total_net),
                "tax_rate": _decimal(percent),
                "tax_amount": _decimal(line_tax),
                "total_amount": _decimal(q2(line.total_net + line_tax)),
            }
        )

    payload: dict[str, Any] = {
        "naming_series": quotation_series,
        "quotation_to": "Customer",
        "party_name": offer.customer_name,
        "title": quotation_title(offer),
        "company": company,
        "transaction_date": approved_day.isoformat(),
        "valid_till": offer.valid_until.isoformat(),
        "order_type": "Sales",
        "currency": offer.currency.value,
        "conversion_rate": 1,
        "selling_price_list": selling_price_list,
        "price_list_currency": offer.currency.value,
        "plc_conversion_rate": 1,
        "items": items,
        "taxes": _tax_rows(_offer_tax_groups(offer), account_head=output_tax_account),
    }
    if offer.customer_contact_email:
        payload["contact_email"] = str(offer.customer_contact_email)
    if offer.payment_terms:
        payload["terms"] = offer.payment_terms
    return payload


def _unit(value: str | UnitOfMeasure) -> UnitOfMeasure:
    return value if isinstance(value, UnitOfMeasure) else UnitOfMeasure(value)


def _offer_items(offer: CustomerOffer) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for line in sorted(offer.lines, key=lambda entry: entry.position_number):
        percent = _vat_percent(line.vat_rate)
        line_tax = q2(line.total_net * line.vat_rate)
        items.append(
            {
                "item_code": item_code_for_offer_line(offer.offer_number, line.position_number),
                "item_name": line.description[:140],
                "description": line.description,
                "qty": _decimal(line.quantity),
                "uom": erp_uom(line.unit),
                "rate": _decimal(line.unit_price_net),
                "amount": _decimal(line.total_net),
                "tax_rate": _decimal(percent),
                "tax_amount": _decimal(line_tax),
                "total_amount": _decimal(q2(line.total_net + line_tax)),
            }
        )
    return items


def sales_order_payload(
    offer: CustomerOffer,
    *,
    company: str,
    selling_price_list: str,
    sales_order_series: str = "SAL-ORD-.YYYY.-",
    output_tax_account: str = "VAT",
) -> dict[str, Any]:
    """Map an accepted offer to an ERPNext Sales Order."""

    order_date = (
        offer.approved_at.astimezone(UTC).date()
        if offer.approved_at is not None
        else offer.created_at.astimezone(UTC).date()
    )
    payload: dict[str, Any] = {
        "naming_series": sales_order_series,
        "customer": offer.customer_name,
        "customer_name": offer.customer_name,
        "po_no": f"YAS-{offer.offer_number}",
        "transaction_date": order_date.isoformat(),
        "delivery_date": offer.valid_until.isoformat(),
        "company": company,
        "order_type": "Sales",
        "currency": offer.currency.value,
        "conversion_rate": 1,
        "selling_price_list": selling_price_list,
        "price_list_currency": offer.currency.value,
        "plc_conversion_rate": 1,
        "items": _offer_items(offer),
        "taxes": _tax_rows(_offer_tax_groups(offer), account_head=output_tax_account),
        "remarks": f"Yasmina offer {offer.offer_number}",
    }
    if offer.customer_contact_email:
        payload["contact_email"] = str(offer.customer_contact_email)
    if offer.payment_terms:
        payload["payment_terms_template"] = offer.payment_terms
    return payload


def purchase_order_payload(
    purchase_order: PurchaseOrderView,
    *,
    company: str,
    buying_price_list: str,
    purchase_order_series: str = "PUR-ORD-.YYYY.-",
) -> dict[str, Any]:
    """Map a Yasmina purchase order to an ERPNext Purchase Order."""

    schedule_date = purchase_order.expected_delivery_date or purchase_order.order_date
    items: list[dict[str, Any]] = []
    for line in purchase_order.lines:
        items.append(
            {
                "item_code": f"YAS-{_safe_code(purchase_order.po_number)}-{line.line_number}"[
                    :_MAX_ITEM_CODE_LENGTH
                ],
                "item_name": line.description[:140],
                "description": line.description,
                "qty": _decimal(line.quantity),
                "uom": erp_uom(_unit(line.unit)),
                "rate": _decimal(line.unit_price_net),
                "amount": _decimal(line.total_net),
                "schedule_date": schedule_date.isoformat(),
            }
        )
    return {
        "naming_series": purchase_order_series,
        "supplier": purchase_order.supplier_name,
        "supplier_name": purchase_order.supplier_name,
        "transaction_date": purchase_order.order_date.isoformat(),
        "schedule_date": schedule_date.isoformat(),
        "company": company,
        "currency": purchase_order.currency,
        "conversion_rate": 1,
        "buying_price_list": buying_price_list,
        "price_list_currency": purchase_order.currency,
        "plc_conversion_rate": 1,
        "items": items,
        "remarks": f"Yasmina PO {purchase_order.po_number}",
    }


def _invoice_items(
    invoice: Invoice,
    offer: CustomerOffer | None,
) -> list[dict[str, Any]]:
    offer_lines = sorted(offer.lines, key=lambda entry: entry.position_number) if offer is not None else []
    items: list[dict[str, Any]] = []
    for index, line in enumerate(invoice.lines, start=1):
        position = offer_lines[index - 1].position_number if index <= len(offer_lines) else None
        code = (
            item_code_for_offer_line(offer.offer_number, position)
            if offer is not None and position is not None
            else f"YAS-INV-{_safe_code(invoice.invoice_number)}-{index}"[:_MAX_ITEM_CODE_LENGTH]
        )
        percent = _vat_percent(line.vat_rate)
        line_tax = q2(line.line_total * line.vat_rate)
        items.append(
            {
                "item_code": code,
                "item_name": line.name[:140],
                "description": line.description or line.name,
                "qty": _decimal(line.quantity),
                "uom": erp_uom(line.unit),
                "rate": _decimal(line.unit_price),
                "amount": _decimal(line.line_total),
                "tax_rate": _decimal(percent),
                "tax_amount": _decimal(line_tax),
                "total_amount": _decimal(q2(line.line_total + line_tax)),
            }
        )
    return items


def sales_invoice_payload(
    stored: StoredInvoice,
    offer: CustomerOffer | None,
    *,
    company: str,
    selling_price_list: str,
    sales_invoice_series: str = "SINV-.YYYY.-",
    output_tax_account: str = "VAT",
) -> dict[str, Any]:
    """Map a Yasmina customer invoice to an ERPNext Sales Invoice."""

    invoice = stored.invoice
    taxes = _tax_rows(
        vat_tax_groups(invoice),
        account_head=output_tax_account,
    )
    return {
        "naming_series": sales_invoice_series,
        "customer": invoice.buyer.name,
        "customer_name": invoice.buyer.name,
        "posting_date": invoice.issue_date.isoformat(),
        "due_date": invoice.due_date.isoformat(),
        "company": company,
        "currency": invoice.currency.value,
        "conversion_rate": 1,
        "selling_price_list": selling_price_list,
        "price_list_currency": invoice.currency.value,
        "plc_conversion_rate": 1,
        "items": _invoice_items(invoice, offer),
        "taxes": taxes,
        "remarks": f"Yasmina invoice {invoice.invoice_number}",
        "po_no": (
            offer.customer_reference
            if offer is not None and offer.customer_reference
            else invoice.order_reference
        ),
    }


def credit_note_payload(
    note: StoredCreditNote,
    original: StoredInvoice,
    *,
    company: str,
    selling_price_list: str,
    sales_invoice_series: str = "SINV-.YYYY.-",
    sales_invoice_name: str | None = None,
    output_tax_account: str = "VAT",
) -> dict[str, Any]:
    """Map a Yasmina credit note (Gutschrift) to an ERPNext return Sales Invoice."""

    invoice = original.invoice
    items: list[dict[str, Any]] = []
    grouped: dict[Decimal, Decimal] = {}
    for index, line in enumerate(note.lines, start=1):
        description = str(line.get("description") or f"Credit note {note.credit_note_number}")
        net_amount = abs(Decimal(str(line.get("net_amount") or "0")))
        try:
            vat_rate = Decimal(str(line.get("vat_rate") or "0"))
        except Exception:
            vat_rate = Decimal("0")
        vat_rate = max(Decimal("0"), min(Decimal("1"), vat_rate))
        percent = _vat_percent(vat_rate)
        raw_tax = line.get("tax_amount")
        if raw_tax is None:
            line_tax = q2(net_amount * vat_rate)
        else:
            try:
                line_tax = abs(q2(Decimal(str(raw_tax))))
            except Exception:
                line_tax = q2(net_amount * vat_rate)
        signed_line_tax = _negative_money(line_tax)
        grouped[vat_rate] = grouped.get(vat_rate, Decimal("0.00")) + net_amount
        items.append(
            {
                "item_code": (
                    f"YAS-CN-{_safe_code(note.credit_note_number)}-{index}"[:_MAX_ITEM_CODE_LENGTH]
                ),
                "item_name": description[:140],
                "description": description,
                "qty": -1,
                "uom": "Nos",
                "rate": _decimal(net_amount),
                "amount": _decimal(-net_amount),
                "tax_rate": _decimal(percent),
                "tax_amount": _decimal(signed_line_tax),
                "total_amount": _decimal(-q2(net_amount + line_tax)),
            }
        )
    tax_groups: list[tuple[Decimal, Decimal, Decimal]] = []
    raw_breakdown = getattr(note, "vat_breakdown", None) or ()
    for item in raw_breakdown:
        try:
            rate = Decimal(str(item.get("rate") or "0"))
            taxable_raw = item.get("taxable_amount", item.get("base")) or "0"
            tax_raw = item.get("tax_amount", item.get("vat")) or "0"
            taxable_amount = Decimal(str(taxable_raw))
            tax_amount = Decimal(str(tax_raw))
        except Exception:
            continue
        rate = max(Decimal("0"), min(Decimal("1"), rate))
        tax_groups.append((rate, _negative_money(taxable_amount), _negative_money(tax_amount)))
    if not tax_groups:
        tax_groups = [
            (rate, _negative_money(grouped[rate]), _negative_money(q2(grouped[rate] * rate)))
            for rate in sorted(grouped)
        ]
    tax_groups.sort(key=lambda group: group[0])
    return {
        "naming_series": sales_invoice_series,
        "customer": invoice.buyer.name,
        "customer_name": invoice.buyer.name,
        "posting_date": note.issue_date.isoformat(),
        "due_date": note.issue_date.isoformat(),
        "company": company,
        "currency": invoice.currency.value,
        "conversion_rate": 1,
        "selling_price_list": selling_price_list,
        "price_list_currency": invoice.currency.value,
        "plc_conversion_rate": 1,
        "is_return": 1,
        "return_against": sales_invoice_name or invoice.invoice_number,
        "items": items,
        "taxes": _tax_rows(tax_groups, account_head=output_tax_account),
        "remarks": (f"Yasmina credit note {note.credit_note_number} for invoice {invoice.invoice_number}"),
        "po_no": invoice.order_reference,
    }


def purchase_invoice_payload(
    invoice: SupplierInvoiceView,
    *,
    company: str,
    buying_price_list: str,
    purchase_invoice_series: str = "PINV-.YYYY.-",
    input_tax_account: str = "Input VAT",
) -> dict[str, Any]:
    """Map a booked supplier invoice to an ERPNext Purchase Invoice."""

    items: list[dict[str, Any]] = []
    try:
        vat_rate = Decimal(str(invoice.vat_rate or "0"))
    except Exception:
        vat_rate = Decimal("0")
    vat_rate = max(Decimal("0"), min(Decimal("1"), vat_rate))
    percent = _vat_percent(vat_rate)
    for index, line in enumerate(invoice.lines, start=1):
        line_tax = q2(line.total_net * vat_rate)
        items.append(
            {
                "item_code": f"YAS-PINV-{_safe_code(invoice.invoice_number)}-{index}"[:_MAX_ITEM_CODE_LENGTH],
                "item_name": line.description[:140],
                "description": line.description,
                "qty": _decimal(line.quantity),
                "uom": erp_uom(_unit(line.unit)),
                "rate": _decimal(line.unit_price_net),
                "amount": _decimal(line.total_net),
                "tax_rate": _decimal(percent),
                "tax_amount": _decimal(line_tax),
                "total_amount": _decimal(q2(line.total_net + line_tax)),
            }
        )
    total_net = q2(invoice.total_net)
    return {
        "naming_series": purchase_invoice_series,
        "supplier": invoice.supplier_name,
        "supplier_name": invoice.supplier_name,
        "bill_no": invoice.invoice_number,
        "bill_date": invoice.invoice_date.isoformat(),
        "posting_date": invoice.invoice_date.isoformat(),
        "due_date": invoice.due_date.isoformat() if invoice.due_date else None,
        "company": company,
        "currency": invoice.currency,
        "conversion_rate": 1,
        "buying_price_list": buying_price_list,
        "price_list_currency": invoice.currency,
        "plc_conversion_rate": 1,
        "items": items,
        "taxes": _tax_rows(
            [(vat_rate, total_net, q2(total_net * vat_rate))],
            account_head=input_tax_account,
        ),
        "remarks": f"Yasmina purchase invoice {invoice.invoice_number}",
    }


def payment_entry_payload(
    stored: StoredInvoice,
    *,
    amount: Decimal,
    reference: str | None,
    company: str,
    payment_entry_series: str = "ACC-PAY-.YYYY.-",
    paid_from: str | None = None,
    paid_to: str | None = None,
    sales_invoice_name: str | None = None,
    payment_date: date | None = None,
) -> dict[str, Any]:
    """Map a recorded customer payment to an ERPNext Payment Entry."""

    invoice = stored.invoice
    posting_date = (payment_date or invoice.issue_date).isoformat()
    payload: dict[str, Any] = {
        "naming_series": payment_entry_series,
        "payment_type": "Receive",
        "party_type": "Customer",
        "party": invoice.buyer.name,
        "paid_amount": _decimal(q2(amount)),
        "received_amount": _decimal(q2(amount)),
        "reference_no": reference or invoice.invoice_number,
        "reference_date": posting_date,
        "posting_date": posting_date,
        "company": company,
        "currency": invoice.currency.value,
        "references": [
            {
                "reference_doctype": "Sales Invoice",
                "reference_name": sales_invoice_name or invoice.invoice_number,
                "allocated_amount": _decimal(q2(amount)),
            }
        ],
    }
    if paid_from:
        payload["paid_from"] = paid_from
    if paid_to:
        payload["paid_to"] = paid_to
    return payload


class ERPNextClient:
    """Async, retrying ERPNext client with explicit idempotency semantics."""

    def __init__(
        self,
        settings: Settings,
        *,
        client: httpx.AsyncClient | None = None,
        sleep: Callable[[float], Awaitable[None]] | None = None,
    ) -> None:
        self.settings = settings
        self._client = client
        self._sleep = sleep or asyncio.sleep

    @property
    def configured(self) -> bool:
        return bool(
            self.settings.erpnext_enabled
            and self.settings.erpnext_base_url
            and self.settings.erpnext_api_key
            and self.settings.erpnext_api_key.get_secret_value()
            and self.settings.erpnext_api_secret
            and self.settings.erpnext_api_secret.get_secret_value()
        )

    @property
    def _base_url(self) -> str:
        return self.settings.erpnext_base_url.rstrip("/")

    def _headers(self) -> dict[str, str]:
        if not self.configured:
            raise ERPNextNotConfigured("ERPNext API key/secret are not configured")
        assert self.settings.erpnext_api_key is not None
        assert self.settings.erpnext_api_secret is not None
        token = (
            f"{self.settings.erpnext_api_key.get_secret_value()}:"
            f"{self.settings.erpnext_api_secret.get_secret_value()}"
        )
        return {
            "Authorization": f"token {token}",
            "Accept": "application/json",
            "Content-Type": "application/json",
        }

    async def aclose(self) -> None:
        if self._client is not None:
            await self._client.aclose()

    async def _send(
        self,
        method: str,
        url: str,
        *,
        params: Mapping[str, Any] | None,
        payload: Mapping[str, Any] | None,
    ) -> httpx.Response:
        headers = self._headers()
        if self._client is not None:
            return await self._client.request(
                method,
                url,
                params=params,
                json=payload,
                headers=headers,
            )
        async with httpx.AsyncClient(timeout=self.settings.erpnext_timeout_seconds) as client:
            return await client.request(
                method,
                url,
                params=params,
                json=payload,
                headers=headers,
            )

    async def _request(
        self,
        method: str,
        path: str,
        *,
        params: Mapping[str, Any] | None = None,
        payload: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        url = f"{self._base_url}{path}"
        last_error: str | None = None

        for attempt in range(self.settings.erpnext_max_retries + 1):
            try:
                response = await self._send(method, url, params=params, payload=payload)
            except httpx.HTTPError as exc:
                last_error = str(exc)
                if attempt >= self.settings.erpnext_max_retries:
                    raise ERPNextError(f"ERPNext request failed: {last_error}") from exc
                await self._sleep(self.settings.erpnext_retry_backoff_seconds * (2**attempt))
                continue

            if response.status_code in _RETRY_STATUSES and attempt < self.settings.erpnext_max_retries:
                delay = self._retry_delay(response, attempt)
                await self._sleep(delay)
                continue

            if not 200 <= response.status_code < 300:
                detail = response.text.strip()[:1000]
                raise ERPNextError(
                    f"ERPNext {method} {path} returned {response.status_code}: {detail}",
                    status_code=response.status_code,
                )

            if not response.content:
                return {}
            try:
                data = response.json()
            except ValueError as exc:
                raise ERPNextError("ERPNext returned a non-JSON response") from exc
            if not isinstance(data, dict):
                raise ERPNextError("ERPNext returned an unexpected JSON document")
            return data

        raise ERPNextError(f"ERPNext request failed after retries: {last_error or 'unknown error'}")

    def _retry_delay(self, response: httpx.Response, attempt: int) -> float:
        retry_after = response.headers.get("Retry-After", "").strip()
        if retry_after.isdigit():
            return min(float(retry_after), 30.0)
        backoff: float = float(self.settings.erpnext_retry_backoff_seconds)
        return float(backoff * (2**attempt))

    async def _find_one(
        self,
        doctype: str,
        filters: Sequence[Sequence[str]],
    ) -> dict[str, Any] | None:
        params = {
            "filters": json.dumps(filters, separators=(",", ":")),
            "fields": json.dumps(["name"]),
            "limit_page_length": 1,
        }
        data = await self._request(
            "GET",
            f"/api/resource/{quote(doctype, safe='')}",
            params=params,
        )
        rows = data.get("data", [])
        if not isinstance(rows, list) or not rows:
            return None
        first = rows[0]
        return first if isinstance(first, dict) else None

    async def _create(self, doctype: str, payload: Mapping[str, Any]) -> dict[str, Any]:
        data = await self._request(
            "POST",
            f"/api/resource/{quote(doctype, safe='')}",
            payload=payload,
        )
        created = data.get("data")
        if not isinstance(created, dict) or not created.get("name"):
            raise ERPNextError(f"ERPNext did not return a created {doctype} document")
        return created

    async def _update(
        self,
        doctype: str,
        name: str,
        payload: Mapping[str, Any],
    ) -> dict[str, Any]:
        data = await self._request(
            "PUT",
            f"/api/resource/{quote(doctype, safe='')}/{quote(name, safe='')}",
            payload=payload,
        )
        updated = data.get("data")
        return updated if isinstance(updated, dict) else {"name": name}

    async def sync_item(self, item: ERPItem) -> ERPSyncResult:
        """Create or update an ERPNext Item keyed by ``item_code``."""

        if not item.item_group:
            item = ERPItem(
                item_code=item.item_code,
                item_name=item.item_name,
                unit=item.unit,
                description=item.description,
                item_group=self.settings.erpnext_item_group,
            )
        existing = await self._find_one("Item", [["Item", "item_code", "=", item.item_code]])
        payload = item_payload(item)
        update_payload: dict[str, Any] = {
            key: payload[key]
            for key in ("item_name", "item_group", "stock_uom", "description")
            if key in payload
        }
        if existing:
            name = str(existing["name"])
            await self._update("Item", name, update_payload)
            return ERPSyncResult("Item", name, False)

        try:
            created = await self._create("Item", payload)
        except ERPNextError as exc:
            if exc.status_code not in _DUPLICATE_STATUSES:
                raise
            existing = await self._find_one("Item", [["Item", "item_code", "=", item.item_code]])
            if existing is None:
                raise
            return ERPSyncResult("Item", str(existing["name"]), False)
        return ERPSyncResult("Item", str(created["name"]), True)

    async def sync_items(self, items: Sequence[ERPItem]) -> list[ERPSyncResult]:
        """Synchronize a batch of Items sequentially to respect ERPNext rate limits."""

        return [await self.sync_item(item) for item in items]

    async def sync_supplier(self, name: str, email: str | None = None) -> ERPSyncResult:
        """Create or update an ERPNext Supplier keyed by ``supplier_name``."""

        existing = await self._find_one("Supplier", [["Supplier", "supplier_name", "=", name]])
        payload = supplier_payload(name, email)
        if existing:
            supplier_id = str(existing["name"])
            await self._update("Supplier", supplier_id, payload)
            return ERPSyncResult("Supplier", supplier_id, False)
        try:
            created = await self._create("Supplier", payload)
        except ERPNextError as exc:
            if exc.status_code not in _DUPLICATE_STATUSES:
                raise
            existing = await self._find_one("Supplier", [["Supplier", "supplier_name", "=", name]])
            if existing is None:
                raise
            return ERPSyncResult("Supplier", str(existing["name"]), False)
        return ERPSyncResult("Supplier", str(created["name"]), True)

    async def sync_suppliers(
        self,
        suppliers: Sequence[tuple[str, str | None]],
    ) -> list[ERPSyncResult]:
        """Synchronize a batch of ``(name, email)`` supplier records."""

        return [await self.sync_supplier(name, email) for name, email in suppliers]

    async def ensure_customer(self, name: str, email: str | None = None) -> ERPSyncResult:
        """Resolve the quotation party, creating a Customer when necessary."""

        existing = await self._find_one("Customer", [["Customer", "customer_name", "=", name]])
        if existing:
            return ERPSyncResult("Customer", str(existing["name"]), False)
        payload: dict[str, Any] = {"customer_name": name, "customer_type": "Company"}
        if email:
            payload["email_id"] = email
        try:
            created = await self._create("Customer", payload)
        except ERPNextError as exc:
            if exc.status_code not in _DUPLICATE_STATUSES:
                raise
            existing = await self._find_one("Customer", [["Customer", "customer_name", "=", name]])
            if existing is None:
                raise
            return ERPSyncResult("Customer", str(existing["name"]), False)
        return ERPSyncResult("Customer", str(created["name"]), True)

    def _assert_human_approval(self, offer: CustomerOffer) -> None:
        if not (
            offer.ed25519_approval_signature
            and offer.approval_payload_hash
            and offer.approved_by
            and offer.approved_at
        ):
            raise ERPNextError("refusing to create an ERPNext Quotation without human approval")
        if not self.settings.ed25519_approval_public_key:
            raise ERPNextError("refusing to create an ERPNext Quotation without a configured approval key")
        if not verify_offer_signature(offer, self.settings.ed25519_approval_public_key):
            raise ERPNextError("refusing to create an ERPNext Quotation with an invalid approval signature")

    async def create_quotation(self, offer: CustomerOffer) -> ERPQuotation:
        """Create (or return) the ERPNext Quotation for an approved offer."""

        self._assert_human_approval(offer)
        title = quotation_title(offer)
        existing = await self._find_one("Quotation", [["Quotation", "title", "=", title]])
        if existing:
            return ERPQuotation(
                name=str(existing["name"]),
                title=title,
                created=False,
                payload={},
            )

        await self.ensure_customer(
            offer.customer_name,
            email=str(offer.customer_contact_email) if offer.customer_contact_email else None,
        )
        for line in sorted(offer.lines, key=lambda entry: entry.position_number):
            await self.sync_item(
                ERPItem(
                    item_code=item_code_for_offer_line(offer.offer_number, line.position_number),
                    item_name=line.description,
                    unit=line.unit,
                    description=line.description,
                    item_group=self.settings.erpnext_item_group,
                )
            )

        payload = quotation_payload(
            offer,
            company=self.settings.erpnext_company,
            selling_price_list=self.settings.erpnext_selling_price_list,
            quotation_series=self.settings.erpnext_quotation_series,
            output_tax_account=self.settings.erpnext_output_tax_account,
        )
        try:
            created = await self._create("Quotation", payload)
        except ERPNextError as exc:
            if exc.status_code not in _DUPLICATE_STATUSES:
                raise
            existing = await self._find_one("Quotation", [["Quotation", "title", "=", title]])
            if existing is None:
                raise
            return ERPQuotation(
                name=str(existing["name"]),
                title=title,
                created=False,
                payload=payload,
            )
        return ERPQuotation(
            name=str(created["name"]),
            title=title,
            created=True,
            payload=payload,
        )

    async def _upsert_document(
        self,
        doctype: str,
        filters: Sequence[Sequence[str]],
        payload: Mapping[str, Any],
    ) -> ERPSyncResult:
        """Create one document unless its deterministic reference already exists."""

        existing = await self._find_one(doctype, filters)
        if existing:
            return ERPSyncResult(doctype, str(existing["name"]), False)
        try:
            created = await self._create(doctype, payload)
        except ERPNextError as exc:
            if exc.status_code not in _DUPLICATE_STATUSES:
                raise
            existing = await self._find_one(doctype, filters)
            if existing is None:
                raise
            return ERPSyncResult(doctype, str(existing["name"]), False)
        return ERPSyncResult(doctype, str(created["name"]), True)

    async def create_sales_order(self, offer: CustomerOffer) -> ERPSyncResult:
        """Create (or return) the ERPNext Sales Order for an accepted offer."""

        reference = f"YAS-{offer.offer_number}"
        await self.ensure_customer(
            offer.customer_name,
            email=str(offer.customer_contact_email) if offer.customer_contact_email else None,
        )
        payload = sales_order_payload(
            offer,
            company=self.settings.erpnext_company,
            selling_price_list=self.settings.erpnext_selling_price_list,
            sales_order_series=self.settings.erpnext_sales_order_series,
            output_tax_account=self.settings.erpnext_output_tax_account,
        )
        for line, item in zip(
            sorted(offer.lines, key=lambda entry: entry.position_number),
            payload["items"],
            strict=True,
        ):
            await self.sync_item(
                ERPItem(
                    item_code=item["item_code"],
                    item_name=line.description,
                    unit=line.unit,
                    description=line.description,
                    item_group=self.settings.erpnext_item_group,
                )
            )
        return await self._upsert_document(
            "Sales Order",
            [["Sales Order", "po_no", "=", reference]],
            payload,
        )

    async def create_purchase_order(self, purchase_order: PurchaseOrderView) -> ERPSyncResult:
        """Create (or return) the ERPNext Purchase Order for a Yasmina PO."""

        await self.sync_supplier(
            purchase_order.supplier_name,
            purchase_order.supplier_contact_email,
        )
        payload = purchase_order_payload(
            purchase_order,
            company=self.settings.erpnext_company,
            buying_price_list=self.settings.erpnext_buying_price_list,
            purchase_order_series=self.settings.erpnext_purchase_order_series,
        )
        for line, item in zip(purchase_order.lines, payload["items"], strict=True):
            await self.sync_item(
                ERPItem(
                    item_code=item["item_code"],
                    item_name=line.description,
                    unit=_unit(line.unit),
                    description=line.description,
                    item_group=self.settings.erpnext_item_group,
                )
            )
        return await self._upsert_document(
            "Purchase Order",
            [["Purchase Order", "remarks", "=", payload["remarks"]]],
            payload,
        )

    async def create_sales_invoice(
        self,
        stored: StoredInvoice,
        offer: CustomerOffer | None = None,
    ) -> ERPSyncResult:
        """Create (or return) the ERPNext Sales Invoice for a Yasmina invoice."""

        invoice = stored.invoice
        await self.ensure_customer(
            invoice.buyer.name,
            email=str(invoice.buyer.email) if invoice.buyer.email else None,
        )
        payload = sales_invoice_payload(
            stored,
            offer,
            company=self.settings.erpnext_company,
            selling_price_list=self.settings.erpnext_selling_price_list,
            sales_invoice_series=self.settings.erpnext_sales_invoice_series,
            output_tax_account=self.settings.erpnext_output_tax_account,
        )
        for line, item in zip(invoice.lines, payload["items"], strict=True):
            await self.sync_item(
                ERPItem(
                    item_code=item["item_code"],
                    item_name=line.name,
                    unit=line.unit,
                    description=line.description or line.name,
                    item_group=self.settings.erpnext_item_group,
                )
            )
        return await self._upsert_document(
            "Sales Invoice",
            [["Sales Invoice", "remarks", "=", payload["remarks"]]],
            payload,
        )

    async def create_credit_note(
        self,
        note: StoredCreditNote,
        original: StoredInvoice,
        *,
        sales_invoice_name: str | None = None,
    ) -> ERPSyncResult:
        """Create (or return) the ERPNext return Sales Invoice for a credit note."""

        invoice = original.invoice
        await self.ensure_customer(
            invoice.buyer.name,
            email=str(invoice.buyer.email) if invoice.buyer.email else None,
        )
        payload = credit_note_payload(
            note,
            original,
            company=self.settings.erpnext_company,
            selling_price_list=self.settings.erpnext_selling_price_list,
            sales_invoice_series=self.settings.erpnext_sales_invoice_series,
            sales_invoice_name=sales_invoice_name,
            output_tax_account=self.settings.erpnext_output_tax_account,
        )
        for item in payload["items"]:
            await self.sync_item(
                ERPItem(
                    item_code=item["item_code"],
                    item_name=item["item_name"],
                    unit=UnitOfMeasure.NOT_APPLICABLE,
                    description=item["description"],
                    item_group=self.settings.erpnext_item_group,
                )
            )
        return await self._upsert_document(
            "Sales Invoice",
            [["Sales Invoice", "remarks", "=", payload["remarks"]]],
            payload,
        )

    async def create_purchase_invoice(
        self,
        invoice: SupplierInvoiceView,
    ) -> ERPSyncResult:
        """Create (or return) the ERPNext Purchase Invoice for a booked invoice."""

        await self.sync_supplier(invoice.supplier_name)
        payload = purchase_invoice_payload(
            invoice,
            company=self.settings.erpnext_company,
            buying_price_list=self.settings.erpnext_buying_price_list,
            purchase_invoice_series=self.settings.erpnext_purchase_invoice_series,
            input_tax_account=self.settings.erpnext_input_tax_account,
        )
        for line, item in zip(invoice.lines, payload["items"], strict=True):
            await self.sync_item(
                ERPItem(
                    item_code=item["item_code"],
                    item_name=line.description,
                    unit=_unit(line.unit),
                    description=line.description,
                    item_group=self.settings.erpnext_item_group,
                )
            )
        return await self._upsert_document(
            "Purchase Invoice",
            [
                ["Purchase Invoice", "bill_no", "=", invoice.invoice_number],
                ["Purchase Invoice", "supplier", "=", invoice.supplier_name],
            ],
            payload,
        )

    async def create_payment_entry(
        self,
        stored: StoredInvoice,
        *,
        amount: Decimal,
        reference: str | None = None,
        sales_invoice_name: str | None = None,
        payment_date: date | None = None,
    ) -> ERPSyncResult:
        """Create (or return) an ERPNext customer Payment Entry."""

        payload = payment_entry_payload(
            stored,
            amount=amount,
            reference=reference,
            company=self.settings.erpnext_company,
            payment_entry_series=self.settings.erpnext_payment_entry_series,
            paid_from=self.settings.erpnext_payment_paid_from,
            paid_to=self.settings.erpnext_payment_paid_to,
            sales_invoice_name=sales_invoice_name,
            payment_date=payment_date,
        )
        return await self._upsert_document(
            "Payment Entry",
            [
                ["Payment Entry", "reference_no", "=", payload["reference_no"]],
                ["Payment Entry", "party", "=", payload["party"]],
            ],
            payload,
        )
