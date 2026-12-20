"""PostgreSQL-backed event inbox atomicity and duplicate-delivery tests."""

import asyncio
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from knowledgehub.events.contracts import DocumentUploadedEvent, DocumentUploadedPayload
from knowledgehub.models import Organization, ProcessedEvent
from knowledgehub.services.event_consumer import (
    EventProcessingPipeline,
    EventSource,
    ProcessingOutcome,
)

pytestmark = pytest.mark.postgres


def _event(organization_id: UUID) -> DocumentUploadedEvent:
    document_id = uuid4()
    return DocumentUploadedEvent(
        organization_id=organization_id,
        workspace_id=uuid4(),
        aggregate_id=document_id,
        correlation_id=uuid4(),
        payload=DocumentUploadedPayload(
            document_id=document_id,
            document_version_id=uuid4(),
            version_number=1,
            original_filename="inbox.txt",
            media_type="text/plain",
            size_bytes=4,
            checksum_sha256="c" * 64,
        ),
    )


async def _organization(factory: async_sessionmaker[AsyncSession]) -> Organization:
    async with factory() as session:
        org = Organization(name="Inbox org", slug="inbox-" + uuid4().hex[:12])
        session.add(org)
        await session.commit()
        return org


class AppendOrganizationName:
    def __init__(self, organization_id: UUID, suffix: str = "-handled") -> None:
        self.organization_id = organization_id
        self.suffix = suffix
        self.calls = 0

    async def handle(self, session: AsyncSession, event: DocumentUploadedEvent) -> None:
        del event
        self.calls += 1
        organization = await session.get(Organization, self.organization_id)
        assert organization is not None
        organization.name += self.suffix


async def test_handler_state_and_inbox_marker_commit_atomically(
    pg_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    org = await _organization(pg_session_factory)
    event = _event(org.id)
    handler = AppendOrganizationName(org.id)
    pipeline = EventProcessingPipeline(
        pg_session_factory, "consumer-a", {event.event_type: handler}
    )
    source = EventSource("kh.document.uploaded.v1", 0, 17)

    result = await pipeline.process(event, source)
    duplicate = await pipeline.process(event, source)

    assert result == ProcessingOutcome.PROCESSED
    assert duplicate == ProcessingOutcome.DUPLICATE
    assert handler.calls == 1
    async with pg_session_factory() as session:
        stored_org = await session.get(Organization, org.id)
        marker = await session.scalar(
            select(ProcessedEvent).where(
                ProcessedEvent.consumer_name == "consumer-a",
                ProcessedEvent.event_id == event.event_id,
            )
        )
        assert stored_org is not None and stored_org.name == "Inbox org-handled"
        assert marker is not None
        assert (marker.source_topic, marker.source_partition, marker.source_offset) == (
            source.topic,
            source.partition,
            source.offset,
        )


async def test_different_consumer_groups_process_same_event_independently(
    pg_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    org = await _organization(pg_session_factory)
    event = _event(org.id)
    source = EventSource("kh.document.uploaded.v1", 1, 2)
    first_handler = AppendOrganizationName(org.id, "-first")
    second_handler = AppendOrganizationName(org.id, "-second")
    first = EventProcessingPipeline(
        pg_session_factory, "consumer-first", {event.event_type: first_handler}
    )
    second = EventProcessingPipeline(
        pg_session_factory, "consumer-second", {event.event_type: second_handler}
    )

    assert await first.process(event, source) == ProcessingOutcome.PROCESSED
    assert await second.process(event, source) == ProcessingOutcome.PROCESSED
    async with pg_session_factory() as session:
        markers = list(
            await session.scalars(
                select(ProcessedEvent).where(ProcessedEvent.event_id == event.event_id)
            )
        )
        stored_org = await session.get(Organization, org.id)
    assert {marker.consumer_name for marker in markers} == {"consumer-first", "consumer-second"}
    assert stored_org is not None and stored_org.name == "Inbox org-first-second"


async def test_database_failure_rolls_back_business_state_and_inbox_marker(
    pg_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    org = await _organization(pg_session_factory)
    event = _event(org.id)

    class FailingHandler(AppendOrganizationName):
        async def handle(self, session: AsyncSession, event: DocumentUploadedEvent) -> None:
            await super().handle(session, event)
            raise SQLAlchemyError("simulated database transaction failure")

    pipeline = EventProcessingPipeline(
        pg_session_factory,
        "consumer-failing",
        {event.event_type: FailingHandler(org.id)},
    )
    with pytest.raises(SQLAlchemyError):
        await pipeline.process(event, EventSource("kh.document.uploaded.v1", 0, 4))

    async with pg_session_factory() as session:
        stored_org = await session.get(Organization, org.id)
        marker = await session.scalar(
            select(ProcessedEvent).where(
                ProcessedEvent.consumer_name == "consumer-failing",
                ProcessedEvent.event_id == event.event_id,
            )
        )
    assert stored_org is not None and stored_org.name == "Inbox org"
    assert marker is None


async def test_concurrent_duplicate_deliveries_commit_handler_effect_once(
    pg_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    org = await _organization(pg_session_factory)
    event = _event(org.id)
    both_handlers_started = asyncio.Event()

    class ConcurrentHandler(AppendOrganizationName):
        async def handle(self, session: AsyncSession, event: DocumentUploadedEvent) -> None:
            self.calls += 1
            if self.calls == 2:
                both_handlers_started.set()
            await both_handlers_started.wait()
            await super().handle(session, event)

    handler = ConcurrentHandler(org.id)
    pipeline = EventProcessingPipeline(
        pg_session_factory, "consumer-concurrent", {event.event_type: handler}
    )
    source = EventSource("kh.document.uploaded.v1", 0, 9)
    results = await asyncio.gather(
        pipeline.process(event, source),
        pipeline.process(event, source),
    )

    assert sorted(results) == [ProcessingOutcome.DUPLICATE, ProcessingOutcome.PROCESSED]
    async with pg_session_factory() as session:
        stored_org = await session.get(Organization, org.id)
        markers = list(
            await session.scalars(
                select(ProcessedEvent).where(
                    ProcessedEvent.consumer_name == "consumer-concurrent",
                    ProcessedEvent.event_id == event.event_id,
                )
            )
        )
    assert stored_org is not None and stored_org.name == "Inbox org-handled"
    assert len(markers) == 1
