"""Explicit application/use-case transaction boundaries."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from sqlalchemy.ext.asyncio import AsyncSession


@asynccontextmanager
async def commit_on_success(session: AsyncSession) -> AsyncIterator[None]:
    """Commit the use case on success and roll it back on every failure."""
    try:
        yield
        await session.commit()
    except BaseException:
        await session.rollback()
        raise
