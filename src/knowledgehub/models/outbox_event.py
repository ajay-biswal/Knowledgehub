"""Durable events awaiting Kafka publication."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from knowledgehub.infrastructure.database import Base
from knowledgehub.models.base import UUIDPrimaryKeyMixin

OutboxStatus = Literal["pending", "processing", "published", "failed"]


class OutboxEvent(UUIDPrimaryKeyMixin, Base):
    """An immutable event envelope plus mutable delivery bookkeeping."""

    __tablename__ = "outbox_events"
    __table_args__ = (
        UniqueConstraint("event_id", name="uq_outbox_events_event_id"),
        CheckConstraint("event_version > 0", name="event_version_positive"),
        CheckConstraint("attempts >= 0", name="attempts_nonnegative"),
        CheckConstraint(
            "status IN ('pending', 'processing', 'published', 'failed')",
            name="status_allowed",
        ),
        CheckConstraint(
            "(status = 'processing') = (locked_until IS NOT NULL AND locked_by IS NOT NULL)",
            name="processing_requires_lease",
        ),
        CheckConstraint(
            "(status = 'published') = (published_at IS NOT NULL)",
            name="published_requires_timestamp",
        ),
        Index("ix_outbox_events_claim", "status", "next_attempt_at", "created_at"),
        Index("ix_outbox_events_expired_lease", "locked_until", "created_at"),
        Index("ix_outbox_events_aggregate_created", "aggregate_id", "created_at"),
    )

    event_id: Mapped[UUID] = mapped_column(nullable=False)
    event_type: Mapped[str] = mapped_column(String(128), nullable=False)
    event_version: Mapped[int] = mapped_column(Integer, nullable=False)
    aggregate_id: Mapped[UUID] = mapped_column(nullable=False)
    partition_key: Mapped[str] = mapped_column(String(128), nullable=False)
    payload: Mapped[dict[str, object]] = mapped_column(JSONB, nullable=False)
    status: Mapped[OutboxStatus] = mapped_column(
        String(16), nullable=False, default="pending", server_default="pending"
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    next_attempt_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    locked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    locked_by: Mapped[str | None] = mapped_column(String(128))
    last_error: Mapped[str | None] = mapped_column(Text)


__all__ = ["OutboxEvent", "OutboxStatus"]
