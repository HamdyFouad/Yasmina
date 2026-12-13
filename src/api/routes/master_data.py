"""Supplier and customer master-data CRUD."""

from __future__ import annotations

from pathlib import Path
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, File, HTTPException, Query, Response, UploadFile, status

from src.api.deps import (
    get_audit_service,
    get_customer_repository,
    get_supplier_repository,
    require_roles,
)
from src.api.exporting import export_response
from src.api.schemas import CustomerPayload, SupplierPayload
from src.api.security import Principal, Role
from src.api.uploads import UploadTooLargeError, read_upload_limited
from src.models.enums import AuditEventType, SupplierRelationshipType
from src.repositories.master_data_repository import (
    CustomerInput,
    CustomerRepository,
    MasterDataConflict,
    MasterDataNotFound,
    MasterDataValidationError,
    SupplierContactInput,
    SupplierInput,
    SupplierRepository,
)
from src.services.audit_service import AuditService
from src.services.entity_exports import build_customer_dataset, build_supplier_dataset
from src.services.supplier_categories import parse_category_query
from src.services.supplier_import import (
    MAX_SUPPLIER_IMPORT_BYTES,
    SUPPLIER_TEMPLATE_FILENAME,
    SupplierImportError,
    build_supplier_template,
    parse_supplier_workbook,
)

router = APIRouter(tags=["master-data"])

READ_ROLES = (Role.ADMIN, Role.SALES, Role.APPROVER, Role.VIEWER)
_EXPORT_LIMIT = 1_000_000


def _supplier_input(payload: SupplierPayload) -> SupplierInput:
    return SupplierInput(
        name=payload.name.strip(),
        legal_name=payload.legal_name.strip() if payload.legal_name else None,
        email=str(payload.email) if payload.email else None,
        phone=payload.phone,
        website=payload.website.strip() if payload.website else None,
        product_categories=tuple(payload.product_categories),
        street=payload.street,
        postal_code=payload.postal_code,
        city=payload.city,
        country_code=payload.country_code,
        payment_terms=payload.payment_terms,
        delivery_days=payload.delivery_days,
        notes=payload.notes,
        relationship_type=(
            SupplierRelationshipType(payload.relationship_type) if payload.relationship_type else None
        ),
        relationship_type_provided="relationship_type" in payload.model_fields_set,
        is_active=payload.is_active,
        contacts=tuple(
            SupplierContactInput(
                id=contact.id,
                name=contact.name.strip(),
                role=contact.role,
                email=str(contact.email) if contact.email else None,
                phone=contact.phone,
                is_primary=contact.is_primary,
            )
            for contact in payload.contacts
        ),
    )


def _customer_input(payload: CustomerPayload) -> CustomerInput:
    return CustomerInput(
        name=payload.name.strip(),
        legal_name=payload.legal_name.strip() if payload.legal_name else None,
        street=payload.street.strip(),
        postal_code=payload.postal_code.strip(),
        city=payload.city.strip(),
        country_code=payload.country_code,
        vat_id=payload.vat_id,
        leitweg_id=payload.leitweg_id,
        payment_terms=payload.payment_terms,
        contact_name=payload.contact_name,
        contact_email=str(payload.contact_email) if payload.contact_email else None,
        phone=payload.phone,
        notes=payload.notes,
        is_active=payload.is_active,
    )


def _master_data_error(exc: Exception) -> HTTPException:
    if isinstance(exc, MasterDataNotFound):
        return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
    if isinstance(exc, MasterDataConflict):
        return HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    return HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc))


