"""Request-scoped database session. Routes that change data commit explicitly."""

from __future__ import annotations

from collections.abc import AsyncIterator

from sqlalchemy.ext.asyncio import AsyncSession

from leadbeast.db import sessionmaker


async def db_session() -> AsyncIterator[AsyncSession]:
    async with sessionmaker()() as session:
        try:
            yield session
        except BaseException:
            await session.rollback()
            raise
