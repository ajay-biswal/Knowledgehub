"""Synthetic format and failure tests for document text extraction."""

from collections.abc import AsyncIterator
from io import BytesIO
from uuid import uuid4

import pytest
from docx import Document as DocxDocument
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from knowledgehub.infrastructure.storage import DocumentStorage, LocalFilesystemStorage
from knowledgehub.models import DocumentVersion
from knowledgehub.services.document_extraction import (
    CorruptDocument,
    DocumentExtractionService,
    DocumentFormatMismatch,
    DocumentTooLarge,
    EmptyDocument,
    ExtractionResult,
    StorageObjectMissing,
    UnsupportedDocumentFormat,
)


async def _chunks(value: bytes) -> AsyncIterator[bytes]:
    for start in range(0, len(value), 7):
        yield value[start : start + 7]


async def _store(storage: LocalFilesystemStorage, value: bytes) -> str:
    return (await storage.save(_chunks(value))).storage_key


def _version(storage_key: str, media_type: str, size: int) -> DocumentVersion:
    return DocumentVersion(
        id=uuid4(),
        organization_id=uuid4(),
        document_id=uuid4(),
        uploaded_by_user_id=uuid4(),
        version_number=1,
        original_filename="synthetic",
        storage_key=storage_key,
        media_type=media_type,
        size_bytes=size,
        checksum_sha256="d" * 64,
        status="uploaded",
    )


def _pdf_bytes() -> bytes:
    writer = PdfWriter()
    for page_text, y in (("First PDF page", 250), ("Second PDF page", 220)):
        page = writer.add_blank_page(width=300, height=300)
        font = writer._add_object(
            DictionaryObject(
                {
                    NameObject("/Type"): NameObject("/Font"),
                    NameObject("/Subtype"): NameObject("/Type1"),
                    NameObject("/BaseFont"): NameObject("/Helvetica"),
                }
            )
        )
        page[NameObject("/Resources")] = DictionaryObject(
            {NameObject("/Font"): DictionaryObject({NameObject("/F1"): font})}
        )
        content = DecodedStreamObject()
        content.set_data(f"BT /F1 12 Tf 30 {y} Td ({page_text}) Tj ET".encode())
        page[NameObject("/Contents")] = writer._add_object(content)
    output = BytesIO()
    writer.write(output)
    return output.getvalue()


def _docx_bytes() -> bytes:
    document = DocxDocument()
    document.add_heading("Synthetic heading", level=1)
    document.add_paragraph("Unicode text: café 世界")
    table = document.add_table(rows=1, cols=2)
    table.rows[0].cells[0].text = "Column A"
    table.rows[0].cells[1].text = "Column B"
    output = BytesIO()
    document.save(output)
    return output.getvalue()


def _service(storage: DocumentStorage, *, max_size: int = 1024 * 1024) -> DocumentExtractionService:
    return DocumentExtractionService(
        storage,
        max_size_bytes=max_size,
        max_docx_uncompressed_bytes=1024 * 1024,
    )


@pytest.mark.asyncio
async def test_extracts_pdf_with_page_boundaries_and_identifiers(tmp_path) -> None:
    storage = LocalFilesystemStorage(tmp_path)
    content = _pdf_bytes()
    version = _version(await _store(storage, content), "application/pdf", len(content))

    result = await _service(storage).extract(version)

    assert isinstance(result, ExtractionResult)
    assert result.document_id == version.document_id
    assert result.document_version_id == version.id
    assert result.detected_format == "pdf"
    assert result.page_count == 2
    assert result.pages == ("First PDF page", "Second PDF page")
    assert "\f" in result.text
    assert result.metadata["parser"] == "pypdf"


@pytest.mark.asyncio
async def test_extracts_docx_in_document_order_and_preserves_table_structure(tmp_path) -> None:
    storage = LocalFilesystemStorage(tmp_path)
    content = _docx_bytes()
    version = _version(
        await _store(storage, content),
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        len(content),
    )

    result = await _service(storage).extract(version)

    assert result.detected_format == "docx"
    assert result.page_count is None
    assert result.text.index("Synthetic heading") < result.text.index("Unicode text")
    assert "| Column A | Column B |" in result.text
    assert "café 世界" in result.text
    assert result.metadata["table_count"] == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("content", "media_type", "detected"),
    [
        ("Unicode: café 世界\n".encode(), "text/plain", "txt"),
        (b"# Heading\n\n**Markdown**", "text/markdown", "markdown"),
    ],
)
async def test_extracts_utf8_text_and_markdown(tmp_path, content, media_type, detected) -> None:
    storage = LocalFilesystemStorage(tmp_path)
    version = _version(await _store(storage, content), media_type, len(content))

    result = await _service(storage).extract(version)

    assert result.detected_format == detected
    if detected == "txt":
        assert "café 世界" in result.text
    else:
        assert "**Markdown**" in result.text


@pytest.mark.asyncio
async def test_empty_storage_object_has_explicit_failure(tmp_path) -> None:
    storage = LocalFilesystemStorage(tmp_path)
    key = await _store(storage, b"")
    with pytest.raises(EmptyDocument):
        await _service(storage).extract(_version(key, "text/plain", 0))


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("content", "media_type", "error"),
    [
        (b"%PDF-1.7 broken structure", "application/pdf", CorruptDocument),
        (b"not a PDF", "application/pdf", CorruptDocument),
        (b"%PDF-1.7 wrong declaration", "text/plain", DocumentFormatMismatch),
        (b"\x00\x01binary", "application/octet-stream", UnsupportedDocumentFormat),
    ],
)
async def test_invalid_mismatched_and_unsupported_contents_are_classified(
    tmp_path,
    content: bytes,
    media_type: str,
    error: type[Exception],
) -> None:
    storage = LocalFilesystemStorage(tmp_path)
    version = _version(await _store(storage, content), media_type, len(content))

    with pytest.raises(error):
        await _service(storage).extract(version)


@pytest.mark.asyncio
async def test_missing_object_and_size_limit_have_distinct_errors(tmp_path) -> None:
    storage = LocalFilesystemStorage(tmp_path)
    missing_version = _version(f"{uuid4().hex[:2]}/{uuid4().hex}", "text/plain", 1)
    with pytest.raises(StorageObjectMissing):
        await _service(storage).extract(missing_version)

    content = b"this content exceeds the configured limit"
    key = await _store(storage, content)
    with pytest.raises(DocumentTooLarge):
        await _service(storage, max_size=8).extract(_version(key, "text/plain", len(content)))
