"""Format-aware text extraction from objects in the document storage abstraction."""

from __future__ import annotations

import asyncio
import codecs
import logging
import tempfile
import zipfile
from collections.abc import AsyncIterable
from typing import IO, Literal
from uuid import UUID

from docx import Document as DocxDocument
from docx.table import Table
from pydantic import BaseModel, ConfigDict
from pypdf import PdfReader

from knowledgehub.infrastructure.storage import DocumentStorage
from knowledgehub.models import DocumentVersion

logger = logging.getLogger(__name__)

DetectedFormat = Literal["pdf", "docx", "txt", "markdown"]
SPOOL_MEMORY_LIMIT_BYTES = 1024 * 1024
READ_CHUNK_BYTES = 64 * 1024
SUPPORTED_TEXT_MEDIA_TYPES = {"text/plain": "txt", "text/markdown": "markdown"}
DOCX_MEDIA_TYPE = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


class ExtractionFailure(ValueError):
    """Base class for safe, classified document extraction failures."""


class StorageObjectMissing(ExtractionFailure):
    """The referenced object no longer exists in storage."""


class StorageReadFailure(ExtractionFailure):
    """Storage metadata and bytes could not be read consistently."""


class DocumentTooLarge(ExtractionFailure):
    """The stored object exceeds a configured extraction resource limit."""


class UnsupportedDocumentFormat(ExtractionFailure):
    """The object is not one of the supported PDF, DOCX, TXT, or Markdown formats."""


class DocumentFormatMismatch(ExtractionFailure):
    """Detected content does not agree with the uploaded document media type."""


class CorruptDocument(ExtractionFailure):
    """A supported file signature was found, but its structure is malformed."""


class EmptyDocument(ExtractionFailure):
    """The document contains no extractable text."""


class EncryptedDocument(ExtractionFailure):
    """The document is encrypted and no password handling is configured."""


class ExtractionResult(BaseModel):
    """Typed, in-memory extraction output; contents are not persisted by this service."""

    model_config = ConfigDict(frozen=True)

    document_id: UUID
    document_version_id: UUID
    detected_format: DetectedFormat
    text: str
    pages: tuple[str, ...] = ()
    page_count: int | None = None
    metadata: dict[str, str | int | bool]


