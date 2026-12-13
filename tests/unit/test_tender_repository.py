"""Tender repository mapping tests (no database required)."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from uuid import uuid4

from src.models.enums import (
    MaterialType,
    ProcurementProcedure,
    StandardizedColor,
    TenderSourceFormat,
    UnitOfMeasure,
)
from src.models.orm import Tender as TenderORM
from src.models.schemas import Tender, TenderItem
from src.repositories.tender_repository import (
    TenderRepository,
    _cpv_condition,
    _readiness_conditions,
    orm_to_tender,
    tender_to_orm,
)


def make_tender() -> Tender:
    now = datetime(2026, 1, 15, 9, 0, tzinfo=UTC)
    item = TenderItem(
        position_number="1.1",
        short_text="Nitrilhandschuhe blau Gr. M",
        quantity=Decimal("10.0000"),
        unit=UnitOfMeasure.STUECK,
        material=MaterialType.NITRILE,
        color=StandardizedColor.BLUE,
        pack_size=1000,
        attributes={"source": "test"},
    )
    return Tender(
        tender_number="T-2026-001",
        title="Rahmenvertrag",
        client_name="Stadt Muster",
        procedure=ProcurementProcedure.OPEN_PROCEDURE,
        source_format=TenderSourceFormat.GAEB_X83,
        submission_deadline=now,
        items=[item],
        metadata={"source": "unit-test"},
        created_at=now,
        updated_at=now,
    )


def test_tender_orm_roundtrip() -> None:
    tender = make_tender()

    orm = tender_to_orm(tender)

    assert isinstance(orm, TenderORM)
    assert orm.id == tender.id
    assert orm.items[0].tender_id == tender.id
    assert orm.metadata_json == {"source": "unit-test"}

    restored = orm_to_tender(orm)

    assert restored.id == tender.id
    assert restored.tender_number == tender.tender_number
    assert restored.client_name == tender.client_name
    assert restored.items[0].id == tender.items[0].id
    assert restored.items[0].quantity == tender.items[0].quantity
    assert restored.items[0].material is MaterialType.NITRILE
    assert restored.metadata == {"source": "unit-test"}


def test_tender_orm_roundtrip_preserves_optional_fields() -> None:
    tender = make_tender().model_copy(
        update={
            "items": [
                make_tender()
                .items[0]
                .model_copy(
                    update={
                        "tender_id": uuid4(),
                        "lot": "Los 2",
                        "long_text": "Langtext",
                        "thickness_mm": Decimal("0.120"),
                        "attributes": {},
                    }
                )
            ]
        }
    )

    restored = orm_to_tender(tender_to_orm(tender))

    item = restored.items[0]
    assert item.lot == "Los 2"
    assert item.long_text == "Langtext"
    assert item.thickness_mm == Decimal("0.120")
    assert item.attributes == {}


class _Scalars:
    def __init__(self, value: object) -> None:
        self.value = value

    def first(self) -> object:
        return self.value


class _Result:
    def __init__(self, value: object) -> None:
        self.value = value

    def scalars(self) -> _Scalars:
        return _Scalars(self.value)


class _Session:
    def __init__(self, value: object) -> None:
        self.value = value
        self.statement: object | None = None

    async def execute(self, statement: object) -> _Result:
        self.statement = statement
        return _Result(self.value)


async def test_get_by_number_loads_portal_tender() -> None:
    tender = make_tender().model_copy(update={"tender_number": "BY-2026-001"})
    session = _Session(tender_to_orm(tender))

    stored = await TenderRepository(session).get_by_number("BY-2026-001")  # type: ignore[arg-type]

    assert stored is not None
    assert stored.tender.tender_number == "BY-2026-001"
    assert "tender_number" in str(session.statement)


def test_cpv_condition_uses_jsonb_array_and_prefix_matching() -> None:
    condition = _cpv_condition(["1964", "18143000"]).compile(compile_kwargs={"literal_binds": True})
    rendered = str(condition)
    assert "jsonb_array_elements_text" in rendered
    assert "regexp_replace" in rendered
    assert "1964%" in rendered
    assert "18143000%" in rendered


def test_readiness_conditions_use_document_and_position_subqueries() -> None:
    ready = _readiness_conditions("ready")
    assert len(ready) == 2
    rendered = " ".join(
        str(condition.compile(compile_kwargs={"literal_binds": True})) for condition in ready
    ).lower()
    assert "tender_documents" in rendered
    assert "tender_items" in rendered

    missing_documents = _readiness_conditions("missing_documents")
    assert len(missing_documents) == 1
    assert "not (exists" in str(missing_documents[0]).lower()
    assert "tender_documents" in str(missing_documents[0]).lower()

    missing_positions = _readiness_conditions("missing_positions")
    assert len(missing_positions) == 1
    assert "tender_items" in str(missing_positions[0]).lower()

    assert _readiness_conditions(None) == []
    assert _readiness_conditions("unknown") == []
