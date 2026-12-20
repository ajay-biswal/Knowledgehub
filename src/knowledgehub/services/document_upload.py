"""Validation and persistence use cases for document uploads."""

from __future__ import annotations

import hashlib
import logging
import re
import unicodedata
import zipfile
import zlib
from collections.abc import AsyncIterator
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import BinaryIO
from uuid import UUID, uuid4

from fastapi import UploadFile
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from knowledgehub.events.contracts import DocumentUploadedEvent, DocumentUploadedPayload
from knowledgehub.infrastructure.storage import DocumentStorage, StoredObject
from knowledgehub.models import Document, DocumentVersion, OutboxEvent
from knowledgehub.services.transactions import commit_on_success

logger = logging.getLogger(__name__)
CHUNK_SIZE = 64 * 1024
ALLOWED_TYPES = {
    ".pdf": "application/pdf",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".txt": "text/plain",
    ".md": "text/markdown",
    ".markdown": "text/markdown",
}


class UploadValidationError(ValueError):
    """An upload does not satisfy the supported document policy."""


class UploadTooLarge(UploadValidationError):
    pass


@dataclass(frozen=True, slots=True)
class ValidatedUpload:
    original_filename: str
    media_type: str
    checksum_sha256: str
    stored: StoredObject


def sanitize_filename(filename: str | None) -> str:
    value = unicodedata.normalize("NFKC", filename or "").replace("\\", "/")
    value = PurePosixPath(value).name
    value = "".join(char for char in value if char.isprintable() and char not in "/\\")
    value = value.strip().strip(".")
    if not value or value in {".", ".."}:
        raise UploadValidationError("invalid_filename")
    if len(value) > 255:
        stem, dot, suffix = value.rpartition(".")
        value = f"{stem[: 255 - len(suffix) - 1]}.{suffix}" if dot else value[:255]
    return value


def _inspect_docx(file_obj: BinaryIO) -> bool:
    try:
        file_obj.seek(0)
        with zipfile.ZipFile(file_obj) as archive:
            names = set(archive.namelist())
            required = {"[Content_Types].xml", "word/document.xml"}
            if not required.issubset(names):
                return False
            # Bound decompression during signature checks; this is not a full
            # parser or malware scan and does not prove the document is safe.
            for member in required:
                info = archive.getinfo(member)
                if info.file_size > 2 * 1024 * 1024:
                    return False
                archive.read(member)
            return True
    except (OSError, EOFError, ValueError, zlib.error, zipfile.BadZipFile, RuntimeError):
        return False
    finally:
        file_obj.seek(0)


async def validate_and_store(
    upload: UploadFile, storage: DocumentStorage, max_size_bytes: int
) -> ValidatedUpload:
    filename = sanitize_filename(upload.filename)
    upload.file.seek(0, 2)
    incoming_size = upload.file.tell()
    upload.file.seek(0)
    if incoming_size > max_size_bytes:
        raise UploadTooLarge("file_too_large")
    extension = PurePosixPath(filename).suffix.lower()
    media_type = ALLOWED_TYPES.get(extension)
    if media_type is None:
        raise UploadValidationError("unsupported_file_type")
    if extension == ".docx" and not _inspect_docx(upload.file):
        raise UploadValidationError("invalid_file_content")

    digest = hashlib.sha256()
    total = 0
    initial = bytearray()
    tail = bytearray()
    text_decoder = None
    if extension in {".txt", ".md", ".markdown"}:
        import codecs

        text_decoder = codecs.getincrementaldecoder("utf-8")("strict")

    async def chunks() -> AsyncIterator[bytes]:
        nonlocal total
        while chunk := await upload.read(CHUNK_SIZE):
            total += len(chunk)
            if total > max_size_bytes:
                raise UploadTooLarge("file_too_large")
            digest.update(chunk)
            if len(initial) < 8:
                initial.extend(chunk[: 8 - len(initial)])
            tail.extend(chunk)
            if len(tail) > 1024:
                del tail[:-1024]
            if text_decoder is not None:
                try:
                    text_decoder.decode(chunk)
                except UnicodeDecodeError as exc:
                    raise UploadValidationError("invalid_file_content") from exc
                if b"\x00" in chunk:
                    raise UploadValidationError("invalid_file_content")
            yield chunk
        if total == 0:
            raise UploadValidationError("empty_file")
        if extension == ".pdf" and (not initial.startswith(b"%PDF-") or b"%%EOF" not in tail):
            raise UploadValidationError("invalid_file_content")
        if text_decoder is not None:
            try:
                text_decoder.decode(b"", final=True)
            except UnicodeDecodeError as exc:
                raise UploadValidationError("invalid_file_content") from exc

    stored = await storage.save(chunks())
    return ValidatedUpload(filename, media_type, digest.hexdigest(), stored)


