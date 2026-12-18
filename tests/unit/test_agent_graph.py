"""LangGraph workflow and DeepSeek configuration tests."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest

from src.agents.deepseek import DeepSeekClient, DeepSeekUnavailable, RawItemSpecs, TenderTriage
from src.agents.graph import run_agent
from src.agents.nodes import approval_gate, export_offer, route_after_approval
from src.agents.state import AgentContext, AgentStatus, LinePricingOverride, OfferRequest, initial_state
from src.api import context as api_context
from src.config import Settings
from src.models.enums import (
    CustomerOfferStatus,
    GloveSize,
    MaterialType,
    ProcurementProcedure,
    StandardizedColor,
    TenderSourceFormat,
    UnitOfMeasure,
)
from src.models.schemas import (
    PriceTier,
    SupplierQuote,
    SupplierQuoteLine,
    Tender,
    TenderItem,
)
from src.services.approval_service import ApprovalService, generate_keypair, sign_offer
from src.services.matching_service import CatalogCandidate

NOW = datetime(2026, 1, 15, 9, 0, tzinfo=UTC)


def make_item(**overrides: object) -> TenderItem:
    data: dict[str, object] = {
        "position_number": "1.1",
        "short_text": "Nitrilhandschuhe blau Gr. M",
        "quantity": Decimal("10.0000"),
        "unit": UnitOfMeasure.KARTON,
        "material": MaterialType.NITRILE,
        "color": StandardizedColor.BLUE,
        "glove_size": GloveSize.M,
    }
    data.update(overrides)
    return TenderItem(**data)


def make_tender(item: TenderItem | None = None) -> Tender:
    return Tender(
        tender_number="T-2026-001",
        title="Rahmenvertrag Hygiene",
        client_name="Stadt Muster",
        procedure=ProcurementProcedure.OPEN_PROCEDURE,
        source_format=TenderSourceFormat.MANUAL,
        submission_deadline=NOW + timedelta(days=14),
        items=[item or make_item()],
    )


def make_quote(item: TenderItem) -> SupplierQuote:
    line = SupplierQuoteLine(
        line_number=1,
        description=item.short_text,
        tender_item_id=item.id,
        quantity=item.quantity,
        unit=item.unit,
        unit_price_net=Decimal("10.0000"),
    )
    return SupplierQuote(
        supplier_name="Hygiene Gross GmbH",
        quote_reference="ANG-77",
        lines=[line],
    )


def make_request() -> OfferRequest:
    return OfferRequest(
        customer_name="Stadt Muster",
        offer_number="AN-2026-0001",
        valid_until=date(2026, 12, 31),
        margin_rate=Decimal("0.15"),
        vat_rate=Decimal("0.19"),
    )


def test_graph_prices_and_stops_for_human_approval() -> None:
    item = make_item()
    tender = make_tender(item)
    quote = make_quote(item)
    _, public_hex = generate_keypair()
    context = AgentContext(approval=ApprovalService(public_hex))

    result = run_agent(
        initial_state(
            tender=tender,
            supplier_quotes=[quote],
            catalog=[
                CatalogCandidate(
                    id="c1",
                    article_number="ART-1",
                    description="Nitril Einweghandschuhe blau Größe M",
                    material=MaterialType.NITRILE,
                    color=StandardizedColor.BLUE,
                    glove_size=GloveSize.M,
                    unit=UnitOfMeasure.KARTON,
                )
            ],
            request=make_request(),
        ),
        context,
    )

    assert result["status"] == AgentStatus.PENDING_APPROVAL
    assert result["offer"] is not None
    assert result["offer"].status is CustomerOfferStatus.DRAFT
    assert result["offer"].total_net == Decimal("115.00")
    assert result["offer"].total_gross == Decimal("136.85")
    assert result["matches"]


def test_resumed_graph_exports_approved_offer() -> None:
    item = make_item()
    tender = make_tender(item)
    quote = make_quote(item)
    private_hex, public_hex = generate_keypair()
    context = AgentContext(approval=ApprovalService(public_hex))

    first = run_agent(
        initial_state(tender=tender, supplier_quotes=[quote], request=make_request()),
        context,
    )
    draft = first["offer"]
    assert draft is not None

    approved = sign_offer(
        draft,
        private_hex,
        approver="C. Mueller",
        approved_at=NOW,
    )
    resumed = run_agent(
        initial_state(
            tender=tender,
            supplier_quotes=[quote],
            request=make_request(),
            offer=approved,
        ),
        context,
    )

    assert resumed["status"] == AgentStatus.APPROVED
    assert resumed["offer"] is not None
    assert resumed["offer"].status is CustomerOfferStatus.APPROVED


def test_invalid_approval_is_rejected_by_gate() -> None:
    item = make_item()
    tender = make_tender(item)
    quote = make_quote(item)
    _, public_hex = generate_keypair()
    context = AgentContext(approval=ApprovalService(public_hex))

    result = run_agent(
        initial_state(tender=tender, supplier_quotes=[quote], request=make_request()),
        context,
    )
    offer = result["offer"]
    assert offer is not None
    offer = offer.model_copy(
        update={
            "status": CustomerOfferStatus.APPROVED,
            "ed25519_approval_signature": "ab" * 64,
            "approval_payload_hash": "cd" * 32,
            "approved_by": "Fake",
            "approved_at": NOW,
        }
    )
    result["offer"] = offer

    assert approval_gate(result, context)["status"] == AgentStatus.APPROVAL_INVALID
    assert export_offer(result, context)["status"] == AgentStatus.APPROVAL_INVALID
    assert route_after_approval({"status": AgentStatus.APPROVAL_INVALID}) == "stop"


def test_missing_quote_fails_pricing() -> None:
    tender = make_tender()
    _, public_hex = generate_keypair()
    context = AgentContext(approval=ApprovalService(public_hex))

    result = run_agent(
        initial_state(tender=tender, supplier_quotes=[], request=make_request()),
        context,
    )

    assert result["status"] == AgentStatus.FAILED
    assert result.get("offer") is None
    assert any("no supplier quote" in error for error in result["errors"])


def test_mismatched_units_are_converted_before_pricing() -> None:
    item = make_item(quantity=Decimal("5000.0000"), unit=UnitOfMeasure.STUECK)
    tender = make_tender(item)
    quote_line = SupplierQuoteLine(
        line_number=1,
        description=item.short_text,
        tender_item_id=item.id,
        quantity=Decimal("5.0000"),
        unit=UnitOfMeasure.KARTON,
        unit_price_net=Decimal("10.0000"),
        pack_size=1000,
    )
    quote = SupplierQuote(
        supplier_name="Hygiene Gross GmbH",
        quote_reference="ANG-77",
        lines=[quote_line],
    )
    _, public_hex = generate_keypair()
    context = AgentContext(approval=ApprovalService(public_hex))

    result = run_agent(
        initial_state(tender=tender, supplier_quotes=[quote], request=make_request()),
        context,
    )

    assert result["status"] == AgentStatus.PENDING_APPROVAL
    offer = result["offer"]
    assert offer is not None
    assert offer.lines[0].unit is UnitOfMeasure.STUECK
    assert offer.lines[0].cost_unit_price_net == Decimal("0.0100")
    assert offer.lines[0].unit_price_net == Decimal("0.0115")
    assert offer.total_net == Decimal("57.50")
    assert offer.total_gross == Decimal("68.43")


def test_llm_enrichment_fills_missing_specs() -> None:
    item = make_item(material=None, color=None, glove_size=GloveSize.NOT_APPLICABLE)
    tender = make_tender(item)
    quote = make_quote(item)
    _, public_hex = generate_keypair()

    class FakeLLM:
        def extract_item_specs(self, text: str) -> RawItemSpecs:
            return RawItemSpecs(
                material="Nitril",
                color="blau",
                glove_size="8",
                thickness="120 µm",
                pack_size="1000 Stück",
            )

    context = AgentContext(approval=ApprovalService(public_hex), llm=FakeLLM())

    result = run_agent(
        initial_state(tender=tender, supplier_quotes=[quote], request=make_request()),
        context,
    )

    enriched = result["tender"].items[0]
    assert enriched.material is MaterialType.NITRILE
    assert enriched.color is StandardizedColor.BLUE
    assert enriched.glove_size is GloveSize.M
    assert enriched.thickness_mm == Decimal("0.120")
    assert enriched.pack_size == 1000


def test_llm_triage_can_stop_irrelevant_tender() -> None:
    item = make_item()
    tender = make_tender(item)
    quote = make_quote(item)
    _, public_hex = generate_keypair()

    class RejectingLLM:
        def triage_tender(self, text: str, *, cpv_codes: list[str] | None = None) -> TenderTriage:
            return TenderTriage(
                is_relevant=False,
                confidence=0.97,
                reason="Road construction, not hygiene supplies",
            )

        def extract_item_specs(self, text: str) -> RawItemSpecs:
            raise AssertionError("enrichment must not run after triage rejection")

    context = AgentContext(approval=ApprovalService(public_hex), llm=RejectingLLM())
    result = run_agent(
        initial_state(tender=tender, supplier_quotes=[quote], request=make_request()),
        context,
    )

    assert result["status"] == AgentStatus.TRIAGE_REJECTED
    assert result.get("offer") is None
    assert result["triage"]["is_relevant"] is False
    assert any("not relevant" in error for error in result["errors"])


def test_deepseek_client_real_methods_with_injected_transport() -> None:
    class FakeStructured:
        def __init__(self, result: object) -> None:
            self.result = result

        def invoke(self, messages: object) -> object:
            return self.result

    class FakeChat:
        def with_structured_output(self, schema: object) -> FakeStructured:
            if schema is TenderTriage:
                return FakeStructured(
                    TenderTriage(
                        is_relevant=True,
                        confidence=0.93,
                        reason="Hygiene paper and cleaning chemicals",
                        matched_cpv_codes=["33760000-5"],
                    )
                )
            return FakeStructured(RawItemSpecs(material="Nitril", color="blau"))

        def invoke(self, messages: object) -> object:
            raise AssertionError("summarize is not used here")

    settings = Settings(_env_file=None, database_url=None, deepseek_api_key="test-key")
    client = DeepSeekClient(settings, chat=FakeChat())

    triage = client.triage_tender("Reinigungspapier", cpv_codes=["33760000-5"])
    specs = client.extract_item_specs("Nitrilhandschuhe blau")

    assert triage.is_relevant is True
    assert triage.matched_cpv_codes == ["33760000-5"]
    assert specs.material == "Nitril"


def test_build_agent_context_honours_live_toggle(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    disabled = Settings(
        _env_file=None,
        database_url=None,
        deepseek_api_key="test-key",
        deepseek_enabled=False,
    )
    assert api_context.build_agent_context(disabled).llm is None

    blank = Settings(_env_file=None, database_url=None, deepseek_api_key="", deepseek_enabled=True)
    assert api_context.build_agent_context(blank).llm is None

    monkeypatch.setattr(api_context, "DeepSeekClient", lambda settings: object())
    enabled = Settings(
        _env_file=None,
        database_url=None,
        deepseek_api_key="test-key",
        deepseek_enabled=True,
    )
    assert api_context.build_agent_context(enabled).llm is not None


def test_deepseek_client_requires_api_key() -> None:
    settings = Settings(_env_file=None, database_url=None)

    with pytest.raises(DeepSeekUnavailable, match="DEEPSEEK_API_KEY"):
        DeepSeekClient(settings)


def test_graph_adds_freight_and_pallet_lines_to_the_offer() -> None:
    item = make_item()
    tender = make_tender(item)
    quote = make_quote(item)
    _, public_hex = generate_keypair()
    context = AgentContext(approval=ApprovalService(public_hex))
    request = OfferRequest(
        customer_name="Stadt Muster",
        offer_number="AN-2026-0001",
        valid_until=date(2026, 12, 31),
        margin_rate=Decimal("0.15"),
        vat_rate=Decimal("0.19"),
        freight_flat_net=Decimal("25.00"),
        pallet_unit_net=Decimal("12.50"),
        pallet_count=2,
    )

    result = run_agent(
        initial_state(tender=tender, supplier_quotes=[quote], request=request),
        context,
    )

    offer = result["offer"]
    assert offer is not None
    charges = [line for line in offer.lines if line.position_number in {"FREIGHT", "PALLET"}]
    assert [line.position_number for line in charges] == ["FREIGHT", "PALLET"]
    assert [line.total_net for line in charges] == [Decimal("25.00"), Decimal("25.00")]
    assert all(line.margin_rate == Decimal("0.0000") for line in charges)
    assert offer.total_net == Decimal("165.00")
    assert offer.total_vat == Decimal("31.35")
    assert offer.total_gross == Decimal("196.35")


def test_graph_applies_per_line_margin_vat_and_quantity_overrides() -> None:
    first = make_item()
    second = make_item(position_number="1.2", short_text="Papierhandtücher")
    tender = make_tender(first).model_copy(update={"items": [first, second]})
    _, public_hex = generate_keypair()
    context = AgentContext(approval=ApprovalService(public_hex))
    request = replace(
        make_request(),
        line_overrides=(
            LinePricingOverride(
                tender_item_id=second.id,
                margin_rate=Decimal("0.2500"),
                vat_rate=Decimal("0.0700"),
                quantity=Decimal("5.0000"),
            ),
        ),
    )

    result = run_agent(
        initial_state(
            tender=tender,
            supplier_quotes=[make_quote(first), make_quote(second)],
            request=request,
        ),
        context,
    )

    offer = result["offer"]
    assert offer is not None
    lines = {line.position_number: line for line in offer.lines}
    assert lines["1.1"].margin_rate == Decimal("0.15")
    assert lines["1.1"].vat_rate == Decimal("0.19")
    assert lines["1.2"].quantity == Decimal("5.0000")
    assert lines["1.2"].margin_rate == Decimal("0.2500")
    assert lines["1.2"].unit_price_net == Decimal("12.5000")
    assert lines["1.2"].total_net == Decimal("62.50")
    assert lines["1.2"].vat_rate == Decimal("0.07")
    assert offer.total_net == Decimal("177.50")
    assert offer.total_vat == Decimal("26.23")  # 21.85 at 19 % + 4.38 at 7 %
    assert offer.total_gross == Decimal("203.73")


def test_graph_rounds_to_moq_and_picks_lowest_total_cost_quote() -> None:
    item = make_item(quantity=Decimal("12.0000"), unit=UnitOfMeasure.STUECK)
    tender = make_tender(item)
    high_moq_line = SupplierQuoteLine(
        line_number=1,
        description=item.short_text,
        tender_item_id=item.id,
        quantity=item.quantity,
        unit=UnitOfMeasure.STUECK,
        unit_price_net=Decimal("1.0000"),
        moq=Decimal("100.0000"),
    )
    low_total_line = SupplierQuoteLine(
        line_number=2,
        description=item.short_text,
        tender_item_id=item.id,
        quantity=item.quantity,
        unit=UnitOfMeasure.STUECK,
        unit_price_net=Decimal("2.0000"),
        moq=Decimal("5.0000"),
        pack_size=10,
    )
    quotes = [
        SupplierQuote(
            supplier_name="High MOQ GmbH",
            quote_reference="ANG-HIGH",
            lines=[high_moq_line],
        ),
        SupplierQuote(
            supplier_name="Low Total AG",
            quote_reference="ANG-LOW",
            lines=[low_total_line],
        ),
    ]
    _, public_hex = generate_keypair()
    context = AgentContext(approval=ApprovalService(public_hex))
    request = replace(make_request(), round_to_moq=True)

    result = run_agent(
        initial_state(tender=tender, supplier_quotes=quotes, request=request),
        context,
    )

    offer = result["offer"]
    assert offer is not None
    line = offer.lines[0]
    assert line.supplier_quote_line_id == low_total_line.id
    assert line.quantity == Decimal("20.0000")
    assert line.cost_unit_price_net == Decimal("2.0000")
    assert line.unit_price_net == Decimal("2.3000")
    assert line.total_net == Decimal("46.00")
    assert offer.total_net == Decimal("46.00")


def test_graph_rounds_to_moq_and_prices_the_matching_tier() -> None:
    item = make_item(quantity=Decimal("12.0000"))
    tender = make_tender(item)
    quote_line = SupplierQuoteLine(
        line_number=1,
        description=item.short_text,
        tender_item_id=item.id,
        quantity=item.quantity,
        unit=item.unit,
        unit_price_net=Decimal("10.0000"),
        moq=Decimal("50.0000"),
        tiers=[PriceTier(min_quantity=Decimal("50.0000"), unit_price_net=Decimal("9.0000"))],
    )
    quote = SupplierQuote(
        supplier_name="Hygiene Gross GmbH",
        quote_reference="ANG-77",
        lines=[quote_line],
    )
    _, public_hex = generate_keypair()
    context = AgentContext(approval=ApprovalService(public_hex))
    request = replace(make_request(), round_to_moq=True)

    result = run_agent(
        initial_state(tender=tender, supplier_quotes=[quote], request=request),
        context,
    )

    offer = result["offer"]
    assert offer is not None
    line = offer.lines[0]
    assert line.quantity == Decimal("50.0000")
    assert line.cost_unit_price_net == Decimal("9.0000")
    assert line.unit_price_net == Decimal("10.3500")
    assert line.total_net == Decimal("517.50")
    assert offer.total_net == Decimal("517.50")
    assert offer.total_vat == Decimal("98.33")
    assert offer.total_gross == Decimal("615.83")
