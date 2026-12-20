"""Private file storage abstractions and local filesystem implementation."""

from __future__ import annotations

import asyncio
import os
import re
import tempfile
from collections.abc import AsyncIterable, AsyncIterator
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol
from uuid import uuid4

_KEY_PATTERN = re.compile(r"^[0-9a-f]{2}/[0-9a-f]{32}$")


@dataclass(frozen=True, slots=True)
class StoredObject:
    storage_key: str
    size_bytes: int


class DocumentStorage(Protocol):
    """Storage operations used by document upload services."""

    async def save(self, chunks: AsyncIterable[bytes]) -> StoredObject: ...

    async def metadata(self, storage_key: str) -> StoredObject | None: ...

    def iter_bytes(self, storage_key: str, chunk_size: int = 64 * 1024) -> AsyncIterator[bytes]: ...

    async def delete(self, storage_key: str) -> None: ...


class LocalFilesystemStorage(DocumentStorage):
    """Store opaque keys below a configured root, using atomic file replacement."""

    def __init__(self, root: Path) -> None:
        self.root = root.expanduser().resolve()

    def _path_for_key(self, storage_key: str) -> Path:
        if not _KEY_PATTERN.fullmatch(storage_key):
            raise ValueError("invalid_storage_key")
        path = (self.root / storage_key).resolve()
        if not path.is_relative_to(self.root):
            raise ValueError("invalid_storage_key")
        return path

    async def save(self, chunks: AsyncIterable[bytes]) -> StoredObject:
        key_id = uuid4().hex
        storage_key = f"{key_id[:2]}/{key_id}"
        destination = self._path_for_key(storage_key)
        destination.parent.mkdir(parents=True, exist_ok=True)
        descriptor, temporary_name = tempfile.mkstemp(
            suffix=".tmp", prefix=".kh-upload-", dir=str(destination.parent)
        )
        temporary = Path(temporary_name)
        size = 0
        try:
            with os.fdopen(descriptor, "wb") as stream:
                async for chunk in chunks:
                    if not chunk:
                        continue
                    stream.write(chunk)
                    size += len(chunk)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, destination)
            return StoredObject(storage_key=storage_key, size_bytes=size)
        finally:
            if temporary.exists():
                temporary.unlink(missing_ok=True)

    async def metadata(self, storage_key: str) -> StoredObject | None:
        path = self._path_for_key(storage_key)
        try:
            size = path.stat().st_size if path.is_file() else None
        except FileNotFoundError:
            return None
        return None if size is None else StoredObject(storage_key=storage_key, size_bytes=size)

    async def iter_bytes(
        self, storage_key: str, chunk_size: int = 64 * 1024
    ) -> AsyncIterator[bytes]:
        """Read an object in bounded chunks without exposing its filesystem path."""
        if chunk_size < 1:
            raise ValueError("chunk_size must be positive")
        path = self._path_for_key(storage_key)
        stream = await asyncio.to_thread(path.open, "rb")
        try:
            while chunk := await asyncio.to_thread(stream.read, chunk_size):
                yield chunk
        finally:
            await asyncio.to_thread(stream.close)

    async def delete(self, storage_key: str) -> None:
        path = self._path_for_key(storage_key)
        path.unlink(missing_ok=True)
