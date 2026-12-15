"""Company profile RBAC API tests with an injected repository."""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

from fastapi.testclient import TestClient

from src.api.deps import get_company_profile_repository, get_session
from src.api.security import Role, create_access_token
from src.config import Settings
from src.main import create_app

SETTINGS = Settings(
    _env_file=None,
    database_url=None,
    app_env="test",
    jwt_secret_key="company-profile-jwt-secret-32-bytes",
    api_admin_password="test-admin-password",
)


class FakeSession:
    async def get(self, model: Any, key: Any) -> None:
        return None


class FakeCompanyProfileRepository:
    def __init__(self) -> None:
        self.profile = SimpleNamespace(
            id=uuid4(),
            version=1,
            company_stage=SimpleNamespace(value="established"),
            years_in_operation=5,
            annual_revenue_eur=None,
            max_contract_value_eur=None,
            has_public_sector_references=False,
            reference_count=0,
            max_single_reference_eur=None,
            certifications=[],
            target_regions=[],
            core_product_categories=[],
            can_use_subcontractors_or_consortium=True,
            capability_notes=None,
            updated_at=datetime.now(UTC),
            updated_by="admin",
        )

    async def get(self) -> Any:
        return self.profile

    async def supplier_category_counts(self) -> dict[str, int]:
        return {"waste_bags": 2}


def test_approver_can_read_company_profile_but_cannot_update_it() -> None:
    app = create_app(SETTINGS, run_startup_checks=False)
    app.dependency_overrides[get_session] = lambda: FakeSession()
    app.dependency_overrides[get_company_profile_repository] = lambda: FakeCompanyProfileRepository()
    approver = {"Authorization": f"Bearer {create_access_token(SETTINGS, 'approver-user', [Role.APPROVER])}"}
    client = TestClient(app)
    with client:
        read = client.get("/api/v1/company-profile", headers=approver)
        write = client.put(
            "/api/v1/company-profile",
            headers=approver,
            json={"company_stage": "established", "years_in_operation": 5},
        )

    assert read.status_code == 200, read.text
    assert read.json()["profile"]["version"] == 1
    assert read.json()["supplier_category_counts"] == {"waste_bags": 2}
    assert write.status_code == 403
