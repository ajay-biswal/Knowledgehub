"""Unit tests for versioned KnowledgeHub event contracts and topic routing."""

import json
from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest
from pydantic import ValidationError

from knowledgehub.events.contracts import (
    DocumentChunkingCompletedEvent,
    DocumentEmbeddingRequestedEvent,
    DocumentEventPayload,
    DocumentExtractionCompletedEvent,
    DocumentProcessingFailedEvent,
    DocumentProcessingRequestedEvent,
    DocumentUploadedEvent,
    EventDeserializationError,
    EventEnvelope,
    UnknownEventTypeError,
    UnsupportedEventVersionError,
    deserialize_event,
    serialize_event,
)
from knowledgehub.events.topics import (
    EVENT_TOPIC_MAP,
    TOPIC_DEFINITIONS,
    KafkaTopic,
    partition_key_for,
    topic_for,
)


def _ids() -> dict[str, UUID]:
    document_id = uuid4()
    return {
        "organization_id": uuid4(),
        "workspace_id": uuid4(),
        "aggregate_id": document_id,
        "correlation_id": uuid4(),
        "document_id": document_id,
        "document_version_id": uuid4(),
    }


def _uploaded_event() -> DocumentUploadedEvent:
    ids = _ids()
    return DocumentUploadedEvent(
        event_id=uuid4(),
        occurred_at=datetime(2026, 12, 20, 12, 30, tzinfo=UTC),
        organization_id=ids["organization_id"],
        workspace_id=ids["workspace_id"],
        aggregate_id=ids["aggregate_id"],
        correlation_id=ids["correlation_id"],
        payload={
            "document_id": ids["document_id"],
            "document_version_id": ids["document_version_id"],
            "version_number": 3,
            "original_filename": "report.pdf",
            "media_type": "application/pdf",
            "size_bytes": 2048,
            "checksum_sha256": "a" * 64,
        },
    )


@pytest.mark.parametrize(
    "event_type,payload",
    [
        (
            DocumentUploadedEvent,
            {
                "version_number": 2,
                "original_filename": "upload.md",
                "media_type": "text/markdown",
                "size_bytes": 10,
                "checksum_sha256": "b" * 64,
            },
        ),
        (DocumentProcessingRequestedEvent, {"version_number": 2}),
        (DocumentExtractionCompletedEvent, {}),
        (DocumentChunkingCompletedEvent, {}),
        (DocumentEmbeddingRequestedEvent, {}),
        (DocumentProcessingFailedEvent, {"failure_reason": "unsupported document"}),
    ],
)
def test_each_typed_event_payload_validates(event_type, payload) -> None:
    ids = _ids()
    common_payload = {
        "document_id": ids["document_id"],
        "document_version_id": ids["document_version_id"],
        **payload,
    }
    event = event_type(
        organization_id=ids["organization_id"],
        workspace_id=ids["workspace_id"],
        aggregate_id=ids["aggregate_id"],
        correlation_id=ids["correlation_id"],
        payload=common_payload,
    )
    assert event.payload.document_id == ids["document_id"]
    assert event.event_version == 1


def test_event_serialization_is_deterministic_and_round_trips_types() -> None:
    event = _uploaded_event()
    serialized = serialize_event(event)

    assert serialized == serialize_event(event)
    assert b'"event_id":"' in serialized
    assert b'"occurred_at":"2026-12-20T12:30:00Z"' in serialized
    parsed = deserialize_event(serialized)
    assert isinstance(parsed, DocumentUploadedEvent)
    assert parsed == event
    assert isinstance(parsed.event_id, UUID)
    assert parsed.occurred_at.tzinfo is not None


def test_event_version_must_be_positive_and_current_contract_is_version_one() -> None:
    ids = _ids()
    payload = {
        "document_id": ids["document_id"],
        "document_version_id": ids["document_version_id"],
        "version_number": 1,
    }
    with pytest.raises(ValidationError):
        DocumentProcessingRequestedEvent(
            organization_id=ids["organization_id"],
            workspace_id=ids["workspace_id"],
            aggregate_id=ids["aggregate_id"],
            correlation_id=ids["correlation_id"],
            event_version=0,
            payload=payload,
        )
    with pytest.raises(ValidationError):
        EventEnvelope[DocumentEventPayload](
            event_type="document.test",
            event_version=0,
            organization_id=ids["organization_id"],
            workspace_id=ids["workspace_id"],
            aggregate_id=ids["aggregate_id"],
            correlation_id=ids["correlation_id"],
            payload={
                "document_id": ids["document_id"],
                "document_version_id": ids["document_version_id"],
            },
        )
    with pytest.raises(ValidationError):
        DocumentProcessingRequestedEvent(
            organization_id=ids["organization_id"],
            workspace_id=ids["workspace_id"],
            aggregate_id=ids["aggregate_id"],
            correlation_id=ids["correlation_id"],
            event_version=2,
            payload=payload,
        )


def test_naive_timestamp_and_mismatched_aggregate_are_rejected() -> None:
    event = _uploaded_event().model_dump()
    event["occurred_at"] = datetime(2026, 12, 20, 12, 30)
    with pytest.raises(ValidationError, match="timezone"):
        DocumentUploadedEvent.model_validate(event)

    event = _uploaded_event().model_dump()
    event["aggregate_id"] = uuid4()
    with pytest.raises(ValidationError, match="aggregate_id"):
        DocumentUploadedEvent.model_validate(event)


def test_deserializer_rejects_unknown_types_invalid_json_and_unsupported_versions() -> None:
    raw = json.loads(serialize_event(_uploaded_event()))
    raw["event_type"] = "document.mystery"
    with pytest.raises(UnknownEventTypeError):
        deserialize_event(json.dumps(raw))

    raw["event_type"] = "document.uploaded"
    raw["event_version"] = 2
    with pytest.raises(UnsupportedEventVersionError):
        deserialize_event(json.dumps(raw))

    with pytest.raises(EventDeserializationError):
        deserialize_event(b"not-json")
    with pytest.raises(EventDeserializationError):
        deserialize_event(b"[]")


def test_topic_routing_and_document_partition_keys() -> None:
    uploaded = _uploaded_event()
    assert topic_for(uploaded) is KafkaTopic.DOCUMENT_UPLOADED
    assert partition_key_for(uploaded) == str(uploaded.payload.document_id)
    assert EVENT_TOPIC_MAP["document.processing.requested"] is KafkaTopic.DOCUMENT_PROCESSING
    assert EVENT_TOPIC_MAP["document.processing.failed"] is KafkaTopic.DOCUMENT_PROCESSING
    assert TOPIC_DEFINITIONS[KafkaTopic.DOCUMENT_PROCESSING_RETRY].reserved
    assert TOPIC_DEFINITIONS[KafkaTopic.DOCUMENT_PROCESSING_DLQ].reserved
    assert not TOPIC_DEFINITIONS[KafkaTopic.DOCUMENT_PROCESSING_RETRY].event_types
