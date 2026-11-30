"""Compatibility imports for older code; no duplicate hash/JWT implementation."""

from typing import Optional

from fastapi import Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import authenticate_user, create_user, get_user_by_username
from app.core.config import settings
from app.core.passwords import hash_password, verify_password
from app.core.security import create_access_token, decode_token as decode_jwt
from app.models.user import User

SECRET_KEY = settings.SECRET_KEY
ALGORITHM = settings.ALGORITHM
ACCESS_TOKEN_EXPIRE_MINUTES = settings.ACCESS_TOKEN_EXPIRE_MINUTES


def decode_token(token: str):
    payload = decode_jwt(token, expected_type="access")
    if payload is None:
        return None
    try:
        user_id = int(payload["sub"])
    except (TypeError, ValueError, KeyError):
        return None
    return {"user_id": user_id} if user_id > 0 else None


def get_token_from_request(request: Request) -> Optional[str]:
    authorization = request.headers.get("Authorization", "")
    if authorization.startswith("Bearer "):
        return authorization[7:]
    return request.cookies.get("access_token")


async def get_current_user_from_token(request: Request, db: AsyncSession):
    token = get_token_from_request(request)
    payload = decode_token(token) if token else None
    if payload is None:
        return None
    result = await db.execute(select(User).where(User.id == payload["user_id"], User.is_active.is_(True)))
    return result.scalar_one_or_none()
