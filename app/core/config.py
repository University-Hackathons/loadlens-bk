from typing import Literal
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import URL, make_url
from sqlalchemy.exc import ArgumentError

from app.modules.heat.rules import Policies
from app.modules.readiness.demo import DEFAULTS
from app.modules.readiness.rules import Thresholds

LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}


def postgres_url(secret: SecretStr, role: str, *, production: bool) -> URL:
    try:
        url = make_url(secret.get_secret_value())
    except (ArgumentError, ValueError):
        raise ValueError("Invalid PostgreSQL URL") from None

    if url.drivername not in {"postgresql", "postgresql+psycopg"} or not (
        url.host and url.database and url.password and url.username
    ):
        raise ValueError("Provide a PostgreSQL URL with role, password, host and database")
    if url.username.split(".", 1)[0] != role:
        raise ValueError(f"Expected database role {role}")
    if url.port == 6543 and (production or url.host not in LOCAL_HOSTS):
        raise ValueError("Use Supabase direct or session mode on port 5432")
    if set(url.query) - {"sslmode", "sslrootcert"}:
        raise ValueError("Only sslmode and sslrootcert are supported in database URLs")
    if (production or url.host not in LOCAL_HOSTS) and (
        url.query.get("sslmode") != "verify-full" or not url.query.get("sslrootcert")
    ):
        raise ValueError("Remote and production connections require verify-full and sslrootcert")
    return url.set(drivername="postgresql+psycopg")


class Environment(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", hide_input_in_errors=True)

    app_env: Literal["development", "test", "production"] = "development"


class Settings(Environment):
    db_pool_size: int = Field(default=5, ge=1, le=20)
    max_request_bytes: int = Field(default=2097152, ge=1024, le=16777216)
    requests_per_minute: int = Field(default=240, ge=1, le=100000)
    injury_retention_days: int = Field(default=90, ge=1, le=365)
    heat_policies: Policies = {}
    weather_cache_seconds: int = Field(default=900, ge=60, le=3600)
    weather_timeout_seconds: float = Field(default=2, ge=0.1, le=5)
    readiness_demo_thresholds: Thresholds = DEFAULTS
    free_team_athlete_limit: int = Field(default=25, ge=1, le=10000)
    team_frontend_origin: str = "http://localhost:3000"
    supabase_issuer: str | None = None
    supabase_audience: str = "authenticated"

    @field_validator("supabase_issuer")
    @classmethod
    def issuer(cls, value: str | None) -> str | None:
        if value is not None:
            url = urlsplit(value)
            if not url.hostname or url.username or value != f"https://{url.netloc}/auth/v1":
                raise ValueError("Expected HTTPS Supabase Auth issuer")
        return value

    database_url: SecretStr
    cors_origins: list[str] = []

    @field_validator("cors_origins")
    @classmethod
    def validate_origins(cls, origins: list[str]) -> list[str]:
        for origin in origins:
            parsed = urlsplit(origin)
            if (
                parsed.scheme not in {"http", "https"}
                or not parsed.hostname
                or parsed.username is not None
                or origin != f"{parsed.scheme}://{parsed.netloc}"
                or "*" in origin
                or any(c.isspace() for c in origin)
                or parsed.port == 0
            ):
                raise ValueError("Use explicit HTTP(S) origins without paths or credentials")
        return origins

    @model_validator(mode="after")
    def validate_runtime(self) -> "Settings":
        self.connection_url()
        self.validate_origins([self.team_frontend_origin])
        if self.app_env == "production" and not self.team_frontend_origin.startswith("https://"):
            raise ValueError("Set an HTTPS team frontend origin in production")
        if not self.supabase_audience or (
            self.app_env == "production" and not self.supabase_issuer
        ):
            raise ValueError("Configure Supabase issuer and audience")
        if self.app_env == "production":
            if self.team_frontend_origin not in self.cors_origins:
                raise ValueError("Allow the team frontend origin in production CORS")
            for origin in self.cors_origins:
                host = urlsplit(origin).hostname
                if not origin.startswith("https://") or host in LOCAL_HOSTS:
                    raise ValueError("Production frontend origins must use non-local HTTPS")
        return self

    def connection_url(self) -> URL:
        return postgres_url(
            self.database_url, "loadlens_runtime", production=self.app_env == "production"
        )


class MigrationSettings(Environment):
    migration_database_url: SecretStr

    def connection_url(self) -> URL:
        return postgres_url(
            self.migration_database_url,
            "loadlens_migrator",
            production=self.app_env == "production",
        )
