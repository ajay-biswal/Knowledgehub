"""Authentication HTTP integration tests backed by disposable PostgreSQL."""

import asyncio
from uuid import UUID, uuid4

import jwt
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from knowledgehub.core.security import hash_password
from knowledgehub.models import RefreshToken, User
from knowledgehub.services.auth import hash_refresh_token

from .conftest import TEST_KEY, set_inactive_user

pytestmark = pytest.mark.http_integration


def _register(client: TestClient, password: str = "a-secure-test-password-123") -> dict[str, str]:
    response = client.post(
        "/api/v1/auth/register",
        json={
            "email": f"{uuid4().hex}@example.com",
            "display_name": "HTTP User",
            "password": password,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def test_register_persists_argon_hash_and_never_exposes_credentials(
    http_client: TestClient,
    pg_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    password = "a-secure-test-password-123"
    email = f"{uuid4().hex}@example.com"
    response = http_client.post(
        "/api/v1/auth/register",
        json={"email": email, "display_name": "HTTP User", "password": password},
    )
    assert response.status_code == 201
    payload = response.json()
    assert payload["user"]["email"] == email
    assert password not in response.text
    assert "refresh_token" not in payload
    assert "token_hash" not in response.text
    cookie = response.cookies.get("knowledgehub_refresh")
    assert cookie and "HttpOnly" in response.headers["set-cookie"]

    async def inspect() -> tuple[str, str]:
        async with pg_session_factory() as session:
            user = await session.scalar(select(User).where(User.email == email))
            token = await session.scalar(
                select(RefreshToken).where(RefreshToken.user_id == user.id)
            )
            assert user is not None and token is not None
            return user.password_hash, token.token_hash

    stored_password, stored_refresh = asyncio.run(inspect())
    assert stored_password.startswith("$argon2id$")
    assert stored_password != password
    assert stored_refresh == hash_refresh_token(cookie)
    assert cookie not in stored_refresh


def test_duplicate_registration_returns_conflict(http_client: TestClient) -> None:
    email = f"{uuid4().hex}@example.com"
    body = {"email": email, "display_name": "HTTP User", "password": "a-secure-test-password-123"}
    assert http_client.post("/api/v1/auth/register", json=body).status_code == 201
    duplicate = http_client.post("/api/v1/auth/register", json=body)
    assert duplicate.status_code == 409
    assert duplicate.json() == {"detail": "email_already_registered"}
    assert "a-secure-test-password-123" not in duplicate.text


def test_login_valid_invalid_and_inactive_user(
    http_client: TestClient,
    pg_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    email = f"{uuid4().hex}@example.com"
    password = "a-secure-test-password-123"
    user = User(
        email=email,
        display_name="Login User",
        password_hash=hash_password(password),
        is_active=True,
    )

    async def insert_user() -> None:
        async with pg_session_factory() as session:
            session.add(user)
            await session.commit()

    asyncio.run(insert_user())
    login = http_client.post("/api/v1/auth/login", json={"email": email, "password": password})
    assert login.status_code == 200
    assert login.json()["user"]["id"] == str(user.id)
    assert "password_hash" not in login.text
    assert "refresh_token" not in login.json()

    wrong = http_client.post("/api/v1/auth/login", json={"email": email, "password": "incorrect"})
    assert wrong.status_code == 401
    assert wrong.json() == {"detail": "invalid_credentials"}

    asyncio.run(set_inactive_user(pg_session_factory, user.id))
    inactive = http_client.post("/api/v1/auth/login", json={"email": email, "password": password})
    assert inactive.status_code == 401
    assert inactive.json() == {"detail": "invalid_credentials"}


def test_me_rejects_missing_malformed_expired_and_inactive_user(
    http_client: TestClient,
    pg_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    missing = http_client.get("/api/v1/auth/me")
    assert missing.status_code == 401

    malformed = http_client.get("/api/v1/auth/me", headers={"Authorization": "Bearer not.a.jwt"})
    assert malformed.status_code == 401

    identity = _register(http_client)
    valid = http_client.get(
        "/api/v1/auth/me", headers={"Authorization": f"Bearer {identity['access_token']}"}
    )
    assert valid.status_code == 200
    assert valid.json()["id"] == identity["user"]["id"]

    expired = jwt.encode(
        {
            "sub": identity["user"]["id"],
            "iss": "knowledgehub",
            "aud": "knowledgehub-api",
            "exp": 1,
            "iat": 0,
            "jti": str(uuid4()),
            "token_use": "access",
        },
        TEST_KEY,
        algorithm="HS256",
    )
    expired_response = http_client.get(
        "/api/v1/auth/me", headers={"Authorization": f"Bearer {expired}"}
    )
    assert expired_response.status_code == 401

    asyncio.run(set_inactive_user(pg_session_factory, identity["user"]["id"]))
    inactive_response = http_client.get(
        "/api/v1/auth/me", headers={"Authorization": f"Bearer {identity['access_token']}"}
    )
    assert inactive_response.status_code == 401


def test_refresh_rotates_rejects_reuse_and_logout_revokes(
    http_client: TestClient,
    pg_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    _register(http_client)
    original = http_client.cookies.get("knowledgehub_refresh")
    assert original
    first = http_client.post("/api/v1/auth/refresh")
    assert first.status_code == 200
    replacement = http_client.cookies.get("knowledgehub_refresh")
    assert replacement and replacement != original
    assert "refresh_token" not in first.json()

    async def check_rotation() -> UUID:
        async with pg_session_factory() as session:
            old_row = await session.scalar(
                select(RefreshToken).where(RefreshToken.token_hash == hash_refresh_token(original))
            )
            new_row = await session.scalar(
                select(RefreshToken).where(
                    RefreshToken.token_hash == hash_refresh_token(replacement)
                )
            )
            assert old_row is not None and new_row is not None
            assert old_row.revoked_at is not None
            assert old_row.replaced_by_id == new_row.id
            assert old_row.family_id == new_row.family_id
            return old_row.family_id

    family_id = asyncio.run(check_rotation())

    replay = http_client.post("/api/v1/auth/refresh", cookies={"knowledgehub_refresh": original})
    assert replay.status_code == 401
    after_reuse = http_client.post(
        "/api/v1/auth/refresh", cookies={"knowledgehub_refresh": replacement}
    )
    assert after_reuse.status_code == 401

    async def check_reuse_revocation() -> int:
        async with pg_session_factory() as session:
            return await session.scalar(
                select(func.count())
                .select_from(RefreshToken)
                .where(RefreshToken.family_id == family_id, RefreshToken.revoked_at.is_(None))
            )

    assert asyncio.run(check_reuse_revocation()) == 0

    # A fresh login establishes a new family; logout revokes its presented refresh token.
    http_client.post("/api/v1/auth/logout")
    identity = _register(http_client)
    active_refresh = http_client.cookies.get("knowledgehub_refresh")
    assert active_refresh
    logout = http_client.post("/api/v1/auth/logout")
    assert logout.status_code == 204
    assert (
        http_client.post(
            "/api/v1/auth/refresh", cookies={"knowledgehub_refresh": active_refresh}
        ).status_code
        == 401
    )
    assert identity["user"]["id"]
