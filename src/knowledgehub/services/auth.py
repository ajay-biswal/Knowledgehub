"""Registration, login, refresh-token rotation, and logout use cases."""

import hashlib
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import structlog
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool

from knowledgehub.core.config import Settings
from knowledgehub.core.security import (
    create_access_token,
    dummy_password_hash,
    hash_password,
    signing_key,
    verify_password,
)
from knowledgehub.models import RefreshToken, User
from knowledgehub.services.transactions import commit_on_success

logger = structlog.get_logger(__name__)
REFRESH_TOKEN_LIFETIME = timedelta(days=30)


@dataclass(frozen=True)
class TokenPair:
    access_token: str
    refresh_token: str


@dataclass(frozen=True)
class RefreshResult:
    tokens: TokenPair | None
    user: User | None = None
    failure: str | None = None


def hash_refresh_token(token: str) -> str:
    """Hash a high-entropy opaque token before database storage or lookup."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _new_refresh_token(user_id: UUID, family_id: UUID | None = None) -> tuple[str, RefreshToken]:
    raw_token = secrets.token_urlsafe(48)
    record = RefreshToken(
        id=uuid4(),
        user_id=user_id,
        family_id=family_id or uuid4(),
        token_hash=hash_refresh_token(raw_token),
        expires_at=datetime.now(UTC) + REFRESH_TOKEN_LIFETIME,
    )
    return raw_token, record


def _new_pair(
    user: User, settings: Settings, family_id: UUID | None = None
) -> tuple[TokenPair, RefreshToken]:
    access_token = create_access_token(user.id, settings)
    refresh_token, record = _new_refresh_token(user.id, family_id)
    return TokenPair(access_token, refresh_token), record


async def register_user(
    session: AsyncSession,
    *,
    email: str,
    display_name: str,
    password: str,
    settings: Settings,
) -> tuple[User, TokenPair]:
    """Create a user and first refresh session atomically."""
    signing_key(settings)
    password_hash = await run_in_threadpool(hash_password, password)
    user = User(
        email=email.strip().lower(),
        display_name=display_name.strip(),
        password_hash=password_hash,
    )
    tokens: TokenPair
    async with commit_on_success(session):
        session.add(user)
        await session.flush()
        tokens, refresh_record = _new_pair(user, settings)
        session.add(refresh_record)
        await session.flush()
    return user, tokens


async def authenticate_user(
    session: AsyncSession,
    *,
    email: str,
    password: str,
    settings: Settings,
) -> tuple[User, TokenPair] | None:
    """Verify credentials uniformly and issue a new refresh family."""
    signing_key(settings)
    result = await session.execute(select(User).where(User.email == email.strip().lower()))
    user = result.scalar_one_or_none()
    encoded_hash = user.password_hash if user and user.password_hash else dummy_password_hash()
    valid_password = await run_in_threadpool(verify_password, password, encoded_hash)
    if user is None or not user.is_active or user.password_hash is None or not valid_password:
        return None

    tokens: TokenPair
    async with commit_on_success(session):
        tokens, refresh_record = _new_pair(user, settings)
        session.add(refresh_record)
        await session.flush()
    return user, tokens


async def rotate_refresh_token(
    session: AsyncSession,
    raw_token: str,
    settings: Settings,
) -> RefreshResult:
    """Rotate one refresh token; revoke its family on reuse detection."""
    signing_key(settings)
    now = datetime.now(UTC)
    tokens: TokenPair | None = None
    result_user: User | None = None
    failure: str | None = None
    async with commit_on_success(session):
        result = await session.execute(
            select(RefreshToken)
            .where(RefreshToken.token_hash == hash_refresh_token(raw_token))
            .with_for_update()
        )
        current = result.scalar_one_or_none()
        if current is None:
            failure = "invalid"
        elif current.revoked_at is not None:
            await session.execute(
                update(RefreshToken)
                .where(
                    RefreshToken.family_id == current.family_id,
                    RefreshToken.revoked_at.is_(None),
                )
                .values(revoked_at=now)
            )
            logger.warning("auth.refresh_reuse_detected")
            failure = "reuse"
        elif current.expires_at <= now:
            current.revoked_at = now
            failure = "invalid"
        else:
            user_result = await session.execute(
                select(User).where(User.id == current.user_id).with_for_update()
            )
            user = user_result.scalar_one_or_none()
            if user is None or not user.is_active:
                await session.execute(
                    update(RefreshToken)
                    .where(
                        RefreshToken.family_id == current.family_id,
                        RefreshToken.revoked_at.is_(None),
                    )
                    .values(revoked_at=now)
                )
                failure = "invalid"
            else:
                tokens, replacement = _new_pair(user, settings, current.family_id)
                result_user = user
                # The original row has a self-referencing FK to this replacement.
                # Insert it first so PostgreSQL can validate the FK on the UPDATE.
                # Both flushes remain inside the same transaction and roll back together.
                session.add(replacement)
                await session.flush([replacement])
                current.revoked_at = now
                current.replaced_by_id = replacement.id
                await session.flush([current])
    return RefreshResult(tokens=tokens, user=result_user, failure=failure)


async def revoke_refresh_token(session: AsyncSession, raw_token: str | None) -> None:
    """Revoke the presented refresh token; missing/unknown tokens are harmless."""
    if raw_token is None:
        return
    async with commit_on_success(session):
        result = await session.execute(
            select(RefreshToken)
            .where(RefreshToken.token_hash == hash_refresh_token(raw_token))
            .with_for_update()
        )
        token = result.scalar_one_or_none()
        if token is not None and token.revoked_at is None:
            token.revoked_at = datetime.now(UTC)
