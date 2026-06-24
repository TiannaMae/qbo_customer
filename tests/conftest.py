import os
from datetime import datetime, timedelta, timezone

import pytest
from cryptography.fernet import Fernet
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

# Set test env vars BEFORE any hub imports so settings pick them up.
_test_key = Fernet.generate_key().decode()
os.environ.setdefault(
    "DATABASE_URL", "postgresql+asyncpg://localhost:5432/qbo_hub_test"
)
os.environ.setdefault("INTUIT_CLIENT_ID", "test_client_id")
os.environ.setdefault("INTUIT_CLIENT_SECRET", "test_client_secret")
os.environ.setdefault("INTUIT_REDIRECT_URI", "http://localhost:8000/callback")
os.environ.setdefault("ENCRYPTION_KEY", _test_key)
os.environ.setdefault("HUB_API_KEY", "test_api_key")

from hub.config import settings  # noqa: E402
from hub.crypto import encrypt  # noqa: E402
from hub.models import Base, QBOToken  # noqa: E402


@pytest.fixture(scope="session")
async def test_engine():
    engine = create_async_engine(settings.database_url, pool_size=20, max_overflow=0)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
        await conn.run_sync(Base.metadata.create_all)
    yield engine
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
    await engine.dispose()


@pytest.fixture(scope="session")
async def session_factory(test_engine):
    return async_sessionmaker(
        test_engine, class_=AsyncSession, expire_on_commit=False
    )


@pytest.fixture
async def db_session(session_factory):
    async with session_factory() as session:
        yield session
        await session.rollback()


@pytest.fixture
async def seed_expired_token(session_factory):
    """Insert a token row with an expired access token but valid refresh token."""
    now = datetime.now(timezone.utc)
    async with session_factory() as session:
        async with session.begin():
            existing = await session.get(QBOToken, "test_realm")
            if existing:
                await session.delete(existing)
    async with session_factory() as session:
        async with session.begin():
            row = QBOToken(
                realm_id="test_realm",
                access_token=encrypt("old_access_token"),
                refresh_token=encrypt("old_refresh_token"),
                access_token_exp=now - timedelta(hours=1),
                refresh_token_exp=now + timedelta(days=90),
            )
            session.add(row)
    yield
    async with session_factory() as session:
        async with session.begin():
            existing = await session.get(QBOToken, "test_realm")
            if existing:
                await session.delete(existing)
