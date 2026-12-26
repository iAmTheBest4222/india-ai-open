import os

import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app import models  # noqa: F401
from app.core.config import get_settings
from app.db.base import Base
from app.db.session import get_session
from app.main import app


@pytest_asyncio.fixture
async def pg_redis_client(monkeypatch):
    db_url = os.environ["TEST_DATABASE_URL"]
    redis_url = os.environ["TEST_REDIS_URL"]
    settings = get_settings()
    old_redis_url = settings.redis_url
    old_jwt_secret = settings.jwt_secret
    settings.redis_url = redis_url
    settings.jwt_secret = "postgres-redis-race-tests-jwt-secret"
    engine = create_async_engine(db_url, pool_pre_ping=True)
    redis = Redis.from_url(redis_url, decode_responses=True)
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    sessions = async_sessionmaker(engine, expire_on_commit=False)

    async def override_session():
        async with sessions() as session:
            yield session

    app.dependency_overrides[get_session] = override_session
    from app.workers import dispatch_worker
    monkeypatch.setattr(dispatch_worker, "SessionLocal", sessions)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        yield client, sessions, redis
    app.dependency_overrides.clear()
    await redis.aclose()
    await engine.dispose()
    settings.redis_url = old_redis_url
    settings.jwt_secret = old_jwt_secret