class DocumentExtractionService:
    """Read and extract document versions without changing domain state."""

    def __init__(
        self,
        storage: DocumentStorage,
        *,
        max_size_bytes: int,
        max_docx_uncompressed_bytes: int,
    ) -> None:
        if max_size_bytes < 1 or max_docx_uncompressed_bytes < 1:
            raise ValueError("extraction size limits must be positive")
        self._storage = storage
        self._max_size_bytes = max_size_bytes
        self._max_docx_uncompressed_bytes = max_docx_uncompressed_bytes

    async def extract(self, version: DocumentVersion) -> ExtractionResult:
        """Extract one stored version using bounded reads and an on-disk spool."""
        try:
            metadata = await self._storage.metadata(version.storage_key)
        except (OSError, ValueError) as exc:
            raise StorageReadFailure("storage metadata could not be read") from exc
        if metadata is None:
            raise StorageObjectMissing("document object is missing from storage")
        if metadata.size_bytes == 0:
            raise EmptyDocument("document object is empty")
        if metadata.size_bytes != version.size_bytes:
            raise StorageReadFailure("stored object size does not match document version metadata")
        if metadata.size_bytes > self._max_size_bytes:
            raise DocumentTooLarge("document exceeds the configured extraction size limit")

        with tempfile.SpooledTemporaryFile(
            max_size=min(SPOOL_MEMORY_LIMIT_BYTES, self._max_size_bytes), mode="w+b"
        ) as spool:
            total = await self._copy_to_spool(version.storage_key, spool)
            if total != metadata.size_bytes:
                raise StorageReadFailure("stored object size changed while it was read")
            try:
                return await asyncio.to_thread(
                    self._extract_spooled,
                    spool,
                    version,
                    metadata.size_bytes,
                )
            except ExtractionFailure:
                raise
            except Exception as exc:
                logger.warning(
                    "document_extraction.parser_failed",
                    extra={
                        "document_version_id": str(version.id),
                        "error_type": type(exc).__name__,
                    },
                )
                raise CorruptDocument("document parser rejected the stored object") from exc

    async def _copy_to_spool(self, storage_key: str, spool: IO[bytes]) -> int:
        total = 0
        try:
            chunks: AsyncIterable[bytes] = self._storage.iter_bytes(storage_key, READ_CHUNK_BYTES)
            async for chunk in chunks:
                total += len(chunk)
                if total > self._max_size_bytes:
                    raise DocumentTooLarge("document exceeds the configured extraction size limit")
                await asyncio.to_thread(spool.write, chunk)
        except ExtractionFailure:
            raise
        except FileNotFoundError as exc:
            raise StorageObjectMissing("document object disappeared from storage") from exc
        except OSError as exc:
            raise StorageReadFailure("document object could not be read") from exc
        return total

    def _extract_spooled(
        self,
        stream: IO[bytes],
        version: DocumentVersion,
        size_bytes: int,
    ) -> ExtractionResult:
        stream.seek(0)
        signature = stream.read(8)
        stream.seek(0)
        if signature.startswith(b"%PDF-"):
            self._require_media_type(version.media_type, "application/pdf")
            return self._extract_pdf(stream, version, size_bytes)
        if version.media_type == "application/pdf":
            raise CorruptDocument("PDF signature is missing")
        if signature.startswith(b"PK"):
            if version.media_type != DOCX_MEDIA_TYPE:
                raise DocumentFormatMismatch("ZIP content does not match the declared media type")
            return self._extract_docx(stream, version, size_bytes)
        if version.media_type == DOCX_MEDIA_TYPE:
            raise CorruptDocument("DOCX ZIP signature is missing")
        if version.media_type not in SUPPORTED_TEXT_MEDIA_TYPES:
            raise UnsupportedDocumentFormat("content is not a supported document format")
        text_format: Literal["txt", "markdown"] = (
            "txt" if version.media_type == "text/plain" else "markdown"
        )
        return self._extract_text(stream, version, size_bytes, text_format)

    @staticmethod
    def _require_media_type(actual: str, expected: str) -> None:
        if actual != expected:
            raise DocumentFormatMismatch("detected file signature does not match media type")

    @staticmethod
    def _extract_pdf(
        stream: IO[bytes], version: DocumentVersion, size_bytes: int
    ) -> ExtractionResult:
        reader = PdfReader(stream, strict=True)
        if reader.is_encrypted:
            raise EncryptedDocument("encrypted PDF extraction is not configured")
        pages = tuple((page.extract_text() or "") for page in reader.pages)
        if not pages:
            raise EmptyDocument("PDF has no pages")
        if not any(page.strip() for page in pages):
            raise EmptyDocument("PDF contains no extractable text")
        return ExtractionResult(
            document_id=version.document_id,
            document_version_id=version.id,
            detected_format="pdf",
            text="\n\n\f\n\n".join(pages),
            pages=pages,
            page_count=len(pages),
            metadata={"parser": "pypdf", "size_bytes": size_bytes},
        )

    def _extract_docx(
        self,
        stream: IO[bytes],
        version: DocumentVersion,
        size_bytes: int,
    ) -> ExtractionResult:
        try:
            with zipfile.ZipFile(stream) as archive:
                members = archive.infolist()
                names = {member.filename for member in members}
                if "[Content_Types].xml" not in names or "word/document.xml" not in names:
                    raise DocumentFormatMismatch("ZIP archive is not a DOCX document")
                if sum(member.file_size for member in members) > self._max_docx_uncompressed_bytes:
                    raise DocumentTooLarge("DOCX uncompressed content exceeds the configured limit")
                if any(member.file_size > self._max_docx_uncompressed_bytes for member in members):
                    raise DocumentTooLarge("DOCX member exceeds the configured uncompressed limit")
            stream.seek(0)
            document = DocxDocument(stream)
            blocks: list[str] = []
            paragraph_count = 0
            table_count = 0
            for block in document.iter_inner_content():
                if isinstance(block, Table):
                    table_count += 1
                    for row in block.rows:
                        cells = [" ".join(cell.text.splitlines()).strip() for cell in row.cells]
                        blocks.append("| " + " | ".join(cells) + " |")
                else:
                    paragraph_count += 1
                    text = block.text.strip()
                    if not text:
                        continue
                    style_name = block.style.name if block.style is not None else ""
                    if style_name.startswith("Heading "):
                        try:
                            level = min(6, max(1, int(style_name.removeprefix("Heading "))))
                        except ValueError:
                            level = 1
                        text = f"{'#' * level} {text}"
                    elif style_name.startswith("List Bullet"):
                        text = f"- {text}"
                    elif style_name.startswith("List Number"):
                        text = f"1. {text}"
                    blocks.append(text)
        except (DocumentFormatMismatch, DocumentTooLarge):
            raise
        except Exception as exc:
            raise CorruptDocument("DOCX structure could not be parsed") from exc

        extracted = "\n".join(blocks)
        if not extracted.strip():
            raise EmptyDocument("DOCX contains no extractable text")
        return ExtractionResult(
            document_id=version.document_id,
            document_version_id=version.id,
            detected_format="docx",
            text=extracted,
            metadata={
                "parser": "python-docx",
                "size_bytes": size_bytes,
                "paragraph_count": paragraph_count,
                "table_count": table_count,
            },
        )

    @staticmethod
    def _extract_text(
        stream: IO[bytes],
        version: DocumentVersion,
        size_bytes: int,
        detected_format: Literal["txt", "markdown"],
    ) -> ExtractionResult:
        decoder = codecs.getincrementaldecoder("utf-8-sig")("strict")
        parts: list[str] = []
        try:
            while chunk := stream.read(READ_CHUNK_BYTES):
                if b"\x00" in chunk:
                    raise DocumentFormatMismatch("text document contains binary NUL bytes")
                parts.append(decoder.decode(chunk))
            parts.append(decoder.decode(b"", final=True))
        except UnicodeDecodeError as exc:
            raise CorruptDocument("text document is not valid UTF-8") from exc
        text = "".join(parts).replace("\r\n", "\n").replace("\r", "\n")
        if not text.strip():
            raise EmptyDocument("text document contains no text")
        return ExtractionResult(
            document_id=version.document_id,
            document_version_id=version.id,
            detected_format=detected_format,
            text=text,
            metadata={"parser": "utf-8", "size_bytes": size_bytes},
        )


__all__ = [
    "CorruptDocument",
    "DocumentExtractionService",
    "DocumentFormatMismatch",
    "DocumentTooLarge",
    "EmptyDocument",
    "EncryptedDocument",
    "ExtractionFailure",
    "ExtractionResult",
    "StorageObjectMissing",
    "StorageReadFailure",
    "UnsupportedDocumentFormat",
]
