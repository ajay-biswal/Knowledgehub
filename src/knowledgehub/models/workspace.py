"""Organization-owned workspace."""

from typing import TYPE_CHECKING
from uuid import UUID

from sqlalchemy import ForeignKey, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from knowledgehub.infrastructure.database import Base
from knowledgehub.models.base import TimestampMixin, UUIDPrimaryKeyMixin

if TYPE_CHECKING:
    from knowledgehub.models.document import Document
    from knowledgehub.models.organization import Organization
    from knowledgehub.models.workspace_member import WorkspaceMember


class Workspace(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """A workspace belongs to exactly one organization."""

    __tablename__ = "workspaces"
    __table_args__ = (
        UniqueConstraint("organization_id", "slug", name="uq_workspaces_organization_slug"),
        UniqueConstraint("id", "organization_id", name="uq_workspaces_id_organization"),
    )

    organization_id: Mapped[UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    slug: Mapped[str] = mapped_column(String(100), nullable=False)

    organization: Mapped["Organization"] = relationship(back_populates="workspaces")
    memberships: Mapped[list["WorkspaceMember"]] = relationship(
        back_populates="workspace",
        foreign_keys="[WorkspaceMember.workspace_id, WorkspaceMember.organization_id]",
        passive_deletes="all",
    )
    documents: Mapped[list["Document"]] = relationship(
        back_populates="workspace",
        foreign_keys="[Document.workspace_id, Document.organization_id]",
        passive_deletes="all",
    )
