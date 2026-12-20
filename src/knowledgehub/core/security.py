"""Password hashing and narrowly configured JWT access tokens."""

from datetime import UTC, datetime, timedelta
from functools import lru_cache
from uuid import UUID, uuid4

import jwt
from pwdlib import PasswordHash
from pydantic import SecretStr

from knowledgehub.core.config import Settings

JWT_ALGORITHM = "HS256"
ACCESS_TOKEN_LIFETIME = timedelta(minutes=15)
password_hasher = PasswordHash.recommended()


class AuthenticationConfigurationError(RuntimeError):
    """Raised when a signing key is missing or too weak for HS256."""


def signing_key(settings: Settings) -> str:
    """Return a configured key without exposing it in errors or repr output."""
    secret: SecretStr | None = settings.jwt_signing_key
    if secret is None:
        raise AuthenticationConfigurationError("JWT signing key is not configured")
    value = secret.get_secret_value()
    if len(value.encode("utf-8")) < 32:
        raise AuthenticationConfigurationError("JWT signing key is too short")
    return value


def hash_password(password: str) -> str:
    """Hash a password using pwdlib's Argon2id recommended hasher."""
    return password_hasher.hash(password)


def verify_password(password: str, encoded_hash: str) -> bool:
    """Verify a password; malformed or unsupported hashes fail closed."""
    try:
        return password_hasher.verify(password, encoded_hash)
    except Exception:
        return False


@lru_cache(maxsize=1)
def dummy_password_hash() -> str:
    """Return a valid dummy hash to reduce login account-enumeration timing."""
    return hash_password("KnowledgeHub-invalid-account-dummy-password")


def create_access_token(user_id: UUID, settings: Settings) -> str:
    """Sign an access JWT containing identity-only claims, never roles."""
    now = datetime.now(UTC)
    payload = {
        "sub": str(user_id),
        "iss": settings.jwt_issuer,
        "aud": settings.jwt_audience,
        "iat": now,
        "exp": now + ACCESS_TOKEN_LIFETIME,
        "jti": str(uuid4()),
        "token_use": "access",
    }
    return jwt.encode(payload, signing_key(settings), algorithm=JWT_ALGORITHM)


def decode_access_token(token: str, settings: Settings) -> UUID | None:
    """Validate signature, algorithm, issuer, audience, expiry and token use."""
    try:
        claims = jwt.decode(
            token,
            signing_key(settings),
            algorithms=[JWT_ALGORITHM],
            issuer=settings.jwt_issuer,
            audience=settings.jwt_audience,
            options={"require": ["sub", "iss", "aud", "exp", "iat", "jti", "token_use"]},
        )
        if claims.get("token_use") != "access":
            return None
        return UUID(claims["sub"])
    except (jwt.InvalidTokenError, ValueError, TypeError, AuthenticationConfigurationError):
        return None
