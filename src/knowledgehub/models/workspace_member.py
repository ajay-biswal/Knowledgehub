"""User membership and role within an organization-bound workspace."""

from typing import TYPE_CHECKING
from uuid import UUID

from sqlalchemy import (
    CheckConstraint,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    String,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from knowledgehub.infrastructure.database import Base
from knowledgehub.models.base import TimestampMixin, UUIDPrimaryKeyMixin

if TYPE_CHECKING:
    from knowledgehub.models.organization_member import OrganizationMember
    from knowledgehub.models.user import User
    from knowledgehub.models.workspace import Workspace


class WorkspaceMember(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Workspace-scoped role; organization_id enforces tenant consistency."""

    __tablename__ = "workspace_members"
    __table_args__ = (
        UniqueConstraint("workspace_id", "user_id", name="uq_workspace_members_workspace_user"),
        CheckConstraint("role IN ('admin', 'editor', 'viewer')", name="role_allowed"),
        ForeignKeyConstraint(
            ["workspace_id", "organization_id"],
            ["workspaces.id", "workspaces.organization_id"],
            name="fk_workspace_members_workspace_organization",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["organization_id", "user_id"],
            ["organization_members.organization_id", "organization_members.user_id"],
            name="fk_workspace_members_organization_member",
            ondelete="RESTRICT",
        ),
        Index("ix_workspace_members_user_id", "user_id"),
        Index("ix_workspace_members_organization_id", "organization_id"),
    )

    workspace_id: Mapped[UUID] = mapped_column(nullable=False)
    organization_id: Mapped[UUID] = mapped_column(nullable=False)
    user_id: Mapped[UUID] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    role: Mapped[str] = mapped_column(String(16), nullable=False)

    workspace: Mapped["Workspace"] = relationship(
        back_populates="memberships",
        foreign_keys=[workspace_id, organization_id],
    )
    user: Mapped["User"] = relationship(
        back_populates="workspace_memberships",
        foreign_keys=[user_id],
    )
    organization_membership: Mapped["OrganizationMember"] = relationship(
        back_populates="workspace_memberships",
        foreign_keys="[WorkspaceMember.organization_id, WorkspaceMember.user_id]",
        viewonly=True,
    )
