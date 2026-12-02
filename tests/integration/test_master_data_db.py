"""Live PostgreSQL tests for supplier and customer master data."""

from __future__ import annotations

import os
from datetime import UTC, datetime

import pytest
from sqlalchemy import delete

from src.config import Settings
from src.db import dispose_engine, get_session_factory
from src.models.enums import SupplierRelationshipType
from src.models.orm import Customer, Supplier
from src.repositories.master_data_repository import (
    CustomerInput,
    CustomerRepository,
    SupplierContactInput,
    SupplierInput,
    SupplierRepository,
)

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
        jwt_secret_key="master-data-live-secret-with-32-bytes",
        api_admin_password="test-admin-password",
    )


async def test_supplier_contacts_and_customer_crud_commit() -> None:
    suffix = datetime.now(UTC).strftime("%H%M%S%f")
    supplier_name = f"MASTER-SUP-{suffix}"
    customer_name = f"MASTER-CUS-{suffix}"
    factory = get_session_factory(settings())
    try:
        async with factory() as session:
            suppliers = SupplierRepository(session)
            supplier = await suppliers.create_supplier(
                SupplierInput(
                    name=supplier_name,
                    email="supplier@example.de",
                    country_code="DE",
                    relationship_type=SupplierRelationshipType.SUBCONTRACTING_PARTNER,
                    contacts=(
                        SupplierContactInput(
                            name="Primary Contact",
                            email="primary@example.de",
                            is_primary=True,
                        ),
                    ),
                )
            )
            assert supplier.primary_contact is not None
            assert supplier.primary_contact.email == "primary@example.de"
            listed = await suppliers.list_suppliers(search=suffix[:8])
            assert any(item.id == supplier.id for item in listed)

            updated = await suppliers.update_supplier(
                supplier.id,
                SupplierInput(
                    name=supplier_name,
                    email="supplier@example.de",
                    country_code="DE",
                    contacts=(
                        SupplierContactInput(
                            id=supplier.contacts[0].id,
                            name="Updated Contact",
                            email="updated@example.de",
                            is_primary=True,
                        ),
                    ),
                ),
            )
            assert updated.contacts[0].name == "Updated Contact"
            assert updated.relationship_type == SupplierRelationshipType.SUBCONTRACTING_PARTNER
            assert updated.updated_at is not None

            customers = CustomerRepository(session)
            customer = await customers.create_customer(
                CustomerInput(
                    name=customer_name,
                    street="Rathausplatz 1",
                    postal_code="93047",
                    city="Regensburg",
                    country_code="DE",
                    leitweg_id="991-03730-19",
                    contact_email="buyer@example.de",
                )
            )
            assert customer.leitweg_id == "991-03730-19"
            fetched = await customers.get_customer(customer.id)
            assert fetched is not None
            assert fetched.name == customer_name

        async with factory() as session:
            await session.execute(delete(Supplier).where(Supplier.id == supplier.id))
            await session.execute(delete(Customer).where(Customer.id == customer.id))
            await session.commit()
    finally:
        await dispose_engine()


async def test_bulk_supplier_creation_commits_one_batch() -> None:
    suffix = datetime.now(UTC).strftime("%H%M%S%f")
    names = [f"MASTER-BULK-A-{suffix}", f"MASTER-BULK-B-{suffix}"]
    factory = get_session_factory(settings())
    try:
        async with factory() as session:
            suppliers = SupplierRepository(session)
            created = await suppliers.create_suppliers(
                [
                    SupplierInput(
                        name=names[0],
                        email="bulk-a@example.de",
                        website="https://bulk-a.example",
                        product_categories=("tissue", "paper_towels"),
                        country_code="DE",
                        contacts=(
                            SupplierContactInput(
                                name="Bulk Contact A",
                                email="contact-a@example.de",
                                is_primary=True,
                            ),
                        ),
                    ),
                    SupplierInput(
                        name=names[1],
                        city="Leipzig",
                        country_code="DE",
                        is_active=False,
                    ),
                ]
            )
            assert [item.name for item in created] == names
            assert created[0].website == "https://bulk-a.example"
            assert created[0].product_categories == ("tissue", "paper_towels")
            assert created[0].contacts[0].is_primary is True
            assert created[1].is_active is False
            assert await suppliers.existing_supplier_names(names) == set(names)

        async with factory() as session:
            await session.execute(delete(Supplier).where(Supplier.name.in_(names)))
            await session.commit()
    finally:
        await dispose_engine()


async def test_supplier_filters_facets_and_idempotent_upsert() -> None:
    suffix = datetime.now(UTC).strftime("%H%M%S%f")
    names = [f"MASTER-FILTER-PL-{suffix}", f"MASTER-FILTER-DE-{suffix}"]
    factory = get_session_factory(settings())
    try:
        async with factory() as session:
            suppliers = SupplierRepository(session)
            await suppliers.create_suppliers(
                [
                    SupplierInput(
                        name=names[0],
                        city="Teststadt",
                        country_code="PL",
                        product_categories=("paper_towels", "waste_bags"),
                    ),
                    SupplierInput(
                        name=names[1],
                        city="Teststadt",
                        country_code="DE",
                        product_categories=("paper_towels",),
                    ),
                ]
            )

            any_match = await suppliers.list_suppliers(
                country_code="pl",
                categories=("paper_towels", "waste_bags"),
                category_mode="any",
                city="teststadt",
            )
            all_match = await suppliers.list_suppliers(
                categories=("paper_towels", "waste_bags"),
                category_mode="all",
            )
            assert [item.name for item in any_match] == [names[0]]
            assert [item.name for item in all_match] == [names[0]]

            facets = await suppliers.facets()
            country_codes = {item["country_code"] for item in facets["countries"]}
            categories = {item["category"] for item in facets["categories"]}
            assert {"DE", "PL"} <= country_codes
            assert {"paper_towels", "waste_bags"} <= categories

            updated, created = await suppliers.upsert_suppliers(
                [
                    SupplierInput(
                        name=names[0],
                        city="Updatedstadt",
                        country_code="PL",
                        product_categories=("paper_towels",),
                        contacts=(
                            SupplierContactInput(
                                name="Updated Contact",
                                email="updated@example.de",
                                is_primary=True,
                            ),
                        ),
                    )
                ]
            )
            assert created == 0
            assert updated[0].city == "Updatedstadt"
            assert updated[0].product_categories == ("paper_towels",)
            assert updated[0].contacts[0].name == "Updated Contact"

        async with factory() as session:
            await session.execute(delete(Supplier).where(Supplier.name.in_(names)))
            await session.commit()
    finally:
        await dispose_engine()
