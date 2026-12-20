"""Global user identity, independent of any one organization."""

from typing import TYPE_CHECKING

from sqlalchemy import String, UniqueConstraint, true
from sqlalchemy.orm import Mapped, mapped_column, relationship

from knowledgehub.infrastructure.database import Base
from knowledgehub.models.base import TimestampMixin, UUIDPrimaryKeyMixin

if TYPE_CHECKING:
    from knowledgehub.models.organization_member import OrganizationMember
    from knowledgehub.models.refresh_token import RefreshToken
    from knowledgehub.models.workspace_member import WorkspaceMember


class User(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Global user identity; credentials are intentionally out of scope."""

    __tablename__ = "users"
    __table_args__ = (UniqueConstraint("email", name="uq_users_email"),)

    email: Mapped[str] = mapped_column(String(320), nullable=False)
    display_name: Mapped[str] = mapped_column(String(160), nullable=False)
    password_hash: Mapped[str | None] = mapped_column(String(255), nullable=True)
    is_active: Mapped[bool] = mapped_column(nullable=False, default=True, server_default=true())

    organization_memberships: Mapped[list["OrganizationMember"]] = relationship(
        back_populates="user",
        foreign_keys="OrganizationMember.user_id",
        passive_deletes="all",
    )
    workspace_memberships: Mapped[list["WorkspaceMember"]] = relationship(
        back_populates="user",
        foreign_keys="WorkspaceMember.user_id",
        passive_deletes="all",
    )
    refresh_tokens: Mapped[list["RefreshToken"]] = relationship(
        back_populates="user",
        passive_deletes="all",
    )
