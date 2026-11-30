"""Real application fixtures with an isolated database and the real CSRF checks.

Without TEST_DATABASE_URL each test uses its own temporary SQLite file.
An explicit PostgreSQL URL must point to a database ending in ``_test``;
each test creates and removes only a fresh, random schema inside that database.
No public tables or application databases are dropped or truncated.
"""

import os
import secrets
import uuid
from collections.abc import AsyncGenerator

import pytest
from httpx import ASGITransport, AsyncClient, Headers
from sqlalchemy import event, text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

# Independent ephemeral test key; never import secrets from the submitted .env.
os.environ["SECRET_KEY"] = secrets.token_urlsafe(48)
os.environ["SESSION_HTTPS_ONLY"] = "false"
os.environ["ALLOWED_HOSTS"] = '["test", "localhost", "127.0.0.1"]'

from app.auth import hash_password
from app.database import Base, get_db
from app.main import app
from app.models.aquarium import Aquarium, AquariumParameter, Parameter
from app.models.measurement import Measurement
from app.models.user import User


class CSRFClient(AsyncClient):
    """A normal browser-like client: acquire a token, then send it with writes."""

    async def request(self, method, url, *args, **kwargs):
        if method.upper() not in {"GET", "HEAD", "OPTIONS", "TRACE"}:
            headers = Headers(kwargs.pop("headers", None))
            if "X-CSRF-Token" not in headers:
                token_response = await super().request("GET", "/api/csrf")
                assert token_response.status_code == 200, token_response.text
                headers["X-CSRF-Token"] = token_response.json()["csrf_token"]
            kwargs["headers"] = headers
        return await super().request(method, url, *args, **kwargs)


def require_test_database_url(value: str) -> str:
    """Only dedicated PostgreSQL test databases may be selected explicitly."""
    url = make_url(value)
    if url.drivername != "postgresql+asyncpg":
        raise ValueError("TEST_DATABASE_URL must use postgresql+asyncpg; omit it for temporary SQLite")
    if not url.database or not url.database.endswith("_test"):
        raise ValueError("TEST_DATABASE_URL must name a dedicated database ending in _test")
    app_url = os.getenv("DATABASE_URL")
    if app_url:
        app_target = make_url(app_url)
        if (app_target.host, app_target.port, app_target.database) == (url.host, url.port, url.database):
            raise ValueError("The application and test database targets must differ")
    if os.getenv("POSTGRES_DB") == url.database:
        raise ValueError("The test database must differ from POSTGRES_DB")
    return value


@pytest.fixture(autouse=True)
def clean_app_state():
    from app.core.request_security import auth_rate_limiter

    auth_rate_limiter.reset()
    app.dependency_overrides.clear()
    yield
    app.dependency_overrides.clear()
    auth_rate_limiter.reset()


@pytest.fixture
async def test_engine(tmp_path):
    explicit_url = os.getenv("TEST_DATABASE_URL")
    if not explicit_url and os.getenv("TEST_DB_NAME"):
        from app.core.config import settings

        explicit_url = settings.test_database_url
    if explicit_url:
        url = require_test_database_url(explicit_url)
        schema = "aq_test_" + uuid.uuid4().hex
        admin_engine = create_async_engine(url, poolclass=NullPool)
        async with admin_engine.begin() as connection:
            await connection.execute(text(f'CREATE SCHEMA "{schema}"'))
        engine = create_async_engine(
            url,
            poolclass=NullPool,
            connect_args={"server_settings": {"search_path": schema}},
        )
    else:
        schema = None
        admin_engine = None
        engine = create_async_engine(
            "sqlite+aiosqlite:///" + str(tmp_path / "aquarium_test.sqlite3"),
            poolclass=NullPool,
        )

        @event.listens_for(engine.sync_engine, "connect")
        def sqlite_foreign_keys(connection, record):
            cursor = connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.close()

    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        yield engine
    finally:
        await engine.dispose()
        if admin_engine is not None:
            try:
                async with admin_engine.begin() as connection:
                    await connection.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
            finally:
                await admin_engine.dispose()


@pytest.fixture
async def session_factory(test_engine):
    return async_sessionmaker(test_engine, expire_on_commit=False)


@pytest.fixture
async def db_session(session_factory) -> AsyncGenerator[AsyncSession, None]:
    async with session_factory() as session:
        yield session


@pytest.fixture
async def client(session_factory) -> AsyncGenerator[CSRFClient, None]:
    async def isolated_get_db():
        async with session_factory() as session:
            yield session

    app.dependency_overrides[get_db] = isolated_get_db
    async with CSRFClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as http_client:
        yield http_client


@pytest.fixture
async def raw_client(client):
    """No automatic CSRF header, for actual negative security tests."""
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as http_client:
        yield http_client


@pytest.fixture
async def test_user(db_session):
    user = User(username="testuser", password_hash=hash_password("testpass123"), is_active=True)
    db_session.add(user)
    await db_session.commit()
    await db_session.refresh(user)
    return user


@pytest.fixture
async def test_user2(db_session):
    user = User(username="testuser2", password_hash=hash_password("testpass456"), is_active=True)
    db_session.add(user)
    await db_session.commit()
    await db_session.refresh(user)
    return user


@pytest.fixture
async def test_parameters(db_session):
    parameters = [
        Parameter(name="temperature", display_name="Температура", unit="C"),
        Parameter(name="ph", display_name="pH", unit=""),
        Parameter(name="ammonia", display_name="Аммиак", unit="mg/L"),
        Parameter(name="nitrites", display_name="Нитриты", unit="mg/L"),
        Parameter(name="nitrates", display_name="Нитраты", unit="mg/L"),
    ]
    db_session.add_all(parameters)
    await db_session.commit()
    return parameters


@pytest.fixture
async def test_aquarium(db_session, test_user):
    tank = Aquarium(name="Test Aquarium", user_id=test_user.id, inhabitants="tropical_fish")
    db_session.add(tank)
    await db_session.commit()
    await db_session.refresh(tank)
    return tank


@pytest.fixture
async def test_aquarium_with_params(db_session, test_aquarium, test_parameters):
    db_session.add_all(
        AquariumParameter(aquarium_id=test_aquarium.id, parameter_id=param.id)
        for param in test_parameters
    )
    await db_session.commit()
    return test_aquarium


@pytest.fixture
async def authenticated_client(client, db_session):
    user = User(username="authuser", password_hash=hash_password("authpass123"), is_active=True)
    db_session.add(user)
    await db_session.commit()
    response = await client.post(
        "/api/login", data={"username": "authuser", "password": "authpass123"}
    )
    assert response.status_code == 200, response.text
    return client


@pytest.fixture
async def owner_client(client, test_user):
    response = await client.post(
        "/api/login", data={"username": test_user.username, "password": "testpass123"}
    )
    assert response.status_code == 200, response.text
    return client
