"""Application configuration. Credentials are never part of source defaults."""

import json
from typing import Optional

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import URL


class Settings(BaseSettings):
    # Required for session cookies and JWTs; no insecure built-in fallback.
    SECRET_KEY: str
    ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = Field(default=30, ge=1)
    REFRESH_TOKEN_EXPIRE_DAYS: int = Field(default=30, ge=1)
    SESSION_HTTPS_ONLY: bool = False
    SESSION_MAX_AGE: int = Field(default=86400, ge=60)
    VERCEL: bool = False
    VERCEL_ENV: str = ""
    VERCEL_URL: str = ""
    VERCEL_PROJECT_PRODUCTION_URL: str = ""
    # JSON arrays and comma-separated hostnames are accepted in environment files.
    ALLOWED_HOSTS: str = "localhost,127.0.0.1,testserver,test"
    AUTH_RATE_LIMIT: int = Field(default=10, ge=1)
    AUTH_RATE_WINDOW_SECONDS: int = Field(default=60, ge=1)
    AUTH_RATE_MAX_KEYS: int = Field(default=10000, ge=1)

    # The same three POSTGRES_* values initialize the DB and connect the app.
    POSTGRES_USER: Optional[str] = None
    POSTGRES_PASSWORD: Optional[str] = None
    POSTGRES_DB: Optional[str] = None
    DB_HOST: str = "localhost"
    DB_PORT: int = 5432

    # Optional override for managed databases / existing deployments.
    DATABASE_URL: Optional[str] = None
    # Tests must name their target database explicitly, to prevent accidental
    # schema deletion from a defaulting-to-production test URL.
    TEST_DATABASE_URL: Optional[str] = None
    TEST_DB_NAME: Optional[str] = None

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    @field_validator("SECRET_KEY")
    @classmethod
    def require_secure_secret(cls, value: str) -> str:
        if len(value.strip()) < 32:
            raise ValueError("SECRET_KEY must be at least 32 characters long")
        return value

    @field_validator("ALLOWED_HOSTS")
    @classmethod
    def validate_allowed_hosts(cls, value: str) -> str:
        hosts = json.loads(value) if value.strip().startswith("[") else value.split(",")
        if not isinstance(hosts, list) or not hosts or any(
            not isinstance(host, str) or not host.strip() or "/" in host
            or any(char.isspace() for char in host.strip())
            for host in hosts
        ):
            raise ValueError("ALLOWED_HOSTS must contain hostnames, without URL schemes or paths")
        return value

    @property
    def allowed_hosts(self) -> list[str]:
        hosts = json.loads(self.ALLOWED_HOSTS) if self.ALLOWED_HOSTS.strip().startswith("[") else self.ALLOWED_HOSTS.split(",")
        if self.vercel_deployed:
            hosts.extend((self.VERCEL_URL, self.VERCEL_PROJECT_PRODUCTION_URL))
        return list(dict.fromkeys(host.strip() for host in hosts if host.strip()))

    @property
    def vercel_deployed(self) -> bool:
        return self.VERCEL and self.VERCEL_ENV in {"production", "preview"}

    @property
    def secure_cookies(self) -> bool:
        return self.vercel_deployed or self.SESSION_HTTPS_ONLY

    def _postgres_url(self, database: str) -> str:
        if not all((self.POSTGRES_USER, self.POSTGRES_PASSWORD, database)):
            raise ValueError(
                "Set POSTGRES_USER, POSTGRES_PASSWORD and POSTGRES_DB in the "
                "environment (or supply DATABASE_URL)."
            )
        # URL.create escapes characters such as @, / and : in passwords.
        return URL.create(
            "postgresql+asyncpg",
            username=self.POSTGRES_USER,
            password=self.POSTGRES_PASSWORD,
            host=self.DB_HOST,
            port=self.DB_PORT,
            database=database,
        ).render_as_string(hide_password=False)

    @property
    def database_url(self) -> str:
        return self.DATABASE_URL or self._postgres_url(self.POSTGRES_DB or "")

    @property
    def test_database_url(self) -> str:
        if self.TEST_DATABASE_URL:
            return self.TEST_DATABASE_URL
        if not self.TEST_DB_NAME:
            raise ValueError(
                "Set TEST_DB_NAME for pytest, or provide TEST_DATABASE_URL; "
                "tests destroy the schema in their target database."
            )
        if self.TEST_DB_NAME == self.POSTGRES_DB:
            raise ValueError("Refusing to run destructive tests against the application database.")
        return self._postgres_url(self.TEST_DB_NAME)


settings = Settings()
