import os
from typing import Any

import pytest
import uvicorn
from pydantic import ValidationError

from app import production
from app.core.config import Settings
from app.db.session import Database


@pytest.fixture
def deployed(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("PORT", "10000")
    monkeypatch.setenv("DB_POOL_SIZE", "3")
    monkeypatch.setenv("SUPABASE_ISSUER", "https://project.example/auth/v1")
    monkeypatch.setenv("TEAM_FRONTEND_ORIGIN", "https://app.example.org")
    monkeypatch.setenv("CORS_ORIGINS", '["https://app.example.org"]')
    monkeypatch.setenv(
        "DATABASE_URL",
        "postgresql://loadlens_runtime.example:fixture@pooler.example:5432/postgres"
        "?sslmode=verify-full&sslrootcert=/etc/secrets/ca.crt",
    )
    monkeypatch.delenv("MIGRATION_DATABASE_URL", raising=False)


def test_web(deployed: None, monkeypatch: pytest.MonkeyPatch) -> None:
    options: dict[str, Any] = {}

    def capture(app: object, **kwargs: Any) -> None:
        options.update(kwargs)

    monkeypatch.setattr(uvicorn, "run", capture)
    production.web()
    assert options["port"] == 10000 and options["host"] == "0.0.0.0"
    assert not options["access_log"] and options["workers"] == 1
    db = Database(Settings(_env_file=None))
    assert db.engine.pool.status().startswith("Pool size: 3 ")
    db.engine.dispose()
    monkeypatch.setenv("MIGRATION_DATABASE_URL", "forbidden")
    with pytest.raises(ValueError, match="privileged"):
        production.web()


@pytest.mark.parametrize(
    "origins",
    ["[]", '["https://other.example"]', '["https://app.example.org","http://other.example"]'],
)
def test_allowlist(deployed: None, monkeypatch: pytest.MonkeyPatch, origins: str) -> None:
    monkeypatch.setenv("CORS_ORIGINS", origins)
    with pytest.raises(ValidationError):
        Settings(_env_file=None)


def test_transaction_pooler(deployed: None, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", os.environ["DATABASE_URL"].replace(":5432", ":6543"))
    with pytest.raises(ValidationError, match="session mode"):
        Settings(_env_file=None)
