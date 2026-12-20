"""PostgreSQL row-lock integration tests; SQLite is intentionally not used here."""

import asyncio
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from knowledgehub.api.v1.endpoints.organizations import remove_member, update_member
from knowledgehub.core.config import Settings
from knowledgehub.models import (
    Organization,
    OrganizationMember,
    RefreshToken,
    User,
)
from knowledgehub.schemas.organizations import OrganizationMemberUpdate
from knowledgehub.services import auth as auth_service
from knowledgehub.services.auth import hash_refresh_token, rotate_refresh_token

pytestmark = pytest.mark.postgres
SETTINGS = Settings(
    _env_file=None,
    jwt_signing_key="postgres-concurrency-signing-key-at-least-32-bytes",
)


async def _create_refresh_fixture(
    factory: async_sessionmaker[AsyncSession],
) -> tuple[str, User, RefreshToken]:
    raw = f"refresh-{uuid4().hex}"
    user = User(email=f"{uuid4().hex}@example.com", display_name="Refresh User", is_active=True)
    row = RefreshToken(
        user_id=uuid4(),
        family_id=uuid4(),
        token_hash=hash_refresh_token(raw),
        expires_at=datetime.now(UTC) + timedelta(days=1),
    )
    async with factory() as session:
        session.add(user)
        await session.flush()
        row.user_id = user.id
        session.add(row)
        await session.commit()
    return raw, user, row


async def test_concurrent_refresh_serializes_and_reuse_revokes_family(
    pg_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    raw, user, initial = await _create_refresh_fixture(pg_session_factory)
    start_together = asyncio.Barrier(2)

    async def rotate_once():
        async with pg_session_factory() as session:
            await start_together.wait()
            return await rotate_refresh_token(session, raw, SETTINGS)

    results = await asyncio.gather(rotate_once(), rotate_once())
    assert sum(result.tokens is not None for result in results) == 1
    assert sum(result.failure == "reuse" for result in results) == 1

    async with pg_session_factory() as session:
        family = list(
            (
                await session.scalars(
                    select(RefreshToken).where(RefreshToken.family_id == initial.family_id)
                )
            ).all()
        )
        assert len(family) == 2
        assert all(token.revoked_at is not None for token in family)
        original_row = next(token for token in family if token.id == initial.id)
        assert original_row.replaced_by_id is not None
        assert next(token for token in family if token.id == original_row.replaced_by_id)


async def test_rotation_rolls_back_both_rows_if_original_update_fails(
    pg_session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    raw, _user, initial = await _create_refresh_fixture(pg_session_factory)
    async with pg_session_factory() as session:
        original_flush = session.flush
        flush_count = 0

        async def fail_on_original_update(objects=None) -> None:
            nonlocal flush_count
            flush_count += 1
            if flush_count == 2:
                raise RuntimeError("injected update failure")
            await original_flush(objects)

        monkeypatch.setattr(session, "flush", fail_on_original_update)
        with pytest.raises(RuntimeError, match="injected update failure"):
            await auth_service.rotate_refresh_token(session, raw, SETTINGS)

    async with pg_session_factory() as session:
        rows = list(
            (
                await session.scalars(
                    select(RefreshToken).where(RefreshToken.family_id == initial.family_id)
                )
            ).all()
        )
        assert len(rows) == 1
        assert rows[0].id == initial.id
        assert rows[0].revoked_at is None
        assert rows[0].replaced_by_id is None


async def _create_owners(
    factory: async_sessionmaker[AsyncSession], count: int
) -> tuple[Organization, list[User], list[OrganizationMember]]:
    org = Organization(name="Owner Concurrency", slug=f"owners-{uuid4().hex}")
    users = [
        User(email=f"{uuid4().hex}@example.com", display_name=f"Owner {index}", is_active=True)
        for index in range(count)
    ]
    async with factory() as session:
        session.add(org)
        session.add_all(users)
        await session.flush()
        memberships = [
            OrganizationMember(organization_id=org.id, user_id=user.id, role="owner")
            for user in users
        ]
        session.add_all(memberships)
        await session.commit()
        return org, users, memberships


async def test_last_owner_cannot_be_removed_or_demoted(
    pg_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    org, users, memberships = await _create_owners(pg_session_factory, 1)
    async with pg_session_factory() as session:
        with pytest.raises(HTTPException) as demote:
            await update_member(
                org.id,
                users[0].id,
                OrganizationMemberUpdate(role="member"),
                memberships[0],
                session,
            )
        assert demote.value.status_code == 409
        with pytest.raises(HTTPException) as remove:
            await remove_member(org.id, users[0].id, memberships[0], session)
        assert remove.value.status_code == 409


async def test_multiple_owners_and_concurrent_demotion_keep_one_owner(
    pg_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    org, users, memberships = await _create_owners(pg_session_factory, 2)
    start_together = asyncio.Barrier(2)

    async def demote(target_index: int, requester_index: int) -> int:
        async with pg_session_factory() as session:
            await start_together.wait()
            try:
                await update_member(
                    org.id,
                    users[target_index].id,
                    OrganizationMemberUpdate(role="member"),
                    memberships[requester_index],
                    session,
                )
            except HTTPException as exc:
                return exc.status_code
            return 200

    results = await asyncio.gather(demote(1, 0), demote(0, 1))
    assert sorted(results) == [200, 409]
    async with pg_session_factory() as session:
        owner_count = await session.scalar(
            select(func.count())
            .select_from(OrganizationMember)
            .where(OrganizationMember.organization_id == org.id, OrganizationMember.role == "owner")
        )
        assert owner_count == 1


async def test_owner_can_be_removed_when_another_owner_remains(
    pg_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    org, users, memberships = await _create_owners(pg_session_factory, 2)
    async with pg_session_factory() as session:
        await remove_member(org.id, users[1].id, memberships[0], session)
    async with pg_session_factory() as session:
        remaining = await session.scalar(
            select(func.count())
            .select_from(OrganizationMember)
            .where(OrganizationMember.organization_id == org.id, OrganizationMember.role == "owner")
        )
        assert remaining == 1
