"""Bounded reads for multipart uploads.

Starlette spools uploads to a temporary file, but ``UploadFile.read()`` with no
argument loads the whole body into memory before a route can enforce its size
limit. Reading in chunks and stopping one byte past the limit keeps memory
proportional to the configured maximum.
"""

from __future__ import annotations

from fastapi import UploadFile

__all__ = ["UploadTooLargeError", "read_upload_limited"]

_CHUNK_SIZE = 1024 * 1024


class UploadTooLargeError(ValueError):
    """Raised before an oversized upload is buffered in memory."""

    def __init__(self, limit_bytes: int) -> None:
        super().__init__(f"upload exceeds {limit_bytes // (1024 * 1024)} MB")
        self.limit_bytes = limit_bytes


async def read_upload_limited(
    upload: UploadFile,
    limit_bytes: int,
    *,
    chunk_size: int = _CHUNK_SIZE,
) -> bytes:
    """Read one upload, never buffering more than ``limit_bytes`` plus one chunk."""

    if limit_bytes <= 0:
        raise ValueError("upload limit must be positive")
    if chunk_size <= 0:
        raise ValueError("chunk size must be positive")
    chunks: list[bytes] = []
    total = 0
    while True:
        # Ask for at most one byte beyond the remaining budget: a larger chunk
        # would be read into memory before the limit check can reject it.
        chunk = await upload.read(min(chunk_size, limit_bytes - total + 1))
        if not chunk:
            break
        total += len(chunk)
        if total > limit_bytes:
            raise UploadTooLargeError(limit_bytes)
        chunks.append(chunk)
    return b"".join(chunks)
