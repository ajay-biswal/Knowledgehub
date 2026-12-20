"""Unit tests for idempotent chunk persistence orchestration."""

from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from knowledgehub.models import DocumentChunk
from knowledgehub.services.document_chunk_store import replace_document_chunks
from knowledgehub.services.document_processing import chunk_text


@pytest.mark.asyncio
async def test_replace_document_chunks_deletes_scope_and_adds_new_chunks() -> None:
    session = AsyncMock()
    organization_id, document_id, version_id = uuid4(), uuid4(), uuid4()
    chunks = chunk_text(" ".join(f"term{i}" for i in range(12)), max_words=5, overlap_words=1)

    count = await replace_document_chunks(
        session,
        organization_id=organization_id,
        document_id=document_id,
        document_version_id=version_id,
        chunks=chunks,
    )

    assert count == len(chunks)
    session.execute.assert_awaited_once()
    session.add_all.assert_called_once()
    rows = session.add_all.call_args.args[0]
    assert len(rows) == len(chunks)
    assert all(isinstance(row, DocumentChunk) for row in rows)
    assert [row.chunk_index for row in rows] == list(range(len(chunks)))
    assert all(row.organization_id == organization_id for row in rows)
    assert all(row.document_id == document_id for row in rows)
    assert all(row.document_version_id == version_id for row in rows)


@pytest.mark.asyncio
async def test_replace_document_chunks_supports_empty_replacement() -> None:
    session = AsyncMock()

    count = await replace_document_chunks(
        session,
        organization_id=uuid4(),
        document_id=uuid4(),
        document_version_id=uuid4(),
        chunks=(),
    )

    assert count == 0
    session.execute.assert_awaited_once()
    session.add_all.assert_called_once_with([])
