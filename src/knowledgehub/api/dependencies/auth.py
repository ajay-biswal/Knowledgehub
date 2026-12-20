"""Authentication and tenant-membership FastAPI dependencies."""

# FastAPI uses Depends() declarations as route metadata.
# ruff: noqa: B008

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from knowledgehub.api.dependencies.database import get_db_session
from knowledgehub.core.config import Settings, get_settings
from knowledgehub.core.security import (
    AuthenticationConfigurationError,
    decode_access_token,
    signing_key,
)
from knowledgehub.models import (
    Document,
    Organization,
    OrganizationMember,
    User,
    Workspace,
    WorkspaceMember,
)
from knowledgehub.services.permissions import (
    OrganizationPermission,
    WorkspacePermission,
    has_organization_permission,
    has_workspace_permission,
)

bearer_scheme = HTTPBearer(auto_error=False)


async def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    settings: Settings = Depends(get_settings),
    session: AsyncSession = Depends(get_db_session),
) -> User:
    """Validate an access JWT, then load the active user from PostgreSQL."""
    try:
        signing_key(settings)
    except AuthenticationConfigurationError:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="authentication_not_configured",
        ) from None
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="not_authenticated",
            headers={"WWW-Authenticate": "Bearer"},
        )
    user_id = decode_access_token(credentials.credentials, settings)
    if user_id is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="invalid_access_token",
            headers={"WWW-Authenticate": "Bearer"},
        )
    result = await session.execute(select(User).where(User.id == user_id, User.is_active.is_(True)))
    user = result.scalar_one_or_none()
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="invalid_access_token",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return user


async def get_organization_membership(
    organization_id: UUID,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> OrganizationMember:
    result = await session.execute(
        select(OrganizationMember)
        .join(Organization)
        .where(
            OrganizationMember.organization_id == organization_id,
            OrganizationMember.user_id == user.id,
            Organization.is_active.is_(True),
        )
    )
    membership = result.scalar_one_or_none()
    if membership is None:
        raise HTTPException(status_code=404, detail="organization_not_found")
    return membership


def require_organization_permission(
    permission: OrganizationPermission,
) -> Callable[..., Any]:
    async def check_permission(
        membership: OrganizationMember = Depends(get_organization_membership),
    ) -> OrganizationMember:
        if not has_organization_permission(membership.role, permission):
            raise HTTPException(status_code=403, detail="insufficient_organization_role")
        return membership

    return check_permission


@dataclass(frozen=True)
class WorkspaceAccess:
    workspace: Workspace
    organization_membership: OrganizationMember
    workspace_membership: WorkspaceMember | None


async def get_workspace_access(
    workspace_id: UUID,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> WorkspaceAccess:
    result = await session.execute(
        select(Workspace)
        .join(Organization)
        .where(Workspace.id == workspace_id, Organization.is_active.is_(True))
    )
    workspace = result.scalar_one_or_none()
    if workspace is None:
        raise HTTPException(status_code=404, detail="workspace_not_found")

    organization_result = await session.execute(
        select(OrganizationMember).where(
            OrganizationMember.organization_id == workspace.organization_id,
            OrganizationMember.user_id == user.id,
        )
    )
    organization_membership = organization_result.scalar_one_or_none()
    if organization_membership is None:
        raise HTTPException(status_code=404, detail="workspace_not_found")

    workspace_result = await session.execute(
        select(WorkspaceMember).where(
            WorkspaceMember.workspace_id == workspace.id,
            WorkspaceMember.organization_id == workspace.organization_id,
            WorkspaceMember.user_id == user.id,
        )
    )
    workspace_membership = workspace_result.scalar_one_or_none()
    return WorkspaceAccess(workspace, organization_membership, workspace_membership)


def _effective_workspace_role(access: WorkspaceAccess) -> str | None:
    """Organization owners/admins retain administrative access to their workspaces."""
    if access.workspace_membership is not None:
        return access.workspace_membership.role
    if access.organization_membership.role in {"owner", "admin"}:
        return "admin"
    return None


def require_workspace_permission(permission: WorkspacePermission) -> Callable[..., Any]:
    async def check_permission(
        access: WorkspaceAccess = Depends(get_workspace_access),
    ) -> WorkspaceAccess:
        role = _effective_workspace_role(access)
        if role is None or not has_workspace_permission(role, permission):
            raise HTTPException(status_code=403, detail="insufficient_workspace_role")
        return access

    return check_permission


async def get_document_workspace_access(
    document_id: UUID,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> WorkspaceAccess:
    """Resolve a document only through a workspace and active tenant the caller can access."""
    document = await session.scalar(
        select(Document)
        .join(Workspace, Document.workspace_id == Workspace.id)
        .join(Organization, Document.organization_id == Organization.id)
        .where(Document.id == document_id, Organization.is_active.is_(True))
    )
    if document is None:
        raise HTTPException(status_code=404, detail="document_not_found")
    org_member = await session.scalar(
        select(OrganizationMember).where(
            OrganizationMember.organization_id == document.organization_id,
            OrganizationMember.user_id == user.id,
        )
    )
    if org_member is None:
        raise HTTPException(status_code=404, detail="document_not_found")
    workspace = await session.scalar(select(Workspace).where(Workspace.id == document.workspace_id))
    if workspace is None:
        raise HTTPException(status_code=404, detail="document_not_found")
    workspace_member = await session.scalar(
        select(WorkspaceMember).where(
            WorkspaceMember.workspace_id == workspace.id,
            WorkspaceMember.organization_id == document.organization_id,
            WorkspaceMember.user_id == user.id,
        )
    )
    return WorkspaceAccess(workspace, org_member, workspace_member)


def require_document_workspace_permission(
    permission: WorkspacePermission,
) -> Callable[..., Any]:
    async def check_permission(
        access: WorkspaceAccess = Depends(get_document_workspace_access),
    ) -> WorkspaceAccess:
        role = _effective_workspace_role(access)
        if role is None or not has_workspace_permission(role, permission):
            # Hide document existence from users outside its workspace.
            if role is None:
                raise HTTPException(status_code=404, detail="document_not_found")
            raise HTTPException(status_code=403, detail="insufficient_workspace_role")
        return access

    return check_permission
