from functools import lru_cache
import ssl

from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import declarative_base
from sqlalchemy.engine import make_url

from app.core.config import settings

Base = declarative_base()


@lru_cache(maxsize=1)
def get_engine() -> AsyncEngine:
    """Build the application engine lazily, never during module import."""
    if not settings.vercel_deployed:
        return create_async_engine(settings.database_url, pool_pre_ping=True)

    if not settings.DATABASE_URL:
        raise ValueError("Set DATABASE_URL to the direct PostgreSQL URL in Vercel.")
    url = make_url(settings.DATABASE_URL)
    if url.drivername not in {"postgres", "postgresql", "postgresql+asyncpg"} or not url.host:
        raise ValueError("DATABASE_URL must be a PostgreSQL connection URL.")
    # The Neon URL uses libpq parameter names. asyncpg receives TLS explicitly.
    url = url.set(drivername="postgresql+asyncpg").difference_update_query(
        ["sslmode", "channel_binding"]
    )
    return create_async_engine(
        url,
        connect_args={"ssl": ssl.create_default_context(), "timeout": 10},
        pool_pre_ping=True,
        pool_size=2,
        max_overflow=0,
        pool_timeout=10,
    )


@lru_cache(maxsize=1)
def get_sessionmaker() -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(get_engine(), expire_on_commit=False)


async def get_db():
    async with get_sessionmaker()() as session:
        try:
            yield session
        except Exception:
            await session.rollback()
            raise
