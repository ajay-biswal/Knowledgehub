"""Immutable uploaded-file version metadata for a logical document."""

import re
from datetime import datetime
from typing import TYPE_CHECKING
from uuid import UUID

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship, validates

from knowledgehub.infrastructure.database import Base
from knowledgehub.models.base import TimestampMixin, UUIDPrimaryKeyMixin

if TYPE_CHECKING:
    from knowledgehub.models.document import Document
    from knowledgehub.models.user import User


class DocumentVersion(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """One immutable upload record; processing state may advance over time."""

    __tablename__ = "document_versions"
    __table_args__ = (
        UniqueConstraint(
            "document_id", "version_number", name="uq_document_versions_document_version"
        ),
        UniqueConstraint("id", "organization_id", name="uq_document_versions_id_organization"),
        UniqueConstraint("storage_key", name="uq_document_versions_storage_key"),
        CheckConstraint("version_number > 0", name="version_number_positive"),
        CheckConstraint("size_bytes > 0", name="size_bytes_positive"),
        CheckConstraint("length(trim(original_filename)) > 0", name="filename_not_empty"),
        CheckConstraint("length(trim(storage_key)) > 0", name="storage_key_not_empty"),
        CheckConstraint("length(trim(media_type)) > 0", name="media_type_not_empty"),
        CheckConstraint(
            "status IN ('uploaded', 'pending', 'processing', 'completed', 'failed')",
            name="status_allowed",
        ),
        CheckConstraint(
            "checksum_sha256 ~ '^[0-9a-fA-F]{64}$'", name="checksum_sha256_format"
        ).ddl_if(dialect="postgresql"),
        ForeignKeyConstraint(
            ["document_id", "organization_id"],
            ["documents.id", "documents.organization_id"],
            name="fk_document_versions_document_organization",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["organization_id", "uploaded_by_user_id"],
            ["organization_members.organization_id", "organization_members.user_id"],
            name="fk_document_versions_uploader_organization_member",
            ondelete="RESTRICT",
        ),
        Index("ix_document_versions_organization_id", "organization_id"),
        Index("ix_document_versions_status_created_at", "status", "created_at"),
    )

    organization_id: Mapped[UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False
    )
    document_id: Mapped[UUID] = mapped_column(nullable=False)
    uploaded_by_user_id: Mapped[UUID] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    version_number: Mapped[int] = mapped_column(Integer, nullable=False)
    original_filename: Mapped[str] = mapped_column(String(1024), nullable=False)
    storage_key: Mapped[str] = mapped_column(String(512), nullable=False)
    media_type: Mapped[str] = mapped_column(String(255), nullable=False)
    size_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)
    checksum_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    failure_reason: Mapped[str | None] = mapped_column(Text)
    processed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    document: Mapped["Document"] = relationship(
        back_populates="versions",
        foreign_keys=[document_id, organization_id],
    )
    uploaded_by: Mapped["User"] = relationship(foreign_keys=[uploaded_by_user_id])

    @validates("checksum_sha256")
    def validate_checksum(self, _key: str, value: str) -> str:
        """Reject values that are not exactly 32 bytes represented as SHA-256 hex."""
        if not re.fullmatch(r"[0-9a-fA-F]{64}", value):
            raise ValueError("checksum_sha256 must be a 64-character hexadecimal SHA-256 digest")
        return value
