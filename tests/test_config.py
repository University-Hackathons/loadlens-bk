import pytest
from pydantic import SecretStr, ValidationError

from app.core.config import Settings
from tests.conftest import LOCAL_URL


@pytest.mark.parametrize("origin", ["*", "https://*.example.org", "https://app.test/path", "null"])
def test_invalid_origins(origin: str) -> None:
    with pytest.raises(ValidationError):
        Settings(_env_file=None, database_url=SecretStr(LOCAL_URL), cors_origins=[origin])


@pytest.mark.parametrize(
    "url",
    [
        LOCAL_URL.replace("loadlens_runtime", "postgres"),
        LOCAL_URL.replace("loadlens_runtime", "loadlens_migrator"),
        LOCAL_URL.replace("127.0.0.1", "db.example.com") + "?sslmode=require",
        LOCAL_URL + "?user=postgres",
        "sqlite:///test-only",
    ],
)
def test_invalid_urls_are_redacted(url: str) -> None:
    with pytest.raises(ValidationError) as exc:
        Settings(_env_file=None, database_url=SecretStr(url), cors_origins=[])
    assert "test-only" not in str(exc.value)


def test_production_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("TEAM_FRONTEND_ORIGIN", "https://app.example.org")
    monkeypatch.setenv("SUPABASE_ISSUER", "https://project.example/auth/v1")
    monkeypatch.setenv("DATABASE_URL", LOCAL_URL)
    monkeypatch.setenv("CORS_ORIGINS", '["https://app.example.org"]')
    with pytest.raises(ValidationError):
        Settings(_env_file=None)
    monkeypatch.setenv("DATABASE_URL", LOCAL_URL + "?sslmode=verify-full&sslrootcert=/etc/ca.crt")
    settings = Settings(_env_file=None)
    assert settings.connection_url().drivername == "postgresql+psycopg"
    assert settings.cors_origins == ["https://app.example.org"]
    assert "test-only" not in repr(settings)
