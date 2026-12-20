"""Logical documents scoped to one workspace and organization."""

from typing import TYPE_CHECKING
from uuid import UUID

from sqlalchemy import (
    CheckConstraint,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from knowledgehub.infrastructure.database import Base
from knowledgehub.models.base import TimestampMixin, UUIDPrimaryKeyMixin

if TYPE_CHECKING:
    from knowledgehub.models.document_version import DocumentVersion
    from knowledgehub.models.user import User
    from knowledgehub.models.workspace import Workspace


class Document(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """A stable logical document identity; uploaded files live in DocumentVersion."""

    __tablename__ = "documents"
    __table_args__ = (
        UniqueConstraint("id", "organization_id", name="uq_documents_id_organization"),
        CheckConstraint("length(trim(title)) > 0", name="title_not_empty"),
        ForeignKeyConstraint(
            ["workspace_id", "organization_id"],
            ["workspaces.id", "workspaces.organization_id"],
            name="fk_documents_workspace_organization",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["organization_id", "created_by_user_id"],
            ["organization_members.organization_id", "organization_members.user_id"],
            name="fk_documents_creator_organization_member",
            ondelete="RESTRICT",
        ),
        Index("ix_documents_organization_id", "organization_id"),
        Index("ix_documents_workspace_id", "workspace_id"),
    )

    organization_id: Mapped[UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False
    )
    workspace_id: Mapped[UUID] = mapped_column(nullable=False)
    created_by_user_id: Mapped[UUID] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)

    workspace: Mapped["Workspace"] = relationship(back_populates="documents")
    created_by: Mapped["User"] = relationship(foreign_keys=[created_by_user_id])
    versions: Mapped[list["DocumentVersion"]] = relationship(
        back_populates="document",
        foreign_keys="[DocumentVersion.document_id, DocumentVersion.organization_id]",
        passive_deletes="all",
    )
