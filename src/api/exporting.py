"""HTTP response helpers for full-dataset exports."""

from __future__ import annotations

from datetime import UTC, datetime

from fastapi import Response
from starlette.concurrency import run_in_threadpool

from src.services.data_exports import (
    ExportDataset,
    ExportFormat,
    build_pdf,
    build_xlsx,
    export_filename,
    export_media_type,
)

__all__ = ["export_response"]


async def export_response(dataset: ExportDataset, format_name: ExportFormat) -> Response:
    generated = datetime.now(UTC)

    def build_payload() -> bytes:
        if format_name == "xlsx":
            return build_xlsx(dataset, generated_at=generated)
        return build_pdf(dataset, generated_at=generated)

    # ReportLab/openpyxl are CPU-bound; keep the event loop responsive while a
    # 5,800-row PDF is rendered.
    payload = await run_in_threadpool(build_payload)
    filename = export_filename(dataset, format_name, generated_at=generated)
    return Response(
        content=payload,
        media_type=export_media_type(format_name),
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "no-store",
        },
    )
