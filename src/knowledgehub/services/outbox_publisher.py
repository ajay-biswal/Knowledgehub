"""Lease-based asynchronous publisher for PostgreSQL outbox events."""

from __future__ import annotations

import asyncio
import json
import logging
import random
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Protocol
from uuid import UUID, uuid4

from sqlalchemy import or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from knowledgehub.core.config import Settings
from knowledgehub.events.contracts import KnowledgeHubEvent, deserialize_event
from knowledgehub.infrastructure.kafka import KafkaDeliveryReceipt, KafkaProducer
from knowledgehub.models import OutboxEvent

logger = logging.getLogger(__name__)


class EventProducer(Protocol):
    async def send_event(self, event: KnowledgeHubEvent) -> KafkaDeliveryReceipt: ...


@dataclass(frozen=True, slots=True)
class ClaimedOutboxEvent:
    id: UUID
    event_id: UUID
    event_type: str
    event_version: int
    aggregate_id: UUID
    partition_key: str
    payload: dict[str, object]


class OutboxPublisher:
    """Claims short database leases, publishes outside locks, then records outcome."""

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        producer: KafkaProducer | EventProducer,
        settings: Settings,
        *,
        publisher_id: str | None = None,
    ) -> None:
        self._sessions = session_factory
        self._producer = producer
        self._settings = settings
        self._publisher_id = publisher_id or str(uuid4())

    async def claim_batch(self) -> list[ClaimedOutboxEvent]:
        """Claim due work in a short SKIP LOCKED transaction and release DB locks."""
        now = datetime.now(UTC)
        lease_until = now + timedelta(seconds=self._settings.outbox_lease_seconds)
        async with self._sessions() as session, session.begin():
            await session.execute(
                update(OutboxEvent)
                .where(
                    OutboxEvent.status == "processing",
                    OutboxEvent.locked_until <= now,
                    OutboxEvent.attempts >= self._settings.outbox_max_attempts,
                )
                .values(
                    status="failed",
                    locked_until=None,
                    locked_by=None,
                    last_error="lease expired after maximum attempts",
                )
            )
            due = or_(
                (OutboxEvent.status == "pending") & (OutboxEvent.next_attempt_at <= now),
                (OutboxEvent.status == "processing") & (OutboxEvent.locked_until <= now),
            )
            rows = list(
                await session.scalars(
                    select(OutboxEvent)
                    .where(due, OutboxEvent.attempts < self._settings.outbox_max_attempts)
                    .order_by(OutboxEvent.created_at, OutboxEvent.id)
                    .limit(self._settings.outbox_batch_size)
                    .with_for_update(skip_locked=True)
                )
            )
            claimed: list[ClaimedOutboxEvent] = []
            for row in rows:
                row.status = "processing"
                row.attempts += 1
                row.locked_until = lease_until
                row.locked_by = self._publisher_id
                claimed.append(
                    ClaimedOutboxEvent(
                        row.id,
                        row.event_id,
                        row.event_type,
                        row.event_version,
                        row.aggregate_id,
                        row.partition_key,
                        row.payload,
                    )
                )
        return claimed

    async def run_once(self) -> int:
        """Publish one bounded batch; return the number of claimed events."""
        claimed = await self.claim_batch()
        for item in claimed:
            try:
                event = deserialize_event(json.dumps(item.payload, separators=(",", ":")))
                if (
                    event.event_id != item.event_id
                    or event.event_type != item.event_type
                    or event.event_version != item.event_version
                    or event.aggregate_id != item.aggregate_id
                    or str(event.payload.document_id) != item.partition_key
                ):
                    raise ValueError("outbox metadata does not match its event envelope")
                await self._producer.send_event(event)
            except Exception as exc:
                await self._record_failure(item.id, type(exc).__name__)
                logger.warning(
                    "outbox.publish.failed",
                    extra={"event_id": str(item.event_id), "error_type": type(exc).__name__},
                )
            else:
                # Deliberately separate from Kafka send: DB failure here leaves an
                # expiring lease and can cause a duplicate after recovery.
                await self._mark_published(item.id)
        return len(claimed)

    async def run(self, stop: asyncio.Event) -> None:
        """Poll until asked to stop; cancellation leaves leased rows recoverable."""
        while not stop.is_set():
            try:
                count = await self.run_once()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                original_error = getattr(exc, "orig", None)
                sqlstate = getattr(original_error, "sqlstate", None)
                logger.exception(
                    "outbox.poll.failed",
                    extra={
                        "error_type": type(exc).__name__,
                        "sqlstate": sqlstate if isinstance(sqlstate, str) else None,
                    },
                )
                count = 0
            if count:
                continue
            try:
                await asyncio.wait_for(
                    stop.wait(), timeout=self._settings.outbox_poll_interval_seconds
                )
            except TimeoutError:
                pass

    async def _mark_published(self, event_id: UUID) -> None:
        async with self._sessions() as session, session.begin():
            result = await session.execute(
                update(OutboxEvent)
                .where(
                    OutboxEvent.id == event_id,
                    OutboxEvent.status == "processing",
                    OutboxEvent.locked_by == self._publisher_id,
                )
                .values(
                    status="published",
                    published_at=datetime.now(UTC),
                    locked_until=None,
                    locked_by=None,
                    last_error=None,
                )
                .returning(OutboxEvent.id)
            )
            if result.scalar_one_or_none() is None:
                raise RuntimeError("outbox lease was lost before publication could be recorded")

    async def _record_failure(self, event_id: UUID, error_type: str) -> None:
        async with self._sessions() as session, session.begin():
            row = await session.scalar(
                select(OutboxEvent)
                .where(
                    OutboxEvent.id == event_id,
                    OutboxEvent.status == "processing",
                    OutboxEvent.locked_by == self._publisher_id,
                )
                .with_for_update()
            )
            if row is None:
                return
            attempts_exhausted = row.attempts >= self._settings.outbox_max_attempts
            delay = min(
                self._settings.outbox_retry_max_seconds,
                self._settings.outbox_retry_base_seconds * (2 ** (row.attempts - 1)),
            )
            jitter = delay * self._settings.outbox_retry_jitter_ratio
            retry_delay = min(
                self._settings.outbox_retry_max_seconds,
                random.uniform(max(0.0, delay - jitter), delay + jitter),
            )
            row.status = "failed" if attempts_exhausted else "pending"
            row.next_attempt_at = datetime.now(UTC) + timedelta(seconds=retry_delay)
            row.locked_until = None
            row.locked_by = None
            row.last_error = error_type[:512]


__all__ = ["OutboxPublisher"]
