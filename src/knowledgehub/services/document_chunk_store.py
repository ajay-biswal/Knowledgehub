"""Transactional persistence for deterministic document chunks."""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession

from knowledgehub.models import DocumentChunk
from knowledgehub.services.document_processing import TextChunk


async def replace_document_chunks(
    session: AsyncSession,
    *,
    organization_id: UUID,
    document_id: UUID,
    document_version_id: UUID,
    chunks: tuple[TextChunk, ...],
) -> int:
    """Replace one version's chunks atomically; retries produce the same rows."""
    await session.execute(
        delete(DocumentChunk).where(
            DocumentChunk.organization_id == organization_id,
            DocumentChunk.document_id == document_id,
            DocumentChunk.document_version_id == document_version_id,
        )
    )
    session.add_all(
        [
            DocumentChunk(
                organization_id=organization_id,
                document_id=document_id,
                document_version_id=document_version_id,
                chunk_index=chunk.index,
                content=chunk.text,
                start_char=chunk.start_char,
                end_char=chunk.end_char,
                word_count=chunk.word_count,
            )
            for chunk in chunks
        ]
    )
    await session.flush()
    return len(chunks)


__all__ = ["replace_document_chunks"]
