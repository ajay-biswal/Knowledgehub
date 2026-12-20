"""User membership and role within an organization."""

from typing import TYPE_CHECKING
from uuid import UUID

from sqlalchemy import CheckConstraint, ForeignKey, Index, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from knowledgehub.infrastructure.database import Base
from knowledgehub.models.base import TimestampMixin, UUIDPrimaryKeyMixin

if TYPE_CHECKING:
    from knowledgehub.models.organization import Organization
    from knowledgehub.models.user import User
    from knowledgehub.models.workspace_member import WorkspaceMember


class OrganizationMember(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """A user's organization-level role."""

    __tablename__ = "organization_members"
    __table_args__ = (
        UniqueConstraint(
            "organization_id", "user_id", name="uq_organization_members_organization_user"
        ),
        CheckConstraint("role IN ('owner', 'admin', 'member')", name="role_allowed"),
        Index("ix_organization_members_user_id", "user_id"),
    )

    organization_id: Mapped["UUID"] = mapped_column(
        ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False
    )
    user_id: Mapped["UUID"] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    role: Mapped[str] = mapped_column(String(16), nullable=False)

    organization: Mapped["Organization"] = relationship(back_populates="memberships")
    user: Mapped["User"] = relationship(back_populates="organization_memberships")
    workspace_memberships: Mapped[list["WorkspaceMember"]] = relationship(
        back_populates="organization_membership",
        foreign_keys="[WorkspaceMember.organization_id, WorkspaceMember.user_id]",
        viewonly=True,
    )