@router.get("/suppliers")
async def list_suppliers(
    active: bool | None = Query(default=None),
    search: str | None = Query(default=None, max_length=128),
    country_code: str | None = Query(default=None, min_length=2, max_length=2, pattern=r"^[A-Za-z]{2}$"),
    category: list[str] | None = Query(default=None),
    category_mode: Literal["any", "all"] = Query(default="any"),
    city: str | None = Query(default=None, max_length=128),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0, le=100_000),
    repository: SupplierRepository = Depends(get_supplier_repository),
    _: Principal = Depends(require_roles(*READ_ROLES)),
) -> dict[str, object]:
    try:
        categories = parse_category_query(category)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"invalid product category: {exc}",
        ) from exc
    rows = await repository.list_suppliers(
        active=active,
        search=search,
        country_code=country_code,
        categories=categories,
        category_mode=category_mode,
        city=city,
        limit=limit,
        offset=offset,
    )
    total = await repository.count_suppliers(
        active=active,
        search=search,
        country_code=country_code,
        categories=categories,
        category_mode=category_mode,
        city=city,
    )
    return {
        "suppliers": [row.as_dict() for row in rows],
        "count": total,
        "limit": limit,
        "offset": offset,
    }


@router.get("/suppliers/export")
async def export_suppliers(
    format_name: Literal["xlsx", "pdf"] = Query(alias="format"),
    active: bool | None = Query(default=None),
    search: str | None = Query(default=None, max_length=128),
    country_code: str | None = Query(default=None, min_length=2, max_length=2, pattern=r"^[A-Za-z]{2}$"),
    category: list[str] | None = Query(default=None),
    category_mode: Literal["any", "all"] = Query(default="any"),
    city: str | None = Query(default=None, max_length=128),
    repository: SupplierRepository = Depends(get_supplier_repository),
    audit: AuditService = Depends(get_audit_service),
    principal: Principal = Depends(require_roles(*READ_ROLES)),
) -> Response:
    try:
        categories = parse_category_query(category)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"invalid product category: {exc}",
        ) from exc
    rows = await repository.list_suppliers(
        active=active,
        search=search,
        country_code=country_code,
        categories=categories,
        category_mode=category_mode,
        city=city,
        limit=_EXPORT_LIMIT,
        offset=0,
    )
    dataset = build_supplier_dataset(
        rows,
        filter_labels={
            key: value
            for key, value in {
                "Status": "Active" if active is True else "Inactive" if active is False else "",
                "Search": search,
                "Country": country_code,
                "Category": ", ".join(categories),
                "City": city,
            }.items()
            if value
        },
    )
    response = await export_response(dataset, format_name)
    await audit.append(
        event_type=AuditEventType.SYSTEM_EXPORT_GENERATED,
        actor=principal.sub,
        entity_type="supplier",
        entity_id="export",
        payload={
            "format": format_name,
            "records": len(rows),
            "filters": dict(dataset.filters),
        },
    )
    return response


@router.get("/suppliers/facets")
async def supplier_facets(
    repository: SupplierRepository = Depends(get_supplier_repository),
    _: Principal = Depends(require_roles(*READ_ROLES)),
) -> dict[str, object]:
    """Return country and category facet counts across the supplier directory."""

    return await repository.facets()


@router.post("/suppliers", status_code=status.HTTP_201_CREATED)
async def create_supplier(
    payload: SupplierPayload,
    repository: SupplierRepository = Depends(get_supplier_repository),
    audit: AuditService = Depends(get_audit_service),
    principal: Principal = Depends(require_roles(Role.ADMIN)),
) -> dict[str, object]:
    try:
        supplier = await repository.create_supplier(_supplier_input(payload))
    except (MasterDataConflict, MasterDataValidationError) as exc:
        raise _master_data_error(exc) from exc
    await audit.append(
        event_type=AuditEventType.SYSTEM_SUPPLIER_CREATED,
        actor=principal.sub,
        entity_type="supplier",
        entity_id=str(supplier.id),
        payload={"name": supplier.name, "contact_count": len(supplier.contacts)},
    )
    return {"supplier": supplier.as_dict()}


@router.get("/suppliers/import/template")
async def download_supplier_import_template(
    _: Principal = Depends(require_roles(Role.ADMIN)),
) -> Response:
    data = build_supplier_template()
    return Response(
        content=data,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={
            "Content-Disposition": f'attachment; filename="{SUPPLIER_TEMPLATE_FILENAME}"',
            "Content-Length": str(len(data)),
        },
    )


