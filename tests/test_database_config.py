import os
import secrets
import subprocess
import sys
from pathlib import Path


def test_database_import_does_not_require_application_credentials(tmp_path):
    env = os.environ.copy()
    for name in ("DATABASE_URL", "POSTGRES_USER", "POSTGRES_PASSWORD", "POSTGRES_DB"):
        env.pop(name, None)

    # Explicit test DSN is intentionally sufficient for collection; there is
    # no need to construct a production/application engine just to import it.
    env["SECRET_KEY"] = secrets.token_urlsafe(48)
    env["TEST_DATABASE_URL"] = (
        "postgresql+asyncpg://test-user@127.0.0.1:5432/aquarium_test"
    )
    env["PYTHONPATH"] = str(Path(__file__).resolve().parents[1])
    result = subprocess.run(
        [sys.executable, "-c", "import app.database"],
        cwd=tmp_path,  # Avoid loading a local .env during the regression check.
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
