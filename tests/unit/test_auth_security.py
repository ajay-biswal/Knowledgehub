"""Authentication cryptography checks."""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import jwt

from knowledgehub.core.config import Settings
from knowledgehub.core.security import (
    ACCESS_TOKEN_LIFETIME,
    JWT_ALGORITHM,
    create_access_token,
    decode_access_token,
    hash_password,
    verify_password,
)
from knowledgehub.services.auth import hash_refresh_token

KEY = "local-test-signing-key-which-is-long-enough-32"


def test_password_hash_is_argon2id_and_never_plaintext() -> None:
    encoded = hash_password("Correct-horse-battery-staple-2026")
    assert encoded.startswith("$argon2id$")
    assert "Correct-horse" not in encoded
    assert verify_password("Correct-horse-battery-staple-2026", encoded)
    assert not verify_password("incorrect", encoded)
    assert not verify_password("anything", "not-a-password-hash")


def test_access_jwt_claims_validation_and_expiration() -> None:
    settings = Settings(_env_file=None, jwt_signing_key=KEY)
    user_id = uuid4()
    token = create_access_token(user_id, settings)
    assert decode_access_token(token, settings) == user_id
    claims = jwt.decode(
        token,
        KEY,
        algorithms=[JWT_ALGORITHM],
        audience=settings.jwt_audience,
        issuer=settings.jwt_issuer,
    )
    assert claims["sub"] == str(user_id)
    assert claims["token_use"] == "access"
    assert "role" not in claims

    wrong_key_settings = Settings(_env_file=None, jwt_signing_key=KEY + "x")
    assert decode_access_token(token, wrong_key_settings) is None
    expired = jwt.encode(
        {
            "sub": str(user_id),
            "iss": settings.jwt_issuer,
            "aud": settings.jwt_audience,
            "iat": datetime.now(UTC) - ACCESS_TOKEN_LIFETIME - timedelta(minutes=1),
            "exp": datetime.now(UTC) - timedelta(minutes=1),
            "jti": str(uuid4()),
            "token_use": "access",
        },
        KEY,
        algorithm=JWT_ALGORITHM,
    )
    assert decode_access_token(expired, settings) is None


def test_refresh_token_hash_is_one_way_digest() -> None:
    bearer = "high-entropy-refresh-secret"
    digest = hash_refresh_token(bearer)
    assert len(digest) == 64
    assert digest != bearer
    assert hash_refresh_token(bearer) == digest
