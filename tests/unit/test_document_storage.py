"""Unit coverage for safe local document storage and streaming validation."""

import hashlib
import io
import tempfile
import zipfile
from collections.abc import AsyncIterator

import pytest
from fastapi import UploadFile

from knowledgehub.infrastructure.storage import LocalFilesystemStorage
from knowledgehub.services.document_upload import (
    UploadTooLarge,
    UploadValidationError,
    sanitize_filename,
    validate_and_store,
)


async def _chunks(*items: bytes) -> AsyncIterator[bytes]:
    for item in items:
        yield item


def _upload(name: str, content: bytes) -> UploadFile:
    file_obj = tempfile.SpooledTemporaryFile(max_size=1024 * 1024)
    file_obj.write(content)
    file_obj.seek(0)
    return UploadFile(filename=name, file=file_obj)


@pytest.mark.asyncio
async def test_storage_uses_opaque_key_and_round_trips_metadata(tmp_path) -> None:
    storage = LocalFilesystemStorage(tmp_path)
    stored = await storage.save(_chunks(b"private content"))
    assert stored.storage_key != "private content.txt"
    assert len(stored.storage_key.split("/")[1]) == 32
    assert (await storage.metadata(stored.storage_key)).size_bytes == len(b"private content")
    await storage.delete(stored.storage_key)
    assert await storage.metadata(stored.storage_key) is None


@pytest.mark.asyncio
async def test_storage_iter_bytes_reads_bounded_chunks(tmp_path) -> None:
    storage = LocalFilesystemStorage(tmp_path)
    content = b"abcdefghijklmnopqrstuvwxyz"
    stored = await storage.save(_chunks(content))

    chunks = [chunk async for chunk in storage.iter_bytes(stored.storage_key, chunk_size=5)]

    assert b"".join(chunks) == content
    assert max(map(len, chunks)) == 5


@pytest.mark.asyncio
async def test_storage_rejects_traversal_key(tmp_path) -> None:
    storage = LocalFilesystemStorage(tmp_path)
    with pytest.raises(ValueError, match="invalid_storage_key"):
        await storage.delete("../../outside")


@pytest.mark.asyncio
async def test_storage_rejects_symlinked_shard_escape(tmp_path) -> None:
    storage = LocalFilesystemStorage(tmp_path / "root")
    storage.root.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    (storage.root / "aa").symlink_to(outside, target_is_directory=True)
    with pytest.raises(ValueError, match="invalid_storage_key"):
        await storage.delete("aa/" + "a" * 32)


@pytest.mark.asyncio
async def test_storage_removes_temporary_file_after_stream_failure(tmp_path) -> None:
    storage = LocalFilesystemStorage(tmp_path)

    async def broken() -> AsyncIterator[bytes]:
        yield b"partial"
        raise RuntimeError("stream failed")

    with pytest.raises(RuntimeError):
        await storage.save(broken())
    assert list(tmp_path.rglob(".kh-upload-*.tmp")) == []
    assert list(tmp_path.rglob("[0-9a-f]")) == []


@pytest.mark.asyncio
async def test_validation_hashes_and_sanitizes_filename(tmp_path) -> None:
    storage = LocalFilesystemStorage(tmp_path)
    content = b"hello\n"
    result = await validate_and_store(_upload("../safe.txt", content), storage, 100)
    assert result.original_filename == "safe.txt"
    assert result.checksum_sha256 == hashlib.sha256(content).hexdigest()
    assert result.media_type == "text/plain"


@pytest.mark.asyncio
async def test_validation_rejects_empty_unsupported_malformed_and_oversized(tmp_path) -> None:
    storage = LocalFilesystemStorage(tmp_path)
    cases = [
        (_upload("empty.md", b""), 100, "empty_file"),
        (_upload("bad.exe", b"data"), 100, "unsupported_file_type"),
        (_upload("bad.pdf", b"not a PDF"), 100, "invalid_file_content"),
        (_upload("large.txt", b"12345"), 4, "file_too_large"),
        (_upload("binary.txt", b"\xff"), 100, "invalid_file_content"),
    ]
    for upload, maximum, reason in cases:
        with pytest.raises(UploadValidationError, match=reason) as error:
            await validate_and_store(upload, storage, maximum)
        if reason == "file_too_large":
            assert isinstance(error.value, UploadTooLarge)
    assert not list(tmp_path.rglob("[0-9a-f][0-9a-f]/*"))


def test_filename_sanitization_handles_windows_paths_and_empty_names() -> None:
    assert sanitize_filename(r"C:\private\report.md") == "report.md"
    with pytest.raises(UploadValidationError, match="invalid_filename"):
        sanitize_filename("../")


@pytest.mark.asyncio
async def test_docx_content_requires_expected_office_members(tmp_path) -> None:
    storage = LocalFilesystemStorage(tmp_path)
    malformed = io.BytesIO()
    with zipfile.ZipFile(malformed, "w") as archive:
        archive.writestr("random.txt", "not a document")
    with pytest.raises(UploadValidationError, match="invalid_file_content"):
        await validate_and_store(_upload("bad.docx", malformed.getvalue()), storage, 10000)

    valid = io.BytesIO()
    with zipfile.ZipFile(valid, "w") as archive:
        archive.writestr("[Content_Types].xml", "<Types/>")
        archive.writestr("word/document.xml", "<document/>")
    result = await validate_and_store(_upload("good.docx", valid.getvalue()), storage, 10000)
    assert (
        result.media_type
        == "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    )
