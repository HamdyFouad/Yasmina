"""Unit tests for the bounded multipart upload reader."""

from __future__ import annotations

import io

import pytest
from starlette.datastructures import UploadFile

from src.api.uploads import UploadTooLargeError, read_upload_limited


def upload(data: bytes) -> UploadFile:
    return UploadFile(file=io.BytesIO(data), filename="upload.bin")


async def test_read_upload_limited_accepts_exactly_the_limit() -> None:
    data = await read_upload_limited(upload(b"x" * 32), 32, chunk_size=7)

    assert data == b"x" * 32


async def test_read_upload_limited_rejects_oversized_input() -> None:
    with pytest.raises(UploadTooLargeError, match="upload exceeds"):
        await read_upload_limited(upload(b"x" * 33), 32, chunk_size=7)


async def test_read_upload_limited_handles_an_empty_upload() -> None:
    assert await read_upload_limited(upload(b""), 32) == b""


@pytest.mark.parametrize(
    ("limit", "chunk"),
    [(0, 1), (1, 0), (-1, 1)],
)
async def test_read_upload_limited_rejects_invalid_configuration(limit: int, chunk: int) -> None:
    with pytest.raises(ValueError):
        await read_upload_limited(upload(b"x"), limit, chunk_size=chunk)
