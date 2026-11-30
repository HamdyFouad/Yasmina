"""Unit coverage for the invoice sender-address guardrail."""

from __future__ import annotations

from src.api.invoices import invoice_company_status, missing_invoice_company_fields
from src.config import Settings


def make_settings(**overrides: object) -> Settings:
    data: dict[str, object] = {
        "_env_file": None,
        "company_name": "OneEuro",
        "company_street": "",
        "company_postal_code": "",
        "company_city": "Wolfsburg",
        "company_country_code": "DE",
        "company_email": "sales@oneeuro.net",
        "company_phone": "+49 177 1815223",
    }
    data.update(overrides)
    return Settings(**data)  # type: ignore[arg-type]


def test_missing_invoice_address_fields_are_reported_by_environment_name() -> None:
    settings = make_settings(company_street="   ", company_postal_code="")

    assert missing_invoice_company_fields(settings) == [
        "COMPANY_STREET",
        "COMPANY_POSTAL_CODE",
    ]

    status = invoice_company_status(settings)

    assert status["complete"] is False
    assert status["missing_fields"] == ["COMPANY_STREET", "COMPANY_POSTAL_CODE"]
    assert status["required_fields"] == [
        "COMPANY_NAME",
        "COMPANY_STREET",
        "COMPANY_POSTAL_CODE",
        "COMPANY_CITY",
    ]
    assert "Official invoice generation is blocked" in status["message"]
    assert "COMPANY_STREET" in status["message"]
    assert "COMPANY_POSTAL_CODE" in status["message"]


def test_complete_invoice_address_has_no_blocking_message() -> None:
    settings = make_settings(
        company_street="Wohltbergstr. 21",
        company_postal_code="38440",
    )

    assert missing_invoice_company_fields(settings) == []
    status = invoice_company_status(settings)

    assert status["complete"] is True
    assert status["missing_fields"] == []
    assert status["message"] is None
    assert status["street"] == "Wohltbergstr. 21"
    assert status["postal_code"] == "38440"
    assert status["city"] == "Wolfsburg"
