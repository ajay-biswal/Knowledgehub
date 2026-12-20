"""Workspace and workspace membership endpoints."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from knowledgehub.api.dependencies.auth import (
    WorkspaceAccess,
    get_organization_membership,
    get_workspace_access,
    require_organization_permission,
    require_workspace_permission,
)
from knowledgehub.api.dependencies.database import get_db_session
from knowledgehub.models import OrganizationMember, User, Workspace, WorkspaceMember
from knowledgehub.schemas.workspaces import (
    WorkspaceCreate,
    WorkspaceMemberCreate,
    WorkspaceMemberResponse,
    WorkspaceResponse,
)
from knowledgehub.services.permissions import (
    OrganizationPermission,
    WorkspacePermission,
    may_manage_workspace_members,
)
from knowledgehub.services.transactions import commit_on_success

router = APIRouter()


@router.post("/organizations/{organization_id}", response_model=WorkspaceResponse, status_code=201)
async def create_workspace(
    organization_id: UUID,
    body: WorkspaceCreate,
    membership: Annotated[
        OrganizationMember,
        Depends(require_organization_permission(OrganizationPermission.CREATE_WORKSPACE)),
    ],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> Workspace:
    workspace = Workspace(organization_id=organization_id, name=body.name, slug=body.slug)
    session.add(workspace)
    try:
        await session.flush()
        session.add(
            WorkspaceMember(
                workspace_id=workspace.id,
                organization_id=organization_id,
                user_id=membership.user_id,
                role="admin",
            )
        )
        async with commit_on_success(session):
            pass
    except IntegrityError:
        raise HTTPException(409, detail="workspace_slug_unavailable") from None
    return workspace


@router.get("/organizations/{organization_id}", response_model=list[WorkspaceResponse])
async def list_workspaces(
    organization_id: UUID,
    membership: Annotated[OrganizationMember, Depends(get_organization_membership)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> list[Workspace]:
    result = await session.scalars(
        select(Workspace)
        .where(Workspace.organization_id == organization_id)
        .order_by(Workspace.name)
    )
    return list(result.all())


@router.get("/{workspace_id}", response_model=WorkspaceResponse)
async def get_workspace(
    access: Annotated[WorkspaceAccess, Depends(get_workspace_access)],
) -> Workspace:
    return access.workspace


@router.get("/{workspace_id}/members", response_model=list[WorkspaceMemberResponse])
async def list_members(
    access: Annotated[
        WorkspaceAccess, Depends(require_workspace_permission(WorkspacePermission.READ))
    ],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> list[WorkspaceMember]:
    result = await session.scalars(
        select(WorkspaceMember)
        .where(WorkspaceMember.workspace_id == access.workspace.id)
        .order_by(WorkspaceMember.created_at)
    )
    return list(result.all())


@router.post("/{workspace_id}/members", response_model=WorkspaceMemberResponse, status_code=201)
async def add_member(
    workspace_id: UUID,
    body: WorkspaceMemberCreate,
    access: Annotated[WorkspaceAccess, Depends(get_workspace_access)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> WorkspaceMember:
    if access.workspace.id != workspace_id or not may_manage_workspace_members(
        access.organization_membership.role,
        access.workspace_membership.role if access.workspace_membership else None,
        body.role,
    ):
        raise HTTPException(403, detail="insufficient_workspace_role")
    org_member = await session.scalar(
        select(OrganizationMember).where(
            OrganizationMember.organization_id == access.workspace.organization_id,
            OrganizationMember.user_id == body.user_id,
        )
    )
    target = await session.scalar(
        select(User).where(User.id == body.user_id, User.is_active.is_(True))
    )
    if org_member is None or target is None:
        raise HTTPException(404, detail="organization_member_not_found")
    member = WorkspaceMember(
        workspace_id=access.workspace.id,
        organization_id=access.workspace.organization_id,
        user_id=body.user_id,
        role=body.role,
    )
    session.add(member)
    try:
        async with commit_on_success(session):
            pass
    except IntegrityError:
        raise HTTPException(409, detail="workspace_membership_exists") from None
    return member
