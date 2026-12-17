import os
from collections.abc import Callable, Iterator
from uuid import uuid4

import pytest
from pydantic import SecretStr
from sqlalchemy import Engine, create_engine, text

from app.core.config import LOCAL_HOSTS, MigrationSettings, Settings
from app.db.session import Database


@pytest.fixture
def settings() -> Settings:
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        pytest.skip("Set TEST_DATABASE_URL to enable PostgreSQL integration tests")
    settings = Settings(
        _env_file=None,
        app_env="test",
        supabase_issuer="https://project.example/auth/v1",
        database_url=SecretStr(url),
        cors_origins=[],
    )
    db = settings.connection_url()
    if db.host not in LOCAL_HOSTS or not (db.database or "").endswith("_test"):
        pytest.fail("Integration tests require a localhost database ending in _test")
    return settings


@pytest.fixture
def database(settings: Settings) -> Iterator[Database]:
    database = Database(settings)
    try:
        yield database
    finally:
        database.engine.dispose()


@pytest.fixture
def migrator(settings: Settings) -> Iterator[Engine]:
    url = os.environ.get("TEST_MIGRATION_DATABASE_URL")
    if not url:
        pytest.fail("TEST_MIGRATION_DATABASE_URL is required for policy tests")
    migration = MigrationSettings(
        _env_file=None,
        app_env="test",
        supabase_issuer="https://project.example/auth/v1",
        migration_database_url=SecretStr(url),
    ).connection_url()
    runtime = settings.connection_url()
    if (runtime.host, runtime.port, runtime.database) != (
        migration.host,
        migration.port,
        migration.database,
    ):
        pytest.fail("Both test roles must target the same test database")
    engine = create_engine(migration, hide_parameters=True)
    try:
        yield engine
    finally:
        engine.dispose()


@pytest.fixture
def policy_table(migrator: Engine) -> Iterator[None]:
    # This table exists only for the policy contract test, never in app migrations.
    with migrator.begin() as conn:
        conn.execute(text("CREATE TABLE loadlens.rls_probe (owner_id uuid NOT NULL)"))
        conn.execute(text("ALTER TABLE loadlens.rls_probe ENABLE ROW LEVEL SECURITY"))
        conn.execute(text("ALTER TABLE loadlens.rls_probe FORCE ROW LEVEL SECURITY"))
        conn.execute(
            text("""
            CREATE POLICY probe_owner ON loadlens.rls_probe TO loadlens_runtime
            USING (owner_id = loadlens.actor_id()) WITH CHECK (owner_id = loadlens.actor_id())
        """)
        )
        conn.execute(text("GRANT SELECT, INSERT ON loadlens.rls_probe TO loadlens_runtime"))
    try:
        yield
    finally:
        with migrator.begin() as conn:
            conn.execute(text("DROP TABLE loadlens.rls_probe"))


type Headers = dict[str, str]


@pytest.fixture
def people(migrator: Engine, signed: Callable[..., str]) -> Iterator[list[Headers]]:
    ids = []
    headers = []
    with migrator.begin() as conn:
        for role in ["coach", "coach", "athlete", "athlete", "athlete"]:
            uid, sid = uuid4(), uuid4()
            ids.append(uid)
            params = {"id": uid, "sid": sid, "role": role}
            conn.execute(
                text(
                    """INSERT INTO auth.users(id,email,email_confirmed_at)
                    VALUES(:id,'user@example.org',now())"""
                ),
                params,
            )
            conn.execute(text("INSERT INTO auth.sessions(id,user_id) VALUES(:sid,:id)"), params)
            conn.execute(
                text("""INSERT INTO loadlens.profiles(id,display_name,role,status,minor)
                VALUES(:id,'Player',:role,'active',false)"""),
                params,
            )
            conn.execute(
                text(
                    "INSERT INTO loadlens.consents(profile_id,kind,version) VALUES(:id,'self','v1')"
                ),
                params,
            )
            headers.append({"Authorization": "Bearer " + signed(sub=str(uid), session_id=str(sid))})
    try:
        yield headers
    finally:
        with migrator.begin() as conn:
            # Clear team audit rows before deleting both ends of their profile references.
            conn.execute(text("DELETE FROM loadlens.teams WHERE owner_id=ANY(:ids)"), {"ids": ids})
            conn.execute(text("DELETE FROM auth.users WHERE id=ANY(:ids)"), {"ids": ids})