@router.post("/suppliers/import", status_code=status.HTTP_201_CREATED)
async def import_suppliers(
    file: UploadFile = File(...),
    repository: SupplierRepository = Depends(get_supplier_repository),
    audit: AuditService = Depends(get_audit_service),
    principal: Principal = Depends(require_roles(Role.ADMIN)),
) -> dict[str, object]:
    filename = file.filename or "suppliers.xlsx"
    if Path(filename).suffix.lower() != ".xlsx":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="unsupported file type; expected an .xlsx workbook",
        )
    try:
        data = await read_upload_limited(file, MAX_SUPPLIER_IMPORT_BYTES)
    except UploadTooLargeError as exc:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail=str(exc),
        ) from exc
    if not data:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="empty upload")
    try:
        rows = parse_supplier_workbook(data)
    except SupplierImportError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from exc

    existing = await repository.existing_supplier_names([row.payload.name for row in rows])
    if existing:
        conflicts = [
            f"Row {row.row_number}: supplier {row.payload.name!r} already exists."
            for row in rows
            if row.payload.name in existing
        ]
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="\n".join(conflicts),
        )

    try:
        suppliers = await repository.create_suppliers([_supplier_input(row.payload) for row in rows])
    except (MasterDataConflict, MasterDataValidationError) as exc:
        raise _master_data_error(exc) from exc

    for supplier in suppliers:
        await audit.append(
            event_type=AuditEventType.SYSTEM_SUPPLIER_CREATED,
            actor=principal.sub,
            entity_type="supplier",
            entity_id=str(supplier.id),
            payload={
                "name": supplier.name,
                "contact_count": len(supplier.contacts),
                "bulk_import": True,
                "filename": filename,
            },
        )
    return {
        "imported": len(suppliers),
        "suppliers": [supplier.as_dict() for supplier in suppliers],
    }


@router.get("/suppliers/{supplier_id}")
async def get_supplier(
    supplier_id: UUID,
    repository: SupplierRepository = Depends(get_supplier_repository),
    _: Principal = Depends(require_roles(*READ_ROLES)),
) -> dict[str, object]:
    supplier = await repository.get_supplier(supplier_id)
    if supplier is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="supplier not found")
    return {"supplier": supplier.as_dict()}


@router.put("/suppliers/{supplier_id}")
async def update_supplier(
    supplier_id: UUID,
    payload: SupplierPayload,
    repository: SupplierRepository = Depends(get_supplier_repository),
    audit: AuditService = Depends(get_audit_service),
    principal: Principal = Depends(require_roles(Role.ADMIN)),
) -> dict[str, object]:
    try:
        supplier = await repository.update_supplier(supplier_id, _supplier_input(payload))
    except (MasterDataNotFound, MasterDataConflict, MasterDataValidationError) as exc:
        raise _master_data_error(exc) from exc
    await audit.append(
        event_type=AuditEventType.SYSTEM_SUPPLIER_UPDATED,
        actor=principal.sub,
        entity_type="supplier",
        entity_id=str(supplier.id),
        payload={"name": supplier.name, "contact_count": len(supplier.contacts)},
    )
    return {"supplier": supplier.as_dict()}


@router.delete("/suppliers/{supplier_id}")
async def deactivate_supplier(
    supplier_id: UUID,
    repository: SupplierRepository = Depends(get_supplier_repository),
    audit: AuditService = Depends(get_audit_service),
    principal: Principal = Depends(require_roles(Role.ADMIN)),
) -> dict[str, object]:
    try:
        supplier = await repository.deactivate_supplier(supplier_id)
    except MasterDataNotFound as exc:
        raise _master_data_error(exc) from exc
    await audit.append(
        event_type=AuditEventType.SYSTEM_SUPPLIER_DEACTIVATED,
        actor=principal.sub,
        entity_type="supplier",
        entity_id=str(supplier.id),
        payload={"name": supplier.name},
    )
    return {"supplier": supplier.as_dict()}


@router.get("/customers")
async def list_customers(
    active: bool | None = Query(default=None),
    search: str | None = Query(default=None, max_length=128),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0, le=100_000),
    repository: CustomerRepository = Depends(get_customer_repository),
    _: Principal = Depends(require_roles(*READ_ROLES)),
) -> dict[str, object]:
    rows = await repository.list_customers(
        active=active,
        search=search,
        limit=limit,
        offset=offset,
    )
    total = await repository.count_customers(active=active, search=search)
    return {
        "customers": [row.as_dict() for row in rows],
        "count": total,
        "limit": limit,
        "offset": offset,
    }


