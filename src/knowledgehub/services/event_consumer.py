"""Transactional, idempotent event processing and manual-offset worker flow."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import logging
from dataclasses import dataclass
from typing import Protocol
from uuid import UUID

from aiokafka.errors import CommitFailedError  # type: ignore[import-untyped]
from aiokafka.structs import ConsumerRecord, TopicPartition  # type: ignore[import-untyped]
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from knowledgehub.core.config import Settings
from knowledgehub.events.contracts import (
    EventDeserializationError,
    KnowledgeHubEvent,
    UnknownEventTypeError,
    UnsupportedEventVersionError,
    deserialize_event,
)
from knowledgehub.events.topics import KafkaTopic
from knowledgehub.infrastructure.kafka import KafkaProducer
from knowledgehub.infrastructure.kafka_consumer import KafkaConsumerAdapter
from knowledgehub.models import ProcessedEvent

logger = logging.getLogger(__name__)


class EventHandler(Protocol):
    async def handle(self, session: AsyncSession, event: KnowledgeHubEvent) -> None: ...


class DeadLetterPublisher(Protocol):
    async def quarantine(self, record: ConsumerRecord, error_code: str) -> None: ...


class EventHandlerFailure(RuntimeError):
    """A non-database handler error that is safe to quarantine as permanent."""


class EventIdentityCollision(EventHandlerFailure):
    """An event ID was reused with a different event contract identity."""


class ProcessingOutcome:
    PROCESSED = "processed"
    DUPLICATE = "duplicate"


@dataclass(frozen=True, slots=True)
class EventSource:
    topic: str
    partition: int
    offset: int


class EventProcessingPipeline:
    """Run handler effects and inbox insertion inside one PostgreSQL transaction."""

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        consumer_name: str,
        handlers: dict[str, EventHandler],
    ) -> None:
        self._sessions = session_factory
        self._consumer_name = consumer_name
        self._handlers = handlers

    async def process(self, event: KnowledgeHubEvent, source: EventSource) -> str:
        try:
            async with self._sessions() as session, session.begin():
                existing = await session.scalar(
                    select(ProcessedEvent).where(
                        ProcessedEvent.consumer_name == self._consumer_name,
                        ProcessedEvent.event_id == event.event_id,
                    )
                )
                if existing is not None:
                    self._check_identity(existing, event)
                    return ProcessingOutcome.DUPLICATE

                handler = self._handlers.get(event.event_type)
                if handler is None:
                    raise EventHandlerFailure("no handler registered for event type")
                try:
                    await handler.handle(session, event)
                except SQLAlchemyError:
                    raise
                except EventHandlerFailure:
                    raise
                except Exception as exc:
                    raise EventHandlerFailure(type(exc).__name__) from exc

                session.add(
                    ProcessedEvent(
                        event_id=event.event_id,
                        consumer_name=self._consumer_name,
                        event_type=event.event_type,
                        event_version=event.event_version,
                        source_topic=source.topic,
                        source_partition=source.partition,
                        source_offset=source.offset,
                    )
                )
        except IntegrityError:
            # Another delivery may have inserted the same unique inbox key while
            # this transaction ran. The losing handler transaction is rolled back.
            existing = await self._find_processed(event.event_id)
            if existing is None:
                raise
            self._check_identity(existing, event)
            return ProcessingOutcome.DUPLICATE
        return ProcessingOutcome.PROCESSED

    async def _find_processed(self, event_id: UUID) -> ProcessedEvent | None:
        async with self._sessions() as session:
            return await session.scalar(
                select(ProcessedEvent).where(
                    ProcessedEvent.consumer_name == self._consumer_name,
                    ProcessedEvent.event_id == event_id,
                )
            )

    @staticmethod
    def _check_identity(existing: ProcessedEvent, event: KnowledgeHubEvent) -> None:
        if existing.event_type != event.event_type or existing.event_version != event.event_version:
            raise EventIdentityCollision("event ID conflicts with previously processed metadata")


class _RebalanceLogger:
    async def on_partitions_revoked(self, revoked: set[TopicPartition]) -> None:
        logger.info(
            "kafka.consumer.partitions_revoked",
            extra={"partitions": [(tp.topic, tp.partition) for tp in revoked]},
        )

    async def on_partitions_assigned(self, assigned: set[TopicPartition]) -> None:
        logger.info(
            "kafka.consumer.partitions_assigned",
            extra={"partitions": [(tp.topic, tp.partition) for tp in assigned]},
        )


class KafkaDeadLetterPublisher:
    """Send permanently invalid records to the centralized reserved DLQ topic."""

    def __init__(self, producer: KafkaProducer) -> None:
        self._producer = producer

    async def quarantine(self, record: ConsumerRecord, error_code: str) -> None:
        raw_value = record.value or b""
        raw_key = record.key
        source_key = f"{record.topic}:{record.partition}:{record.offset}"
        await self._producer.send_json(
            KafkaTopic.DOCUMENT_PROCESSING_DLQ.value,
            {
                "failure_type": "knowledgehub.consumer.quarantine.v1",
                "error_code": error_code,
                "source_topic": record.topic,
                "source_partition": record.partition,
                "source_offset": record.offset,
                "source_key_base64": (
                    base64.b64encode(raw_key).decode("ascii") if raw_key is not None else None
                ),
                "payload_sha256": hashlib.sha256(raw_value).hexdigest(),
                "payload_base64": base64.b64encode(raw_value).decode("ascii"),
            },
            key=source_key,
        )


class KafkaEventWorker:
    """Poll bounded Kafka batches and commit each offset after durable handling."""

    def __init__(
        self,
        consumer: KafkaConsumerAdapter,
        pipeline: EventProcessingPipeline,
        dead_letters: DeadLetterPublisher,
        settings: Settings,
    ) -> None:
        self._consumer = consumer
        self._pipeline = pipeline
        self._dead_letters = dead_letters
        self._settings = settings

    async def run(self, stop: asyncio.Event) -> None:
        await self._consumer.start(_RebalanceLogger())
        logger.info("kafka.worker.ready")
        try:
            while not stop.is_set():
                batches = await self._consumer.poll()
                for topic_partition in sorted(
                    batches, key=lambda item: (item.topic, item.partition)
                ):
                    records = sorted(batches[topic_partition], key=lambda item: item.offset)
                    for record in records:
                        if stop.is_set():
                            return
                        await self._process_record(record)
        finally:
            await self._consumer.close()

    async def _process_record(self, record: ConsumerRecord) -> None:
        try:
            event = deserialize_event(record.value or b"")
        except (EventDeserializationError, ValidationError) as exc:
            error_code = self._failure_code(exc)
            await self._dead_letters.quarantine(record, error_code)
            logger.warning(
                "kafka.consumer.quarantined",
                extra={
                    "topic": record.topic,
                    "partition": record.partition,
                    "offset": record.offset,
                    "error_code": error_code,
                },
            )
            await self._commit(record)
            return

        source = EventSource(record.topic, record.partition, record.offset)
        try:
            outcome = await self._pipeline.process(event, source)
        except EventHandlerFailure as exc:
            await self._dead_letters.quarantine(record, self._failure_code(exc))
            logger.warning(
                "kafka.consumer.handler_quarantined",
                extra={
                    "event_id": str(event.event_id),
                    "topic": record.topic,
                    "partition": record.partition,
                    "offset": record.offset,
                    "error_type": type(exc).__name__,
                },
            )
            await self._commit(record)
            return

        logger.info(
            "kafka.consumer.event_handled",
            extra={
                "event_id": str(event.event_id),
                "event_type": event.event_type,
                "outcome": outcome,
                "topic": record.topic,
                "partition": record.partition,
                "offset": record.offset,
            },
        )
        await self._commit(record)

    async def _commit(self, record: ConsumerRecord) -> None:
        try:
            await self._consumer.commit_record(record)
        except CommitFailedError:
            logger.warning(
                "kafka.consumer.offset_commit_failed_after_rebalance",
                extra={"topic": record.topic, "partition": record.partition},
            )
            raise

    @staticmethod
    def _failure_code(error: Exception) -> str:
        if isinstance(error, UnknownEventTypeError):
            return "unknown_event_type"
        if isinstance(error, UnsupportedEventVersionError):
            return "unsupported_event_version"
        if isinstance(error, ValidationError):
            return "invalid_event_schema"
        if isinstance(error, EventDeserializationError):
            message = str(error)
            if message == "event must be valid JSON":
                return "invalid_json"
            return "invalid_event_envelope"
        if isinstance(error, EventIdentityCollision):
            return "event_identity_collision"
        if isinstance(error, EventHandlerFailure):
            return "handler_failure"
        return "permanent_event_failure"


class RecordOnlyHandler:
    """Explicit bootstrap handler that validates and records without domain work."""

    async def handle(self, session: AsyncSession, event: KnowledgeHubEvent) -> None:
        del session
        logger.info(
            "kafka.consumer.observed_without_domain_processing",
            extra={"event_id": str(event.event_id), "event_type": event.event_type},
        )


def handlers_for_contract_observer() -> dict[str, EventHandler]:
    """Build an explicit record-only registry for all currently known contracts."""
    handler = RecordOnlyHandler()
    return {
        "document.uploaded": handler,
        "document.processing.requested": handler,
        "document.extraction.completed": handler,
        "document.chunking.completed": handler,
        "document.embedding.requested": handler,
        "document.processing.failed": handler,
    }


__all__ = [
    "EventHandlerFailure",
    "EventProcessingPipeline",
    "EventSource",
    "KafkaEventWorker",
    "KafkaDeadLetterPublisher",
    "ProcessingOutcome",
    "handlers_for_contract_observer",
]
