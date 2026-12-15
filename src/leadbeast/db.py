"""Database engine and sessions (SQLAlchemy 2, async, psycopg 3)."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase

from leadbeast.config import get_settings


class Base(DeclarativeBase):
    pass


def async_url(url: str) -> str:
    for prefix in ("postgresql://", "postgres://", "postgresql+psycopg2://"):
        if url.startswith(prefix):
            return "postgresql+psycopg://" + url[len(prefix) :]
    return url


def sync_url(url: str) -> str:
    return async_url(url)  # psycopg 3 serves both sync and async


def plain_url(url: str) -> str:
    """libpq-style URL for psycopg/procrastinate."""
    return url.replace("postgresql+psycopg://", "postgresql://")


_engine: AsyncEngine | None = None
_sessionmaker: async_sessionmaker[AsyncSession] | None = None


def connect_args() -> dict[str, object]:
    # No server-side prepared statements: safe behind connection poolers (Neon, PgBouncer).
    return {"prepare_threshold": None}


def get_engine() -> AsyncEngine:
    global _engine, _sessionmaker
    if _engine is None:
        from leadbeast.config import is_serverless

        if is_serverless():
            # One short-lived connection per request: nothing is kept between invocations.
            from sqlalchemy.pool import NullPool

            _engine = create_async_engine(
                async_url(get_settings().database_url), poolclass=NullPool, connect_args=connect_args()
            )
        else:
            _engine = create_async_engine(
                async_url(get_settings().database_url), pool_pre_ping=True, connect_args=connect_args()
            )
        _sessionmaker = async_sessionmaker(_engine, expire_on_commit=False)
    return _engine


def sessionmaker() -> async_sessionmaker[AsyncSession]:
    get_engine()
    assert _sessionmaker is not None
    return _sessionmaker


@asynccontextmanager
async def session_scope() -> AsyncIterator[AsyncSession]:
    async with sessionmaker()() as session:
        try:
            yield session
            await session.commit()
        except BaseException:
            await session.rollback()
            raise


async def dispose_engine() -> None:
    global _engine, _sessionmaker
    if _engine is not None:
        await _engine.dispose()
    _engine = None
    _sessionmaker = None