def _title(value: str) -> str:
    result = re.sub(r"\s+", " ", value).strip()
    if not result:
        raise UploadValidationError("title_required")
    return result


async def create_document(
    session: AsyncSession,
    storage: DocumentStorage,
    *,
    workspace_id: UUID,
    organization_id: UUID,
    user_id: UUID,
    title: str,
    description: str | None,
    upload: UploadFile,
    max_size_bytes: int,
) -> tuple[Document, DocumentVersion]:
    normalized_title = _title(title)
    validated = await validate_and_store(upload, storage, max_size_bytes)
    try:
        document = Document(
            id=uuid4(),
            workspace_id=workspace_id,
            organization_id=organization_id,
            created_by_user_id=user_id,
            title=normalized_title,
            description=description,
        )
        version = _version(document, user_id, validated, 1)
        session.add_all([document, version])
        async with commit_on_success(session):
            await session.flush()
            session.add(_upload_outbox_event(document, version))
            await session.flush()
    except BaseException:
        await _cleanup(storage, validated.stored)
        raise
    return document, version


async def create_document_version(
    session: AsyncSession,
    storage: DocumentStorage,
    *,
    document: Document,
    user_id: UUID,
    upload: UploadFile,
    max_size_bytes: int,
) -> DocumentVersion:
    validated = await validate_and_store(upload, storage, max_size_bytes)
    version: DocumentVersion | None = None
    try:
        async with commit_on_success(session):
            locked = await session.scalar(
                select(Document).where(Document.id == document.id).with_for_update()
            )
            if locked is None:
                raise LookupError("document_not_found")
            latest = await session.scalar(
                select(func.max(DocumentVersion.version_number)).where(
                    DocumentVersion.document_id == locked.id
                )
            )
            version = _version(locked, user_id, validated, (latest or 0) + 1)
            session.add(version)
            await session.flush()
            session.add(_upload_outbox_event(locked, version))
            await session.flush()
    except BaseException:
        await _cleanup(storage, validated.stored)
        raise
    assert version is not None
    return version


def _version(
    document: Document, user_id: UUID, upload: ValidatedUpload, number: int
) -> DocumentVersion:
    return DocumentVersion(
        id=uuid4(),
        organization_id=document.organization_id,
        document_id=document.id,
        uploaded_by_user_id=user_id,
        version_number=number,
        original_filename=upload.original_filename,
        storage_key=upload.stored.storage_key,
        media_type=upload.media_type,
        size_bytes=upload.stored.size_bytes,
        checksum_sha256=upload.checksum_sha256,
        status="uploaded",
    )


def _upload_outbox_event(document: Document, version: DocumentVersion) -> OutboxEvent:
    event = DocumentUploadedEvent(
        organization_id=document.organization_id,
        workspace_id=document.workspace_id,
        aggregate_id=document.id,
        correlation_id=uuid4(),
        payload=DocumentUploadedPayload(
            document_id=document.id,
            document_version_id=version.id,
            version_number=version.version_number,
            original_filename=version.original_filename,
            media_type=version.media_type,
            size_bytes=version.size_bytes,
            checksum_sha256=version.checksum_sha256,
        ),
    )
    return OutboxEvent(
        event_id=event.event_id,
        event_type=event.event_type,
        event_version=event.event_version,
        aggregate_id=event.aggregate_id,
        partition_key=str(document.id),
        payload=event.model_dump(mode="json"),
    )


async def _cleanup(storage: DocumentStorage, stored: StoredObject) -> None:
    try:
        await storage.delete(stored.storage_key)
    except Exception as exc:  # cleanup must not replace the transaction failure
        logger.error(
            "document_upload.storage_cleanup_failed",
            extra={"error_type": type(exc).__name__},
        )
