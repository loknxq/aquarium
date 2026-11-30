"""Shared password policy; legacy sha256_crypt hashes stay readable."""

import re

from passlib.context import CryptContext


pwd_context = CryptContext(
    schemes=["pbkdf2_sha256", "sha256_crypt"],
    deprecated=["sha256_crypt"],
    pbkdf2_sha256__default_rounds=600000,
)


def validate_username(username: str) -> str:
    username = username.strip()
    if not re.fullmatch(r"[\w.-]{3,50}", username):
        raise ValueError("Логин должен содержать от 3 до 50 букв, цифр или символов _ . -")
    return username


def validate_password(password: str) -> None:
    if not 8 <= len(password) <= 128:
        raise ValueError("Пароль должен содержать от 8 до 128 символов")


def hash_password(password: str) -> str:
    return pwd_context.hash(password)


def verify_password(plain_password: str, hashed_password: str) -> bool:
    if not isinstance(plain_password, str) or len(plain_password) > 128:
        return False
    try:
        return pwd_context.verify(plain_password, hashed_password)
    except (ValueError, TypeError):
        return False
