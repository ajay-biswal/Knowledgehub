"""Domain handlers for document lifecycle events consumed from Kafka."""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from knowledgehub.core.config import Settings
from knowledgehub.events.contracts import (
    DocumentEmbeddingRequestedEvent,
    DocumentEmbeddingRequestedPayload,
    DocumentProcessingFailedEvent,
    DocumentProcessingFailedPayload,
    KnowledgeHubEvent,
    DocumentUploadedEvent,
)
from knowledgehub.infrastructure.storage import DocumentStorage
from knowledgehub.models import Document, DocumentVersion, OutboxEvent
from knowledgehub.services.document_chunk_store import replace_document_chunks
from knowledgehub.services.document_extraction import DocumentExtractionService, ExtractionFailure
from knowledgehub.services.document_processing import chunk_text, normalize_extracted_text


logger = logging.getLogger(__name__)


def _outbox_row(event: KnowledgeHubEvent) -> OutboxEvent:
    return OutboxEvent(
        event_id=event.event_id,
        event_type=event.event_type,
        event_version=event.event_version,
        aggregate_id=event.aggregate_id,
        partition_key=str(event.aggregate_id),
        payload=event.model_dump(mode="json"),
    )


class DocumentUploadedHandler:
    """Extract and chunk an uploaded version, then request its embedding stage.

    Chunk rows, version status and the next outbox event share the consumer's
    PostgreSQL transaction. The Kafka inbox marker is committed in that same
    transaction by EventProcessingPipeline.
    """

    def __init__(
        self,
        storage: DocumentStorage,
        settings: Settings,
        *,
        max_words: int = 220,
        overlap_words: int = 40,
    ) -> None:
        self._extractor = DocumentExtractionService(
            storage,
            max_size_bytes=settings.document_max_extraction_size_bytes,
            max_docx_uncompressed_bytes=settings.document_max_docx_uncompressed_bytes,
        )
        self._settings = settings
        self._max_words = max_words
        self._overlap_words = overlap_words

    async def handle(self, session: AsyncSession, event: KnowledgeHubEvent) -> None:
        if not isinstance(event, DocumentUploadedEvent):
            return
        version = await session.scalar(
            select(DocumentVersion)
            .where(
                DocumentVersion.id == event.payload.document_version_id,
                DocumentVersion.document_id == event.payload.document_id,
                DocumentVersion.organization_id == event.organization_id,
                DocumentVersion.version_number == event.payload.version_number,
            )
            .with_for_update()
        )
        document = await session.scalar(
            select(Document).where(
                Document.id == event.payload.document_id,
                Document.workspace_id == event.workspace_id,
                Document.organization_id == event.organization_id,
            )
        )
        if version is None or document is None:
            raise ValueError("uploaded_document_version_not_found")
        if version.status in {"completed", "failed"}:
            return

        version.status = "processing"
        try:
            extracted = await self._extractor.extract(version)
            normalized = normalize_extracted_text(extracted.text)
            chunks = chunk_text(
                normalized,
                max_words=self._max_words,
                overlap_words=self._overlap_words,
            )
            if not chunks:
                raise ValueError("document_contains_no_chunkable_text")
        except (ExtractionFailure, ValueError) as exc:
            reason = type(exc).__name__
            version.status = "failed"
            version.failure_reason = reason
            version.processed_at = datetime.now(UTC)
            failed = DocumentProcessingFailedEvent(
                organization_id=document.organization_id,
                workspace_id=document.workspace_id,
                aggregate_id=document.id,
                correlation_id=event.correlation_id,
                payload=DocumentProcessingFailedPayload(
                    document_id=document.id,
                    document_version_id=version.id,
                    failure_reason=reason,
                ),
            )
            session.add(_outbox_row(failed))
            logger.warning(
                "document.processing.failed",
                extra={"document_version_id": str(version.id), "failure_reason": reason},
            )
            return

        await replace_document_chunks(
            session,
            organization_id=document.organization_id,
            document_id=document.id,
            document_version_id=version.id,
            chunks=chunks,
        )
        requested = DocumentEmbeddingRequestedEvent(
            organization_id=document.organization_id,
            workspace_id=document.workspace_id,
            aggregate_id=document.id,
            correlation_id=event.correlation_id,
            payload=DocumentEmbeddingRequestedPayload(
                document_id=document.id,
                document_version_id=version.id,
            ),
        )
        session.add(_outbox_row(requested))
        logger.info(
            "document.chunking.completed",
            extra={
                "document_id": str(document.id),
                "document_version_id": str(version.id),
                "chunk_count": len(chunks),
            },
        )


__all__ = ["DocumentUploadedHandler"]
