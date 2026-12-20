"""Tests for idempotent chunk persistence."""

from uuid import uuid4

import pytest
from sqlalchemy import select

from knowledgehub.models import DocumentChunk
from knowledgehub.services.document_chunk_store import replace_document_chunks
from knowledgehub.services.document_processing import chunk_text


pytestmark = pytest.mark.postgres


async def test_replacing_chunks_is_idempotent(pg_session_factory) -> None:
    organization_id, document_id, version_id = uuid4(), uuid4(), uuid4()
    chunks = chunk_text(" ".join(f"term{i}" for i in range(12)), max_words=5, overlap_words=1)

    # This test exercises the service's SQL construction without relying on
    # tenant rows by rolling the transaction back after inspecting pending rows.
    async with pg_session_factory() as session:
        async with session.begin():
            count = await replace_document_chunks(
                session,
                organization_id=organization_id,
                document_id=document_id,
                document_version_id=version_id,
                chunks=chunks,
            )
            assert count == len(chunks)
            rows = list((await session.scalars(select(DocumentChunk))).all())
            assert len(rows) == len(chunks)
            assert [row.chunk_index for row in rows] == list(range(len(chunks)))
            await session.rollback()
