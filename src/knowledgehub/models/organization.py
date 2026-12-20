"""Organization tenant and its workspaces and memberships."""

from typing import TYPE_CHECKING

from sqlalchemy import String, UniqueConstraint, true
from sqlalchemy.orm import Mapped, mapped_column, relationship

from knowledgehub.infrastructure.database import Base
from knowledgehub.models.base import TimestampMixin, UUIDPrimaryKeyMixin

if TYPE_CHECKING:
    from knowledgehub.models.organization_member import OrganizationMember
    from knowledgehub.models.workspace import Workspace


class Organization(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Top-level tenant boundary."""

    __tablename__ = "organizations"
    __table_args__ = (UniqueConstraint("slug", name="uq_organizations_slug"),)

    name: Mapped[str] = mapped_column(String(160), nullable=False)
    slug: Mapped[str] = mapped_column(String(100), nullable=False)
    is_active: Mapped[bool] = mapped_column(nullable=False, default=True, server_default=true())

    memberships: Mapped[list["OrganizationMember"]] = relationship(
        back_populates="organization",
        passive_deletes="all",
    )
    workspaces: Mapped[list["Workspace"]] = relationship(
        back_populates="organization",
        passive_deletes="all",
    )