@router.get("/customers/export")
async def export_customers(
    format_name: Literal["xlsx", "pdf"] = Query(alias="format"),
    active: bool | None = Query(default=None),
    search: str | None = Query(default=None, max_length=128),
    repository: CustomerRepository = Depends(get_customer_repository),
    audit: AuditService = Depends(get_audit_service),
    principal: Principal = Depends(require_roles(*READ_ROLES)),
) -> Response:
    rows = await repository.list_customers(
        active=active,
        search=search,
        limit=_EXPORT_LIMIT,
        offset=0,
    )
    dataset = build_customer_dataset(
        rows,
        filter_labels={
            key: value
            for key, value in {
                "Status": "Active" if active is True else "Inactive" if active is False else "",
                "Search": search,
            }.items()
            if value
        },
    )
    response = await export_response(dataset, format_name)
    await audit.append(
        event_type=AuditEventType.SYSTEM_EXPORT_GENERATED,
        actor=principal.sub,
        entity_type="customer",
        entity_id="export",
        payload={
            "format": format_name,
            "records": len(rows),
            "filters": dict(dataset.filters),
        },
    )
    return response


@router.post("/customers", status_code=status.HTTP_201_CREATED)
async def create_customer(
    payload: CustomerPayload,
    repository: CustomerRepository = Depends(get_customer_repository),
    audit: AuditService = Depends(get_audit_service),
    principal: Principal = Depends(require_roles(Role.ADMIN)),
) -> dict[str, object]:
    try:
        customer = await repository.create_customer(_customer_input(payload))
    except MasterDataConflict as exc:
        raise _master_data_error(exc) from exc
    await audit.append(
        event_type=AuditEventType.SYSTEM_CUSTOMER_CREATED,
        actor=principal.sub,
        entity_type="customer",
        entity_id=str(customer.id),
        payload={"name": customer.name},
    )
    return {"customer": customer.as_dict()}


@router.get("/customers/{customer_id}")
async def get_customer(
    customer_id: UUID,
    repository: CustomerRepository = Depends(get_customer_repository),
    _: Principal = Depends(require_roles(*READ_ROLES)),
) -> dict[str, object]:
    customer = await repository.get_customer(customer_id)
    if customer is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="customer not found")
    return {"customer": customer.as_dict()}


@router.put("/customers/{customer_id}")
async def update_customer(
    customer_id: UUID,
    payload: CustomerPayload,
    repository: CustomerRepository = Depends(get_customer_repository),
    audit: AuditService = Depends(get_audit_service),
    principal: Principal = Depends(require_roles(Role.ADMIN)),
) -> dict[str, object]:
    try:
        customer = await repository.update_customer(customer_id, _customer_input(payload))
    except (MasterDataNotFound, MasterDataConflict) as exc:
        raise _master_data_error(exc) from exc
    await audit.append(
        event_type=AuditEventType.SYSTEM_CUSTOMER_UPDATED,
        actor=principal.sub,
        entity_type="customer",
        entity_id=str(customer.id),
        payload={"name": customer.name},
    )
    return {"customer": customer.as_dict()}


@router.delete("/customers/{customer_id}")
async def deactivate_customer(
    customer_id: UUID,
    repository: CustomerRepository = Depends(get_customer_repository),
    audit: AuditService = Depends(get_audit_service),
    principal: Principal = Depends(require_roles(Role.ADMIN)),
) -> dict[str, object]:
    try:
        customer = await repository.deactivate_customer(customer_id)
    except MasterDataNotFound as exc:
        raise _master_data_error(exc) from exc
    await audit.append(
        event_type=AuditEventType.SYSTEM_CUSTOMER_DEACTIVATED,
        actor=principal.sub,
        entity_type="customer",
        entity_id=str(customer.id),
        payload={"name": customer.name},
    )
    return {"customer": customer.as_dict()}
