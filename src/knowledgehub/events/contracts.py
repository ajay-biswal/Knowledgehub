"""Typed, versioned Kafka event envelopes and document event payloads."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Literal, cast
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field, PositiveInt, field_validator, model_validator


class EventEnvelope[PayloadT: BaseModel](BaseModel):
    """Common event metadata with a contract-typed payload."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    event_id: UUID = Field(default_factory=uuid4)
    event_type: str = Field(min_length=1)
    event_version: PositiveInt
    occurred_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    organization_id: UUID
    workspace_id: UUID
    aggregate_id: UUID
    correlation_id: UUID
    payload: PayloadT

    @field_validator("occurred_at")
    @classmethod
    def occurred_at_must_be_timezone_aware(cls, value: datetime) -> datetime:
        if value.utcoffset() is None:
            raise ValueError("occurred_at must include a timezone")
        return value

    @model_validator(mode="after")
    def aggregate_must_match_document(self) -> EventEnvelope[PayloadT]:
        payload_document_id = getattr(self.payload, "document_id", None)
        if payload_document_id is not None and payload_document_id != self.aggregate_id:
            raise ValueError("aggregate_id must match payload.document_id")
        return self


class DocumentEventPayload(BaseModel):
    """Shared document identifiers present in all current document events."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    document_id: UUID
    document_version_id: UUID


class DocumentUploadedPayload(DocumentEventPayload):
    """Metadata supported by DocumentVersion at upload time; no file bytes."""

    version_number: PositiveInt = Field(le=2_147_483_647)
    original_filename: str = Field(min_length=1, max_length=1024)
    media_type: str = Field(min_length=1, max_length=255)
    size_bytes: PositiveInt = Field(le=9_223_372_036_854_775_807)
    checksum_sha256: str = Field(pattern=r"^[0-9a-fA-F]{64}$")


class DocumentProcessingRequestedPayload(DocumentEventPayload):
    """Identifies the uploaded version that should be processed."""

    version_number: PositiveInt = Field(le=2_147_483_647)


class DocumentExtractionCompletedPayload(DocumentEventPayload):
    """Identifies extracted content without embedding text in the event."""


class DocumentChunkingCompletedPayload(DocumentEventPayload):
    """Identifies a chunking completion without inventing chunk persistence fields."""


class DocumentEmbeddingRequestedPayload(DocumentEventPayload):
    """Identifies the document version requiring embedding."""


class DocumentProcessingFailedPayload(DocumentEventPayload):
    """Identifies a failed version and its domain-supported failure reason."""

    failure_reason: str | None = None


class DocumentUploadedEvent(EventEnvelope[DocumentUploadedPayload]):
    event_type: Literal["document.uploaded"] = "document.uploaded"
    event_version: Literal[1] = 1


class DocumentProcessingRequestedEvent(EventEnvelope[DocumentProcessingRequestedPayload]):
    event_type: Literal["document.processing.requested"] = "document.processing.requested"
    event_version: Literal[1] = 1


class DocumentExtractionCompletedEvent(EventEnvelope[DocumentExtractionCompletedPayload]):
    event_type: Literal["document.extraction.completed"] = "document.extraction.completed"
    event_version: Literal[1] = 1


class DocumentChunkingCompletedEvent(EventEnvelope[DocumentChunkingCompletedPayload]):
    event_type: Literal["document.chunking.completed"] = "document.chunking.completed"
    event_version: Literal[1] = 1


class DocumentEmbeddingRequestedEvent(EventEnvelope[DocumentEmbeddingRequestedPayload]):
    event_type: Literal["document.embedding.requested"] = "document.embedding.requested"
    event_version: Literal[1] = 1


class DocumentProcessingFailedEvent(EventEnvelope[DocumentProcessingFailedPayload]):
    event_type: Literal["document.processing.failed"] = "document.processing.failed"
    event_version: Literal[1] = 1


type KnowledgeHubEvent = (
    DocumentUploadedEvent
    | DocumentProcessingRequestedEvent
    | DocumentExtractionCompletedEvent
    | DocumentChunkingCompletedEvent
    | DocumentEmbeddingRequestedEvent
    | DocumentProcessingFailedEvent
)


class EventDeserializationError(ValueError):
    """Raised when event bytes are not a valid JSON object envelope."""


class UnknownEventTypeError(EventDeserializationError):
    """Raised when a typed consumer receives an event type it does not know."""


class UnsupportedEventVersionError(EventDeserializationError):
    """Raised when a known event type has no registered contract version."""


_EVENT_CONTRACTS: dict[tuple[str, int], type[BaseModel]] = {
    ("document.uploaded", 1): DocumentUploadedEvent,
    ("document.processing.requested", 1): DocumentProcessingRequestedEvent,
    ("document.extraction.completed", 1): DocumentExtractionCompletedEvent,
    ("document.chunking.completed", 1): DocumentChunkingCompletedEvent,
    ("document.embedding.requested", 1): DocumentEmbeddingRequestedEvent,
    ("document.processing.failed", 1): DocumentProcessingFailedEvent,
}
_KNOWN_EVENT_TYPES = frozenset(event_type for event_type, _ in _EVENT_CONTRACTS)


def serialize_event(event: KnowledgeHubEvent) -> bytes:
    """Serialize a validated event into deterministic compact UTF-8 JSON."""
    return json.dumps(
        event.model_dump(mode="json"),
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
        allow_nan=False,
    ).encode("utf-8")


def deserialize_event(value: bytes | str) -> KnowledgeHubEvent:
    """Parse only registered event types and versions into their typed models."""
    try:
        data = json.loads(value)
    except (json.JSONDecodeError, UnicodeDecodeError, TypeError) as exc:
        raise EventDeserializationError("event must be valid JSON") from exc
    if not isinstance(data, dict):
        raise EventDeserializationError("event JSON must be an object")

    event_type = data.get("event_type")
    event_version = data.get("event_version")
    if not isinstance(event_type, str) or not event_type:
        raise EventDeserializationError("event_type must be a non-empty string")
    if type(event_version) is not int or event_version < 1:
        raise EventDeserializationError("event_version must be a positive integer")
    contract = _EVENT_CONTRACTS.get((event_type, event_version))
    if contract is None:
        if event_type not in _KNOWN_EVENT_TYPES:
            raise UnknownEventTypeError(f"unknown event type: {event_type}")
        raise UnsupportedEventVersionError(
            f"unsupported version {event_version} for event type {event_type}"
        )
    return cast(KnowledgeHubEvent, contract.model_validate(data))
