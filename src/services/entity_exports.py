"""Dataset mappings for the operational XLSX/PDF exports."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from decimal import Decimal, InvalidOperation
from typing import Any

from src.repositories.master_data_repository import CustomerView, SupplierView
from src.repositories.tender_repository import StoredTender
from src.services.award_intelligence import AwardFilter, AwardIntelligenceService
from src.services.data_exports import ExportColumn, ExportDataset, ExportTable

__all__ = [
    "build_customer_dataset",
    "build_market_dataset",
    "build_supplier_dataset",
    "build_tender_dataset",
]

_RELATIONSHIP_LABELS = {
    "supplier": "Supplier",
    "subcontracting_partner": "Subcontracting partner",
    "competitor": "Competitor",
}
_SIZE_LABELS = {"small": "Small", "medium": "Medium", "large": "Large"}
_TENDER_ESTIMATE_KEYS = (
    "estimated_value",
    "estimated_value_net",
    "estimated_value_eur",
    "budget",
    "contract_value",
)


def _join(*values: Any, separator: str = " · ") -> str:
    return separator.join(str(value) for value in values if value not in (None, ""))


def _state(city: str | None, postal_code: str | None) -> str:
    from src.services.award_intelligence import resolve_bundesland

    return resolve_bundesland(city=city, postal_code=postal_code) or ""


def _relationship(value: Any) -> str:
    return _RELATIONSHIP_LABELS.get(str(value), str(value) if value else "")


def _status(value: Any) -> str:
    if isinstance(value, bool):
        return "Active" if value else "Inactive"
    return str(getattr(value, "value", value) or "")


def _winner_rows(response: Mapping[str, Any]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for winner in response.get("winners", []):
        states = ", ".join(
            f"{item.get('bundesland')} ({item.get('count')})"
            for item in winner.get("bundesland_breakdown", [])
        )
        years = ", ".join(
            str(item.get("year"))
            for item in winner.get("yearly_breakdown", [])
            if item.get("wins_count", 0) > 0
        )
        rows.append(
            {
                "winner_name": winner.get("winner_name"),
                "size_tier": _SIZE_LABELS.get(
                    str(winner.get("estimated_size_tier")), str(winner.get("estimated_size_tier"))
                ),
                "wins_count": winner.get("wins_count"),
                "win_share_count_pct": winner.get("win_share_count_pct"),
                "total_awarded_value_net": winner.get("total_awarded_value_net"),
                "bundeslaender": states,
                "years": years,
                "contact": _join(
                    winner.get("winner_email"),
                    winner.get("winner_phone"),
                    winner.get("winner_website"),
                ),
                "address": _join(
                    winner.get("winner_street"),
                    _join(winner.get("winner_postal_code"), winner.get("winner_city"), separator=" "),
                    winner.get("winner_bundesland"),
                    winner.get("winner_country"),
                    separator=", ",
                ),
                "linked_supplier": "Linked" if winner.get("linked_supplier_id") else "Not linked",
            }
        )
    return rows


def _award_rows(response: Mapping[str, Any]) -> list[dict[str, Any]]:
    return [
        {
            "source_notice_id": award.get("source_notice_id"),
            "tender_reference": award.get("tender_reference"),
            "title": award.get("title"),
            "winner_name": award.get("winner_name"),
            "winner_bundesland": award.get("winner_bundesland"),
            "contracting_authority": award.get("contracting_authority"),
            "award_date": award.get("award_date"),
            "award_year": award.get("award_year"),
            "awarded_value_net": award.get("awarded_value_net"),
            "cpv_codes": ", ".join(award.get("cpv_codes", [])),
            "notice_url": award.get("notice_url"),
        }
        for award in response.get("awards", [])
    ]


async def build_market_dataset(
    service: AwardIntelligenceService,
    filters: AwardFilter,
    *,
    scope: str,
    size_tier: str | None,
    filter_labels: Mapping[str, str],
) -> ExportDataset:
    winners_response: Mapping[str, Any] = (
        await service.winners(
            filters,
            size_tier=size_tier,
            sort_by="wins_count",
            sort_dir="desc",
            limit=1_000_000,
            offset=0,
        )
        if scope == "winners"
        else {"winners": []}
    )
    awards_response = await service.awards(
        filters,
        size_tier=size_tier,
        sort_by="award_date",
        sort_dir="desc",
        limit=1_000_000,
        offset=0,
    )
    tables: list[ExportTable] = []
    if scope == "winners":
        tables.append(
            ExportTable(
                name="Winners Summary",
                title="Winning companies",
                columns=(
                    ExportColumn("winner_name", "Winner", weight=3.2, wrap=True),
                    ExportColumn("size_tier", "Size tier", weight=1.0),
                    ExportColumn("wins_count", "Wins", kind="int", weight=0.8),
                    ExportColumn("win_share_count_pct", "Win share", kind="percent", weight=1.0),
                    ExportColumn("total_awarded_value_net", "Awarded volume", kind="currency", weight=1.5),
                    ExportColumn("bundeslaender", "Bundesländer", weight=2.4, wrap=True),
                    ExportColumn("years", "Active years", weight=1.4),
                    ExportColumn("contact", "Contact", weight=2.2, wrap=True),
                    ExportColumn("address", "Address", weight=2.8, wrap=True),
                    ExportColumn("linked_supplier", "Supplier status", weight=1.0),
                ),
                rows=_winner_rows(winners_response),
            )
        )
    tables.append(
        ExportTable(
            name="All Awarded Contracts",
            title="Awarded contracts",
            columns=(
                ExportColumn("source_notice_id", "Notice ID", weight=1.2),
                ExportColumn("tender_reference", "Tender reference", weight=1.4),
                ExportColumn("title", "Tender title", weight=3.6, wrap=True),
                ExportColumn("winner_name", "Winner", weight=2.6, wrap=True),
                ExportColumn("winner_bundesland", "Bundesland", weight=1.2),
                ExportColumn("contracting_authority", "Contracting authority", weight=2.8, wrap=True),
                ExportColumn("award_date", "Award date", kind="date", weight=1.1),
                ExportColumn("award_year", "Year", kind="int", weight=0.8),
                ExportColumn("awarded_value_net", "Net value", kind="currency", weight=1.4),
                ExportColumn("cpv_codes", "CPV codes", weight=1.6, wrap=True),
                ExportColumn("notice_url", "Notice URL", weight=2.0, wrap=True),
            ),
            rows=_award_rows(awards_response),
        )
    )
    winners_scope = scope == "winners"
    return ExportDataset(
        filename_base="yasmina-market-winners" if winners_scope else "yasmina-awarded-contracts",
        title="Market Winners" if winners_scope else "Awarded Contracts",
        tables=tuple(tables),
        filters=filter_labels,
    )


def build_supplier_dataset(
    rows: Sequence[SupplierView],
    *,
    filter_labels: Mapping[str, str],
) -> ExportDataset:
    table = ExportTable(
        name="Suppliers",
        title="Suppliers",
        columns=(
            ExportColumn("name", "Supplier", weight=2.8, wrap=True),
            ExportColumn("relationship_type", "Relationship type", weight=1.4),
            ExportColumn("product_categories", "Categories / tags", weight=2.2, wrap=True),
            ExportColumn("street", "Street", weight=1.8, wrap=True),
            ExportColumn("postal_code", "Postal code", weight=1.0),
            ExportColumn("city", "City", weight=1.4),
            ExportColumn("bundesland", "Bundesland", weight=1.3),
            ExportColumn("country_code", "Country", weight=0.8),
            ExportColumn("email", "Email", weight=1.8),
            ExportColumn("phone", "Phone", weight=1.3),
            ExportColumn("website", "Website", weight=2.0, wrap=True),
            ExportColumn("vat_id", "VAT / tax ID", weight=1.2),
            ExportColumn("status", "Status", weight=0.8),
            ExportColumn("notes", "Notes", weight=2.8, wrap=True),
        ),
        rows=[
            {
                "name": row.name,
                "relationship_type": _relationship(row.relationship_type),
                "product_categories": ", ".join(row.product_categories),
                "street": row.street,
                "postal_code": row.postal_code,
                "city": row.city,
                "bundesland": _state(row.city, row.postal_code),
                "country_code": row.country_code,
                "email": row.email,
                "phone": row.phone,
                "website": row.website,
                "vat_id": "",
                "status": _status(row.is_active),
                "notes": row.notes,
            }
            for row in rows
        ],
    )
    return ExportDataset(
        filename_base="yasmina-suppliers",
        title="Suppliers",
        tables=(table,),
        filters=filter_labels,
    )


def build_customer_dataset(
    rows: Sequence[CustomerView],
    *,
    filter_labels: Mapping[str, str],
) -> ExportDataset:
    table = ExportTable(
        name="Customers",
        title="Customers",
        columns=(
            ExportColumn("name", "Customer", weight=2.8, wrap=True),
            ExportColumn("legal_name", "Legal name", weight=2.6, wrap=True),
            ExportColumn("street", "Street", weight=1.8, wrap=True),
            ExportColumn("postal_code", "Postal code", weight=1.0),
            ExportColumn("city", "City", weight=1.4),
            ExportColumn("bundesland", "Bundesland", weight=1.3),
            ExportColumn("country_code", "Country", weight=0.8),
            ExportColumn("email", "Email", weight=1.8),
            ExportColumn("phone", "Phone", weight=1.3),
            ExportColumn("vat_id", "VAT / tax ID", weight=1.2),
            ExportColumn("leitweg_id", "Leitweg-ID", weight=1.4),
            ExportColumn("status", "Status", weight=0.8),
            ExportColumn("notes", "Notes", weight=2.8, wrap=True),
        ),
        rows=[
            {
                "name": row.name,
                "legal_name": row.legal_name,
                "street": row.street,
                "postal_code": row.postal_code,
                "city": row.city,
                "bundesland": _state(row.city, row.postal_code),
                "country_code": row.country_code,
                "email": row.contact_email,
                "phone": row.phone,
                "vat_id": row.vat_id,
                "leitweg_id": row.leitweg_id,
                "status": _status(row.is_active),
                "notes": row.notes,
            }
            for row in rows
        ],
    )
    return ExportDataset(
        filename_base="yasmina-customers",
        title="Customers",
        tables=(table,),
        filters=filter_labels,
    )


def _estimated_value(tender: Any) -> Any:
    for key in _TENDER_ESTIMATE_KEYS:
        value = tender.metadata.get(key)
        if value not in (None, ""):
            try:
                return Decimal(str(value))
            except (InvalidOperation, ValueError):
                return value
    return None


def _tender_url(tender: Any) -> str | None:
    for candidate in (tender.documents_url, tender.source_reference):
        if isinstance(candidate, str) and candidate.startswith(("http://", "https://")):
            return candidate
    return None


def build_tender_dataset(
    rows: Sequence[StoredTender],
    *,
    filter_labels: Mapping[str, str],
) -> ExportDataset:
    table = ExportTable(
        name="Tenders",
        title="Tenders",
        columns=(
            ExportColumn("tender_number", "Tender reference", weight=1.4),
            ExportColumn("title", "Title", weight=3.4, wrap=True),
            ExportColumn("status", "Status", weight=1.0),
            ExportColumn("fit_score", "Bid fit score", kind="int", weight=0.9),
            ExportColumn("recommendation", "Recommendation", weight=1.3),
            ExportColumn("authority", "Contracting authority", weight=2.6, wrap=True),
            ExportColumn("source", "Portal / source", weight=1.3),
            ExportColumn("publication_date", "Publication date", kind="date", weight=1.2),
            ExportColumn("submission_deadline", "Submission deadline", kind="datetime", weight=1.6),
            ExportColumn("cpv_codes", "CPV codes", weight=1.6, wrap=True),
            ExportColumn("estimated_value", "Estimated value", kind="currency", weight=1.4),
            ExportColumn("portal_url", "Portal URL", weight=2.2, wrap=True),
            ExportColumn("document_count", "Documents", kind="int", weight=0.8),
        ),
        rows=[
            {
                "tender_number": stored.tender.tender_number,
                "title": stored.tender.title,
                "status": _status(stored.tender.status),
                "fit_score": getattr(stored.qualification, "fit_score", None),
                "recommendation": _status(getattr(stored.qualification, "verdict", "unscored")),
                "authority": stored.tender.client_name,
                "source": _status(stored.tender.source_format),
                "publication_date": stored.tender.publication_date,
                "submission_deadline": stored.tender.submission_deadline,
                "cpv_codes": ", ".join(stored.tender.cpv_codes),
                "estimated_value": _estimated_value(stored.tender),
                "portal_url": _tender_url(stored.tender),
                "document_count": len(stored.documents),
            }
            for stored in rows
        ],
    )
    return ExportDataset(
        filename_base="yasmina-tenders",
        title="Tenders",
        tables=(table,),
        filters=filter_labels,
    )
