"""Security behavior is exercised through the real ASGI application."""

import os
import subprocess
import sys
from pathlib import Path

import pytest
from sqlalchemy.exc import SQLAlchemyError

from app.database import get_db
from app.main import app


async def test_csrf_required_for_unsafe_method(raw_client):
    response = await raw_client.post(
        "/api/register", data={"username": "csrf_missing", "password": "validpass123"}
    )
    assert response.status_code == 403


async def test_bad_csrf_token_rejected(client):
    response = await client.post(
        "/api/register",
        headers={"X-CSRF-Token": "incorrect"},
        data={"username": "csrf_invalid", "password": "validpass123"},
    )
    assert response.status_code == 403


async def test_cross_origin_write_rejected(client):
    response = await client.post(
        "/api/register",
        headers={"Origin": "https://untrusted.example"},
        data={"username": "cross_origin", "password": "validpass123"},
    )
    assert response.status_code == 403


async def test_same_origin_write_allowed(client):
    response = await client.post(
        "/api/register",
        headers={"Origin": "http://test"},
        data={"username": "same_origin", "password": "validpass123"},
    )
    assert response.status_code == 200


async def test_csrf_from_other_session_rejected(raw_client, client):
    foreign_token = (await client.get("/api/csrf")).json()["csrf_token"]
    await raw_client.get("/api/csrf")
    response = await raw_client.post(
        "/api/register",
        headers={"X-CSRF-Token": foreign_token},
        data={"username": "other_session", "password": "validpass123"},
    )
    assert response.status_code == 403


async def test_tampered_signed_session_is_rejected(owner_client, raw_client):
    cookie = owner_client.cookies.get("session")
    assert cookie
    raw_client.cookies.set("session", cookie + "tampered")
    assert (await raw_client.get("/api/user")).status_code == 401


async def test_cookie_is_httponly_and_samesite(raw_client):
    response = await raw_client.get("/api/csrf")
    value = response.headers["set-cookie"].lower()
    assert "httponly" in value
    assert "samesite=lax" in value


async def test_security_headers_present(client):
    response = await client.get("/")
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["x-frame-options"] == "DENY"


def test_https_mode_sets_secure_cookie():
    env = os.environ.copy()
    env["SESSION_HTTPS_ONLY"] = "true"
    source = r'''
import asyncio
from httpx import AsyncClient, ASGITransport
from app.main import app
async def main():
    async with AsyncClient(transport=ASGITransport(app=app), base_url="https://test") as c:
        r = await c.get("/api/csrf")
        assert r.status_code == 200, r.text
        cookie = r.headers["set-cookie"].lower()
        assert "; secure" in cookie, cookie
asyncio.run(main())
'''
    result = subprocess.run(
        [sys.executable, "-c", source],
        cwd=Path(__file__).resolve().parents[1],
        env=env, capture_output=True, text=True, timeout=30,
    )
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize("password", ["short", "x" * 129])
async def test_registration_rejects_invalid_password_length(client, password):
    response = await client.post(
        "/api/register", data={"username": "password_limits", "password": password}
    )
    assert response.status_code in {400, 422}


@pytest.mark.parametrize("username", ["a", "x" * 51, "<script>", "has space"])
async def test_registration_rejects_invalid_username(client, username):
    response = await client.post(
        "/api/register", data={"username": username, "password": "validpass123"}
    )
    assert response.status_code in {400, 422}


async def test_inactive_user_cannot_login(client, test_user, db_session):
    test_user.is_active = False
    await db_session.commit()
    response = await client.post(
        "/api/login", data={"username": test_user.username, "password": "testpass123"}
    )
    assert response.status_code == 401


async def test_existing_session_rejected_after_deactivation(owner_client, test_user, db_session):
    assert (await owner_client.get("/api/user")).status_code == 200
    test_user.is_active = False
    await db_session.commit()
    assert (await owner_client.get("/api/user")).status_code == 401


async def test_login_attempts_are_rate_limited(client, monkeypatch):
    from app.core.request_security import auth_rate_limiter

    monkeypatch.setattr(auth_rate_limiter, "limit", 2)
    auth_rate_limiter.reset()
    responses = [
        await client.post("/api/login", data={"username": "nobody", "password": "incorrect123"})
        for _ in range(3)
    ]
    assert [response.status_code for response in responses] == [401, 401, 429]
    assert "retry-after" in responses[-1].headers


async def test_health_checks_use_database(client):
    assert (await client.get("/health/live")).status_code == 200
    response = await client.get("/health")
    assert response.status_code == 200


@pytest.mark.parametrize("error_type", [SQLAlchemyError, ConnectionRefusedError])
async def test_health_returns_503_when_database_fails(client, error_type):
    class FailedConnection:
        async def execute(self, *args, **kwargs):
            raise error_type("private-connection-details")

    async def unavailable_database():
        yield FailedConnection()

    app.dependency_overrides[get_db] = unavailable_database
    response = await client.get("/health")
    assert response.status_code == 503
    assert "private-connection-details" not in response.text
    assert (await client.get("/health/live")).status_code == 200


async def test_password_change_invalidates_other_existing_session(owner_client, raw_client, test_user):
    token = (await raw_client.get("/api/csrf")).json()["csrf_token"]
    login = await raw_client.post(
        "/api/login",
        headers={"X-CSRF-Token": token},
        data={"username": test_user.username, "password": "testpass123"},
    )
    assert login.status_code == 200
    assert (await raw_client.get("/api/user")).status_code == 200
    changed = await owner_client.post(
        "/api/profile/change-password",
        data={"old_password": "testpass123", "new_password": "replacement123", "confirm_password": "replacement123"},
    )
    assert changed.status_code == 200
    assert (await owner_client.get("/api/user")).status_code == 200
    assert (await raw_client.get("/api/user")).status_code == 401


async def test_legacy_password_hash_is_migrated_on_login(client, test_user, db_session):
    from passlib.hash import sha256_crypt
    from app.core.passwords import pwd_context

    legacy = sha256_crypt.hash("testpass123")
    test_user.password_hash = legacy
    await db_session.commit()
    response = await client.post(
        "/api/login", data={"username": test_user.username, "password": "testpass123"}
    )
    assert response.status_code == 200
    await db_session.refresh(test_user)
    assert test_user.password_hash != legacy
    assert pwd_context.identify(test_user.password_hash) == "pbkdf2_sha256"
