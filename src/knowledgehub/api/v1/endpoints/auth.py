"""Authentication endpoints and refresh-cookie handling."""

from typing import Annotated

import structlog
from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from knowledgehub.api.dependencies.auth import get_current_user
from knowledgehub.api.dependencies.database import get_db_session
from knowledgehub.core.config import Settings, get_settings
from knowledgehub.core.security import AuthenticationConfigurationError
from knowledgehub.models import User
from knowledgehub.schemas.auth import LoginRequest, RegisterRequest, TokenResponse, UserResponse
from knowledgehub.services.auth import (
    REFRESH_TOKEN_LIFETIME,
    authenticate_user,
    register_user,
    revoke_refresh_token,
    rotate_refresh_token,
)

router = APIRouter()
logger = structlog.get_logger(__name__)
REFRESH_COOKIE_NAME = "knowledgehub_refresh"


def _set_refresh_cookie(response: Response, token: str, settings: Settings) -> None:
    response.set_cookie(
        key=REFRESH_COOKIE_NAME,
        value=token,
        max_age=int(REFRESH_TOKEN_LIFETIME.total_seconds()),
        httponly=True,
        secure=settings.auth_cookie_secure,
        samesite="strict",
        path=f"{settings.api_v1_prefix}/auth",
    )


def _clear_refresh_cookie(response: Response, settings: Settings) -> None:
    response.delete_cookie(
        key=REFRESH_COOKIE_NAME,
        httponly=True,
        secure=settings.auth_cookie_secure,
        samesite="strict",
        path=f"{settings.api_v1_prefix}/auth",
    )


def _token_response(user: User, access_token: str) -> TokenResponse:
    return TokenResponse(
        access_token=access_token,
        user=UserResponse.model_validate(user),
    )


@router.post("/register", response_model=TokenResponse, status_code=status.HTTP_201_CREATED)
async def register(
    body: RegisterRequest,
    response: Response,
    settings: Annotated[Settings, Depends(get_settings)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> TokenResponse:
    try:
        user, tokens = await register_user(
            session,
            email=str(body.email),
            display_name=body.display_name,
            password=body.password,
            settings=settings,
        )
    except AuthenticationConfigurationError:
        raise HTTPException(503, detail="authentication_not_configured") from None
    except IntegrityError:
        logger.info("auth.registration_rejected", reason="duplicate_email")
        raise HTTPException(409, detail="email_already_registered") from None

    _set_refresh_cookie(response, tokens.refresh_token, settings)
    return _token_response(user, tokens.access_token)


@router.post("/login", response_model=TokenResponse)
async def login(
    body: LoginRequest,
    response: Response,
    settings: Annotated[Settings, Depends(get_settings)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> TokenResponse:
    try:
        result = await authenticate_user(
            session,
            email=str(body.email),
            password=body.password,
            settings=settings,
        )
    except AuthenticationConfigurationError:
        raise HTTPException(503, detail="authentication_not_configured") from None
    if result is None:
        raise HTTPException(
            status_code=401,
            detail="invalid_credentials",
            headers={"WWW-Authenticate": "Bearer"},
        )
    user, tokens = result
    _set_refresh_cookie(response, tokens.refresh_token, settings)
    return _token_response(user, tokens.access_token)


@router.post("/refresh", response_model=TokenResponse)
async def refresh(
    request: Request,
    response: Response,
    settings: Annotated[Settings, Depends(get_settings)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> TokenResponse:
    raw_token = request.cookies.get(REFRESH_COOKIE_NAME)
    if raw_token is None:
        raise HTTPException(401, detail="invalid_refresh_token")
    try:
        result = await rotate_refresh_token(session, raw_token, settings)
    except AuthenticationConfigurationError:
        raise HTTPException(503, detail="authentication_not_configured") from None
    if result.tokens is None or result.user is None:
        _clear_refresh_cookie(response, settings)
        raise HTTPException(401, detail="invalid_refresh_token")
    _set_refresh_cookie(response, result.tokens.refresh_token, settings)
    return _token_response(result.user, result.tokens.access_token)


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(
    request: Request,
    response: Response,
    settings: Annotated[Settings, Depends(get_settings)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> Response:
    await revoke_refresh_token(session, request.cookies.get(REFRESH_COOKIE_NAME))
    _clear_refresh_cookie(response, settings)
    response.status_code = status.HTTP_204_NO_CONTENT
    return response


@router.get("/me", response_model=UserResponse)
async def current_user(user: Annotated[User, Depends(get_current_user)]) -> UserResponse:
    return UserResponse.model_validate(user)
