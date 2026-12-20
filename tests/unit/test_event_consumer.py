"""Processing flow tests for typed messages and failure boundaries."""

import asyncio
import base64
import hashlib
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy.exc import SQLAlchemyError

from knowledgehub.core.config import Settings
from knowledgehub.events.contracts import (
    DocumentUploadedEvent,
    DocumentUploadedPayload,
    serialize_event,
)
from knowledgehub.services.event_consumer import (
    EventHandlerFailure,
    EventSource,
    KafkaDeadLetterPublisher,
    KafkaEventWorker,
)


def _event() -> DocumentUploadedEvent:
    document_id = uuid4()
    return DocumentUploadedEvent(
        organization_id=uuid4(),
        workspace_id=uuid4(),
        aggregate_id=document_id,
        correlation_id=uuid4(),
        payload=DocumentUploadedPayload(
            document_id=document_id,
            document_version_id=uuid4(),
            version_number=1,
            original_filename="event.txt",
            media_type="text/plain",
            size_bytes=4,
            checksum_sha256="b" * 64,
        ),
    )


def _record(value: bytes):
    return SimpleNamespace(
        topic="kh.document.uploaded.v1",
        partition=1,
        offset=4,
        key=b"document-key",
        value=value,
    )


class FakeConsumer:
    def __init__(self) -> None:
        self.committed = []
        self.closed = False
        self.started = asyncio.Event()

    async def start(self, listener) -> None:
        self.started.set()

    async def poll(self):
        await asyncio.Event().wait()
        return {}

    async def commit_record(self, record) -> None:
        self.committed.append(record.offset)

    async def close(self) -> None:
        self.closed = True


class FakePipeline:
    def __init__(self, outcome="processed", error: Exception | None = None) -> None:
        self.outcome = outcome
        self.error = error
        self.calls = []

    async def process(self, event, source: EventSource):
        self.calls.append((event, source))
        if self.error is not None:
            raise self.error
        return self.outcome


class FakeDeadLetters:
    def __init__(self) -> None:
        self.records = []

    async def quarantine(self, record, error_code: str) -> None:
        self.records.append((record, error_code))


@pytest.mark.asyncio
async def test_valid_event_is_processed_before_its_offset_is_committed() -> None:
    consumer = FakeConsumer()
    pipeline = FakePipeline()
    dead_letters = FakeDeadLetters()
    worker = KafkaEventWorker(
        consumer,
        pipeline,
        dead_letters,
        Settings(_env_file=None),  # type: ignore[arg-type]
    )

    await worker._process_record(_record(serialize_event(_event())))

    assert len(pipeline.calls) == 1
    assert consumer.committed == [4]
    assert dead_letters.records == []


@pytest.mark.asyncio
async def test_malformed_event_goes_to_dlq_before_offset_commit() -> None:
    consumer = FakeConsumer()
    dead_letters = FakeDeadLetters()
    worker = KafkaEventWorker(
        consumer,
        FakePipeline(),
        dead_letters,
        Settings(_env_file=None),  # type: ignore[arg-type]
    )
    record = _record(b"not-json")

    await worker._process_record(record)

    assert dead_letters.records == [(record, "invalid_json")]
    assert consumer.committed == [4]


@pytest.mark.parametrize(
    ("payload", "failure_code"),
    [
        (b'{"event_type":"document.unknown","event_version":1}', "unknown_event_type"),
        (
            b'{"event_type":"document.uploaded","event_version":2}',
            "unsupported_event_version",
        ),
    ],
)
@pytest.mark.asyncio
async def test_unknown_and_unsupported_events_are_quarantined(
    payload: bytes,
    failure_code: str,
) -> None:
    consumer = FakeConsumer()
    dead_letters = FakeDeadLetters()
    worker = KafkaEventWorker(
        consumer,
        FakePipeline(),
        dead_letters,
        Settings(_env_file=None),  # type: ignore[arg-type]
    )
    record = _record(payload)

    await worker._process_record(record)

    assert dead_letters.records == [(record, failure_code)]
    assert consumer.committed == [4]


@pytest.mark.asyncio
async def test_dead_letter_publisher_preserves_replay_data_and_source_identity() -> None:
    class Producer:
        def __init__(self) -> None:
            self.call = None

        async def send_json(self, topic, payload, *, key=None):
            self.call = (topic, payload, key)

    producer = Producer()
    publisher = KafkaDeadLetterPublisher(producer)  # type: ignore[arg-type]
    record = _record(b"malformed-body")
    await publisher.quarantine(record, "invalid_json")

    assert producer.call is not None
    topic, payload, key = producer.call
    assert topic == "kh.document.processing.dlq.v1"
    assert key == "kh.document.uploaded.v1:1:4"
    assert payload["error_code"] == "invalid_json"
    assert payload["payload_base64"] == base64.b64encode(record.value).decode("ascii")
    assert payload["payload_sha256"] == hashlib.sha256(record.value).hexdigest()


@pytest.mark.asyncio
async def test_handler_failure_is_quarantined_but_database_failure_is_not_committed() -> None:
    record = _record(serialize_event(_event()))
    consumer = FakeConsumer()
    dead_letters = FakeDeadLetters()
    worker = KafkaEventWorker(
        consumer,
        FakePipeline(error=EventHandlerFailure("handler failure")),
        dead_letters,
        Settings(_env_file=None),  # type: ignore[arg-type]
    )
    await worker._process_record(record)
    assert dead_letters.records == [(record, "handler_failure")]
    assert consumer.committed == [4]

    failed_consumer = FakeConsumer()
    failed_worker = KafkaEventWorker(
        failed_consumer,
        FakePipeline(error=SQLAlchemyError("temporary database outage")),
        FakeDeadLetters(),
        Settings(_env_file=None),  # type: ignore[arg-type]
    )
    with pytest.raises(SQLAlchemyError):
        await failed_worker._process_record(record)
    assert failed_consumer.committed == []


@pytest.mark.asyncio
async def test_worker_cancellation_closes_consumer_without_advancing_offsets() -> None:
    consumer = FakeConsumer()
    worker = KafkaEventWorker(
        consumer,
        FakePipeline(),
        FakeDeadLetters(),
        Settings(_env_file=None),  # type: ignore[arg-type]
    )
    task = asyncio.create_task(worker.run(asyncio.Event()))
    await consumer.started.wait()
    task.cancel()

    with pytest.raises(asyncio.CancelledError):
        await task
    assert consumer.closed is True
    assert consumer.committed == []
