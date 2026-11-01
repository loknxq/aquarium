"""Application configuration. Credentials are never part of source defaults."""

from typing import Optional

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import URL


class Settings(BaseSettings):
    # Required for session cookies and JWTs; no insecure built-in fallback.
    SECRET_KEY: str
    ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 43200
    REFRESH_TOKEN_EXPIRE_DAYS: int = 30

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
        if len(value) < 32:
            raise ValueError("SECRET_KEY must be at least 32 characters long")
        return value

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
        if self.TEST_DB_NAME == self.POSTGRES_DB and not self.TEST_DB_NAME.endswith("_test"):
            raise ValueError("Refusing to run destructive tests against the application database.")
        return self._postgres_url(self.TEST_DB_NAME)


settings = Settings()
