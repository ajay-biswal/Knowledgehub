"""Persisted normalized text chunks for one immutable document version."""

from uuid import UUID

from sqlalchemy import CheckConstraint, ForeignKey, ForeignKeyConstraint, Index, Integer, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from knowledgehub.infrastructure.database import Base
from knowledgehub.models.base import UUIDPrimaryKeyMixin, TimestampMixin


class DocumentChunk(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """A deterministic chunk derived from a single uploaded document version."""

    __tablename__ = "document_chunks"
    __table_args__ = (
        UniqueConstraint(
            "document_version_id", "chunk_index", name="uq_document_chunks_version_index"
        ),
        CheckConstraint("chunk_index >= 0", name="chunk_index_nonnegative"),
        CheckConstraint("start_char >= 0", name="start_char_nonnegative"),
        CheckConstraint("end_char > start_char", name="end_char_after_start"),
        CheckConstraint("word_count > 0", name="word_count_positive"),
        ForeignKeyConstraint(
            ["document_version_id", "organization_id"],
            ["document_versions.id", "document_versions.organization_id"],
            name="fk_document_chunks_version_organization",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["document_id", "organization_id"],
            ["documents.id", "documents.organization_id"],
            name="fk_document_chunks_document_organization",
            ondelete="CASCADE",
        ),
        Index("ix_document_chunks_document_version", "document_version_id", "chunk_index"),
        Index("ix_document_chunks_organization_document", "organization_id", "document_id"),
    )

    organization_id: Mapped[UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    document_id: Mapped[UUID] = mapped_column(nullable=False)
    document_version_id: Mapped[UUID] = mapped_column(nullable=False)
    chunk_index: Mapped[int] = mapped_column(Integer, nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    start_char: Mapped[int] = mapped_column(Integer, nullable=False)
    end_char: Mapped[int] = mapped_column(Integer, nullable=False)
    word_count: Mapped[int] = mapped_column(Integer, nullable=False)


__all__ = ["DocumentChunk"]
