"""Transactional outbox delivery and PostgreSQL lease concurrency tests."""

from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from knowledgehub.core.config import Settings
from knowledgehub.events.contracts import DocumentUploadedEvent, DocumentUploadedPayload
from knowledgehub.models import OutboxEvent
from knowledgehub.services.outbox_publisher import OutboxPublisher

pytestmark = pytest.mark.postgres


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
            original_filename="notes.txt",
            media_type="text/plain",
            size_bytes=4,
            checksum_sha256="a" * 64,
        ),
    )


async def _seed(factory: async_sessionmaker[AsyncSession], count: int = 1) -> list[UUID]:
    rows: list[OutboxEvent] = []
    for _ in range(count):
        event = _event()
        rows.append(
            OutboxEvent(
                event_id=event.event_id,
                event_type=event.event_type,
                event_version=event.event_version,
                aggregate_id=event.aggregate_id,
                partition_key=str(event.payload.document_id),
                payload=event.model_dump(mode="json"),
            )
        )
    async with factory() as session:
        session.add_all(rows)
        await session.commit()
    return [row.id for row in rows]


async def _row(factory: async_sessionmaker[AsyncSession], row_id: UUID) -> OutboxEvent:
    async with factory() as session:
        row = await session.get(OutboxEvent, row_id)
        assert row is not None
        return row


class RecordingProducer:
    def __init__(self, *, failure: Exception | None = None) -> None:
        self.events: list[DocumentUploadedEvent] = []
        self.failure = failure

    async def send_event(self, event: DocumentUploadedEvent) -> None:
        if self.failure is not None:
            raise self.failure
        self.events.append(event)


async def test_empty_outbox_poll_returns_without_publishing(
    pg_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    producer = RecordingProducer()
    publisher = OutboxPublisher(pg_session_factory, producer, Settings(_env_file=None))

    assert await publisher.run_once() == 0
    assert producer.events == []


async def test_concurrent_publishers_claim_disjoint_rows(
    pg_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    await _seed(pg_session_factory, 4)
    settings = Settings(_env_file=None, outbox_batch_size=2)
    first = OutboxPublisher(pg_session_factory, RecordingProducer(), settings, publisher_id="one")
    second = OutboxPublisher(pg_session_factory, RecordingProducer(), settings, publisher_id="two")

    import asyncio

    batches = await asyncio.gather(first.claim_batch(), second.claim_batch())
    claimed_ids = [item.id for batch in batches for item in batch]
    assert len(claimed_ids) == 4
    assert len(set(claimed_ids)) == 4
    statuses = [(await _row(pg_session_factory, row_id)).status for row_id in claimed_ids]
    assert statuses == ["processing"] * 4


async def test_expired_lease_is_recovered_by_another_publisher(
    pg_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    row_id = (await _seed(pg_session_factory))[0]
    settings = Settings(_env_file=None)
    first = OutboxPublisher(pg_session_factory, RecordingProducer(), settings, publisher_id="first")
    second = OutboxPublisher(
        pg_session_factory, RecordingProducer(), settings, publisher_id="second"
    )
    assert [item.id for item in await first.claim_batch()] == [row_id]

    async with pg_session_factory() as session:
        await session.execute(
            update(OutboxEvent)
            .where(OutboxEvent.id == row_id)
            .values(locked_until=datetime.now(UTC) - timedelta(seconds=1))
        )
        await session.commit()

    claimed = await second.claim_batch()
    assert [item.id for item in claimed] == [row_id]
    row = await _row(pg_session_factory, row_id)
    assert row.locked_by == "second"
    assert row.attempts == 2


async def test_successful_acknowledgement_marks_event_published(
    pg_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    row_id = (await _seed(pg_session_factory))[0]
    producer = RecordingProducer()
    publisher = OutboxPublisher(pg_session_factory, producer, Settings(_env_file=None))

    assert await publisher.run_once() == 1
    row = await _row(pg_session_factory, row_id)
    assert len(producer.events) == 1
    assert row.status == "published"
    assert row.published_at is not None
    assert row.locked_until is None and row.locked_by is None


async def test_publish_failure_schedules_retry_then_exhausts_attempts(
    pg_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    row_id = (await _seed(pg_session_factory))[0]
    producer = RecordingProducer(failure=RuntimeError("password=must-not-be-stored"))
    settings = Settings(
        _env_file=None,
        outbox_max_attempts=2,
        outbox_retry_base_seconds=5,
        outbox_retry_max_seconds=5,
        outbox_retry_jitter_ratio=0,
    )
    publisher = OutboxPublisher(pg_session_factory, producer, settings)

    await publisher.run_once()
    row = await _row(pg_session_factory, row_id)
    assert row.status == "pending"
    assert row.attempts == 1
    assert row.next_attempt_at > datetime.now(UTC)
    assert row.last_error == "RuntimeError"
    assert "must-not-be-stored" not in (row.last_error or "")

    async with pg_session_factory() as session:
        await session.execute(
            update(OutboxEvent)
            .where(OutboxEvent.id == row_id)
            .values(next_attempt_at=datetime.now(UTC) - timedelta(seconds=1))
        )
        await session.commit()
    await publisher.run_once()
    row = await _row(pg_session_factory, row_id)
    assert row.status == "failed"
    assert row.attempts == 2
    assert row.locked_until is None and row.locked_by is None


async def test_publish_then_database_failure_can_duplicate_after_lease_expiry(
    pg_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    row_id = (await _seed(pg_session_factory))[0]
    producer = RecordingProducer()
    publisher = OutboxPublisher(pg_session_factory, producer, Settings(_env_file=None))

    async def fail_status_update(event_id: UUID) -> None:
        async with pg_session_factory() as session, session.begin():
            await session.execute(
                update(OutboxEvent)
                .where(OutboxEvent.id == event_id)
                .values(
                    status="published",
                    published_at=datetime.now(UTC),
                    locked_until=None,
                    locked_by=None,
                )
            )
            raise RuntimeError("simulated PostgreSQL status update failure")

    publisher._mark_published = fail_status_update  # type: ignore[method-assign]
    with pytest.raises(RuntimeError, match="status update failure"):
        await publisher.run_once()
    assert len(producer.events) == 1
    row = await _row(pg_session_factory, row_id)
    assert row.status == "processing"
    assert row.published_at is None

    async with pg_session_factory() as session:
        await session.execute(
            update(OutboxEvent)
            .where(OutboxEvent.id == row_id)
            .values(locked_until=datetime.now(UTC) - timedelta(seconds=1))
        )
        await session.commit()
    retrying = OutboxPublisher(pg_session_factory, producer, Settings(_env_file=None))
    await retrying.run_once()
    assert len(producer.events) == 2
    assert (await _row(pg_session_factory, row_id)).status == "published"
