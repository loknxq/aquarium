from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool

from app.core.passwords import (
    hash_password,
    pwd_context,
    validate_password,
    validate_username,
    verify_password,
)
from app.models.user import User


async def get_user_by_username(db: AsyncSession, username: str):
    result = await db.execute(select(User).where(User.username == username))
    return result.scalar_one_or_none()


async def create_user(db: AsyncSession, username: str, password: str):
    username = validate_username(username)
    validate_password(password)
    hashed = await run_in_threadpool(hash_password, password)
    user = User(username=username, password_hash=hashed, is_active=True)
    db.add(user)
    await db.commit()
    await db.refresh(user)
    return user


async def authenticate_user(db: AsyncSession, username: str, password: str):
    # Do not apply the new minimum length to existing accounts on login.
    username = username.strip()
    if not password or len(password) > 128 or len(username) > 50:
        return None
    user = await get_user_by_username(db, username)
    if not user or not user.is_active:
        return None
    if not await run_in_threadpool(verify_password, password, user.password_hash):
        return None
    if pwd_context.needs_update(user.password_hash):
        user.password_hash = await run_in_threadpool(hash_password, password)
        await db.commit()
    return user
