"""Tenant and organization membership endpoints."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from knowledgehub.api.dependencies.auth import (
    get_current_user,
    get_organization_membership,
    require_organization_permission,
)
from knowledgehub.api.dependencies.database import get_db_session
from knowledgehub.models import Organization, OrganizationMember, User
from knowledgehub.schemas.organizations import (
    OrganizationCreate,
    OrganizationMemberCreate,
    OrganizationMemberResponse,
    OrganizationMemberUpdate,
    OrganizationResponse,
)
from knowledgehub.services.permissions import OrganizationPermission
from knowledgehub.services.transactions import commit_on_success

router = APIRouter()


@router.post("", response_model=OrganizationResponse, status_code=status.HTTP_201_CREATED)
async def create_organization(
    body: OrganizationCreate,
    user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> Organization:
    org = Organization(name=body.name, slug=body.slug)
    session.add(org)
    await session.flush()
    session.add(OrganizationMember(organization_id=org.id, user_id=user.id, role="owner"))
    try:
        async with commit_on_success(session):
            pass
    except IntegrityError:
        raise HTTPException(409, detail="organization_slug_unavailable") from None
    return org


@router.get("", response_model=list[OrganizationResponse])
async def list_organizations(
    user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> list[Organization]:
    result = await session.scalars(
        select(Organization)
        .join(OrganizationMember)
        .where(OrganizationMember.user_id == user.id, Organization.is_active.is_(True))
        .order_by(Organization.name)
    )
    return list(result.all())


@router.get("/{organization_id}", response_model=OrganizationResponse)
async def get_organization(
    organization_id: UUID,
    membership: Annotated[OrganizationMember, Depends(get_organization_membership)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> Organization:
    org = await session.get(Organization, organization_id)
    if org is None or not org.is_active:
        raise HTTPException(404, detail="organization_not_found")
    return org


@router.get("/{organization_id}/members", response_model=list[OrganizationMemberResponse])
async def list_members(
    organization_id: UUID,
    membership: Annotated[OrganizationMember, Depends(get_organization_membership)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> list[OrganizationMember]:
    result = await session.scalars(
        select(OrganizationMember)
        .where(OrganizationMember.organization_id == organization_id)
        .order_by(OrganizationMember.created_at)
    )
    return list(result.all())


@router.post(
    "/{organization_id}/members", response_model=OrganizationMemberResponse, status_code=201
)
async def add_member(
    organization_id: UUID,
    body: OrganizationMemberCreate,
    membership: Annotated[
        OrganizationMember,
        Depends(require_organization_permission(OrganizationPermission.MANAGE_MEMBERS)),
    ],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> OrganizationMember:
    if body.role == "owner" and membership.role != "owner":
        raise HTTPException(403, detail="only_owner_can_assign_owner")
    target = await session.scalar(
        select(User).where(User.id == body.user_id, User.is_active.is_(True))
    )
    if target is None:
        raise HTTPException(404, detail="user_not_found")
    member = OrganizationMember(
        organization_id=organization_id, user_id=body.user_id, role=body.role
    )
    session.add(member)
    try:
        async with commit_on_success(session):
            pass
    except IntegrityError:
        raise HTTPException(409, detail="organization_membership_exists") from None
    return member


@router.patch("/{organization_id}/members/{user_id}", response_model=OrganizationMemberResponse)
async def update_member(
    organization_id: UUID,
    user_id: UUID,
    body: OrganizationMemberUpdate,
    membership: Annotated[
        OrganizationMember,
        Depends(require_organization_permission(OrganizationPermission.MANAGE_MEMBERS)),
    ],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> OrganizationMember:
    org = await session.scalar(
        select(Organization).where(Organization.id == organization_id).with_for_update()
    )
    target = await session.scalar(
        select(OrganizationMember).where(
            OrganizationMember.organization_id == organization_id,
            OrganizationMember.user_id == user_id,
        )
    )
    if org is None or target is None:
        raise HTTPException(404, detail="organization_member_not_found")
    if (target.role == "owner" or body.role == "owner") and membership.role != "owner":
        raise HTTPException(403, detail="only_owner_can_manage_owners")
    if target.role == "owner" and body.role != "owner":
        count = await session.scalar(
            select(func.count())
            .select_from(OrganizationMember)
            .where(
                OrganizationMember.organization_id == organization_id,
                OrganizationMember.role == "owner",
            )
        )
        if (count or 0) <= 1:
            raise HTTPException(409, detail="organization_requires_owner")
    target.role = body.role
    async with commit_on_success(session):
        pass
    return target


@router.delete("/{organization_id}/members/{user_id}", status_code=204)
async def remove_member(
    organization_id: UUID,
    user_id: UUID,
    membership: Annotated[
        OrganizationMember,
        Depends(require_organization_permission(OrganizationPermission.MANAGE_MEMBERS)),
    ],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> None:
    org = await session.scalar(
        select(Organization).where(Organization.id == organization_id).with_for_update()
    )
    target = await session.scalar(
        select(OrganizationMember).where(
            OrganizationMember.organization_id == organization_id,
            OrganizationMember.user_id == user_id,
        )
    )
    if org is None or target is None:
        raise HTTPException(404, detail="organization_member_not_found")
    if target.role == "owner":
        if membership.role != "owner":
            raise HTTPException(403, detail="only_owner_can_manage_owners")
        count = await session.scalar(
            select(func.count())
            .select_from(OrganizationMember)
            .where(
                OrganizationMember.organization_id == organization_id,
                OrganizationMember.role == "owner",
            )
        )
        if (count or 0) <= 1:
            raise HTTPException(409, detail="organization_requires_owner")
    await session.delete(target)
    async with commit_on_success(session):
        pass
