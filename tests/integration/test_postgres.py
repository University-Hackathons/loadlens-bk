from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI
from httpx import AsyncClient
from sqlalchemy import Engine, text
from sqlalchemy.exc import ProgrammingError, SQLAlchemyError

from app.api.dependencies.authorization import authorized_actor_id
from app.api.dependencies.database import RequestSession
from app.db.session import Database

pytestmark = pytest.mark.integration


@pytest.mark.anyio
async def test_ready_against_postgres(client: AsyncClient) -> None:
    response = await client.get("/api/v1/ready")
    assert response.status_code == 200
    assert response.json() == {"status": "ready"}


def test_context_cleanup_after_commit_and_rollback(database: Database) -> None:
    actor = uuid4()
    with database.session(actor) as session:
        assert session.scalar(text("SELECT loadlens.actor_id()")) == actor
        pid = session.scalar(text("SELECT pg_backend_pid()"))
    with pytest.raises(RuntimeError), database.session(uuid4()) as session:
        assert session.scalar(text("SELECT pg_backend_pid()")) == pid
        raise RuntimeError("abort request")
    with database.engine.begin() as conn:
        assert conn.scalar(text("SELECT pg_backend_pid()")) == pid
        assert conn.scalar(text("SELECT loadlens.actor_id()")) is None


def test_runtime_cannot_create_tables(database: Database) -> None:
    with (
        pytest.raises(ProgrammingError, match="permission denied"),
        database.engine.begin() as conn,
    ):
        conn.execute(text("CREATE TABLE loadlens.forbidden (id integer)"))


def test_rejects_excessive_privilege(database: Database, migrator: Engine) -> None:
    assert database.ready()
    with migrator.begin() as conn:
        conn.execute(text("GRANT CREATE ON SCHEMA loadlens TO loadlens_runtime"))
    try:
        assert not database.ready()
        with (
            pytest.raises(SQLAlchemyError, match="security check failed"),
            database.session(uuid4()),
        ):
            pytest.fail("Unsafe connection was accepted")
    finally:
        with migrator.begin() as conn:
            conn.execute(text("REVOKE CREATE ON SCHEMA loadlens FROM loadlens_runtime"))
    assert database.ready()


@pytest.mark.usefixtures("policy_table")
def test_policy_isolates_rows_and_checks_writes(database: Database) -> None:
    first, second = uuid4(), uuid4()
    insert = text("INSERT INTO loadlens.rls_probe VALUES (:owner)")
    read = text("SELECT owner_id FROM loadlens.rls_probe")
    with database.session(first) as session:
        session.execute(insert, {"owner": first})
        assert session.scalars(read).all() == [first]
    with database.engine.begin() as conn:
        assert conn.scalars(read).all() == []
    with database.session(second) as session:
        assert session.scalars(read).all() == []
    with (
        pytest.raises(ProgrammingError, match="row-level security"),
        database.session(second) as session,
    ):
        session.execute(insert, {"owner": first})


@pytest.mark.usefixtures("policy_table")
def test_runtime_rejects_granted_table_without_rls(database: Database, migrator: Engine) -> None:
    assert database.ready()
    with migrator.begin() as conn:
        conn.execute(text("ALTER TABLE loadlens.rls_probe DISABLE ROW LEVEL SECURITY"))
    assert not database.ready()


@pytest.mark.anyio
async def test_request_uses_authorized_actor_only(app: FastAPI, client: AsyncClient) -> None:
    trusted = uuid4()
    app.dependency_overrides[authorized_actor_id] = lambda: trusted

    @app.get("/context-probe")
    def actor(session: RequestSession) -> UUID:
        current = session.scalar(text("SELECT loadlens.actor_id()"))
        assert isinstance(current, UUID)
        return current

    response = await client.get("/context-probe", headers={"X-Actor-ID": str(uuid4())})
    assert response.status_code == 200
    assert response.json() == str(trusted)
    assert (await client.get("/api/v1/ready")).status_code == 200
