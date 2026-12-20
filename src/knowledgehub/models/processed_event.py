"""PostgreSQL inbox records for per-consumer event idempotency."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import CheckConstraint, DateTime, Index, Integer, String, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from knowledgehub.infrastructure.database import Base
from knowledgehub.models.base import UUIDPrimaryKeyMixin


class ProcessedEvent(UUIDPrimaryKeyMixin, Base):
    """A durable idempotency marker committed with its handler's database work."""

    __tablename__ = "processed_events"
    __table_args__ = (
        UniqueConstraint("consumer_name", "event_id", name="uq_processed_events_consumer_event"),
        CheckConstraint("event_version > 0", name="event_version_positive"),
        CheckConstraint("source_partition >= 0", name="source_partition_nonnegative"),
        CheckConstraint("source_offset >= 0", name="source_offset_nonnegative"),
        Index("ix_processed_events_processed_at", "processed_at"),
    )

    event_id: Mapped[UUID] = mapped_column(nullable=False)
    consumer_name: Mapped[str] = mapped_column(String(255), nullable=False)
    event_type: Mapped[str] = mapped_column(String(128), nullable=False)
    event_version: Mapped[int] = mapped_column(Integer, nullable=False)
    source_topic: Mapped[str] = mapped_column(String(249), nullable=False)
    source_partition: Mapped[int] = mapped_column(Integer, nullable=False)
    source_offset: Mapped[int] = mapped_column(nullable=False)
    processed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


__all__ = ["ProcessedEvent"]
