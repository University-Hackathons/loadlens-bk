import asyncio
from collections.abc import Callable, Iterator
from typing import Annotated
from uuid import UUID, uuid4

import httpx
import pytest
from fastapi import Depends, FastAPI
from httpx import AsyncClient
from sqlalchemy import Engine, text
from sqlalchemy.exc import IntegrityError, ProgrammingError

from app.api.dependencies.authentication import Identity
from app.api.dependencies.authorization import RequestSession, require_roles
from app.db.session import Database
from app.jobs.accounts import review
from app.jobs.delete_account import finalize
from app.modules.accounts.models import Profile

pytestmark = [pytest.mark.integration, pytest.mark.anyio]
registration = {"display_name": "Student", "age_band": "18_plus", "accepted_policy": "v1"}
bootstrap = "/api/v1/auth/bootstrap"
me = "/api/v1/auth/me"
users = "/api/v1/users/me"


@pytest.fixture
def identity(
    migrator: Engine, client: AsyncClient, signed: Callable[..., str]
) -> Iterator[Identity]:
    user, sid = uuid4(), uuid4()
    with migrator.begin() as conn:
        conn.execute(
            text("""INSERT INTO auth.users(id,email,email_confirmed_at)
            VALUES (:id,'test@example.org',now())"""),
            {"id": user},
        )
        conn.execute(
            text("INSERT INTO auth.sessions(id,user_id) VALUES (:sid,:id)"),
            {"id": user, "sid": sid},
        )
    client.headers["Authorization"] = "Bearer " + signed(sub=str(user), session_id=str(sid))
    client.headers["X-Actor-ID"] = str(uuid4())
    try:
        yield Identity(user, sid)
    finally:
        with migrator.begin() as conn:
            # Isolated test database teardown only, under the transaction's exclusive lock.
            conn.execute(text("ALTER TABLE loadlens.profiles DISABLE TRIGGER protect_admin"))
            conn.execute(text("DELETE FROM auth.users WHERE id=:id"), {"id": user})
            conn.execute(text("ALTER TABLE loadlens.profiles ENABLE TRIGGER protect_admin"))


async def test_account(
    app: FastAPI, client: AsyncClient, identity: Identity, migrator: Engine, database: Database
) -> None:
    @app.get("/admin-test")
    def protected(
        profile: Annotated[Profile, Depends(require_roles("admin"))], session: RequestSession
    ) -> UUID:
        assert session.scalar(text("SELECT loadlens.actor_id()")) == profile.id
        return profile.id

    assert (await client.get(me)).status_code == 404
    assert (await client.post(bootstrap, json={**registration, "role": "admin"})).status_code == 422
    first = await client.post(bootstrap, json=registration)
    assert first.status_code == 200, first.text
    assert first.json()["id"] == str(identity.subject)
    assert first.json()["role"] == "athlete"
    assert (
        await client.post(bootstrap, json={**registration, "apply_for_coaching": True})
    ).json() == first.json()
    assert (await client.get("/admin-test")).status_code == 403
    for data in [{"role": "admin"}, {"id": str(uuid4())}, {"timezone": "bad"}, {"language": "xx"}]:
        assert (await client.patch(users, json=data)).status_code == 422
    changed = await client.patch(users, json={"language": "ta", "timezone": "UTC"})
    assert changed.json()["language"] == "ta"
    with database.session(uuid4()) as session:
        assert session.get(Profile, identity.subject) is None
        assert session.scalar(text("SELECT count(*) FROM loadlens.consents")) == 0
        assert not session.execute(
            text("UPDATE loadlens.profiles SET language='si' RETURNING id")
        ).all()
    with pytest.raises(ProgrammingError), database.session(identity.subject) as session:
        session.execute(text("UPDATE loadlens.profiles SET role='admin'"))
    with migrator.begin() as conn:
        review(conn, "admin", identity.subject)
    assert (await client.get("/admin-test")).status_code == 200
    with pytest.raises(IntegrityError), migrator.begin() as conn:
        review(conn, "disable", identity.subject)
    assert (await client.delete(users, headers={"X-Confirm-Deletion": "DELETE"})).status_code == 409
    assert (await client.get("/admin-test")).status_code == 200


@pytest.mark.parametrize("action", ["guardian", "coach"])
async def test_approval(
    action: str, client: AsyncClient, identity: Identity, migrator: Engine
) -> None:
    data = registration.copy()
    if action == "guardian":
        data["age_band"] = "under_18"
    response = await client.post(bootstrap, json={**data, "apply_for_coaching": action == "coach"})
    assert response.json()["status"] == "pending_" + action
    assert (await client.patch(users, json={"language": "si"})).status_code == 403
    with migrator.begin() as conn:
        review(conn, action, identity.subject, "ref-1")
    response = await client.patch(users, json={"language": "si"})
    assert response.status_code == 200
    assert response.json()["role"] == ("coach" if action == "coach" else "athlete")


async def test_deletion(client: AsyncClient, identity: Identity, migrator: Engine) -> None:
    params = {"id": identity.subject}
    with migrator.begin() as conn:
        conn.execute(text("UPDATE auth.users SET email_confirmed_at=NULL WHERE id=:id"), params)
    assert (await client.post(bootstrap, json=registration)).status_code == 403
    with migrator.begin() as conn:
        conn.execute(text("UPDATE auth.users SET email_confirmed_at=now() WHERE id=:id"), params)
        conn.execute(
            text("UPDATE auth.sessions SET created_at=now()-interval '1 day' WHERE user_id=:id"),
            params,
        )
    assert (await client.post(bootstrap, json=registration)).status_code == 200
    assert (await client.delete(users)).status_code == 422
    client.headers["X-Confirm-Deletion"] = "DELETE"
    assert (await client.delete(users)).status_code == 403
    with migrator.begin() as conn:
        conn.execute(text("UPDATE auth.sessions SET created_at=now() WHERE user_id=:id"), params)
    assert (await client.delete(users)).status_code == 202
    assert (await client.get(me)).status_code == 403
    assert (await client.post(bootstrap, json=registration)).status_code == 403
    with migrator.begin() as conn:
        conn.execute(text("DELETE FROM auth.users WHERE id=:id"), params)
        assert conn.scalar(text("SELECT count(*) FROM loadlens.profiles WHERE id=:id"), params) == 0
        assert (
            conn.scalar(text("SELECT count(*) FROM loadlens.consents WHERE profile_id=:id"), params)
            == 0
        )
    assert (await client.get(me)).status_code == 401


async def test_operator_deletion(identity: Identity, migrator: Engine) -> None:
    def provider(request: httpx.Request) -> httpx.Response:
        assert request.method == "DELETE"
        assert request.url.path == f"/auth/v1/admin/users/{identity.subject}"
        with migrator.begin() as conn:
            conn.execute(text("DELETE FROM auth.users WHERE id=:id"), {"id": identity.subject})
        return httpx.Response(200)

    with httpx.Client(
        base_url="https://project.example/auth/v1/", transport=httpx.MockTransport(provider)
    ) as api:
        with pytest.raises(ValueError, match="No pending"):
            finalize(migrator, identity.subject, api)
        with migrator.begin() as conn:
            conn.execute(
                text("""INSERT INTO loadlens.profiles
            (id,display_name,status,minor,deletion_requested_at)
            VALUES (:id,'Test','active',false,now())"""),
                {"id": identity.subject},
            )
        finalize(migrator, identity.subject, api)


async def test_concurrent_bootstrap(
    client: AsyncClient, identity: Identity, migrator: Engine
) -> None:
    responses = await asyncio.gather(*(client.post(bootstrap, json=registration) for _ in range(3)))
    assert all(r.status_code == 200 and r.json() == responses[0].json() for r in responses)
    with migrator.connect() as conn:
        assert (
            conn.scalar(
                text("SELECT count(*) FROM loadlens.consents WHERE profile_id=:id"),
                {"id": identity.subject},
            )
            == 1
        )


async def test_mismatched_session(
    client: AsyncClient, identity: Identity, signed: Callable[..., str]
) -> None:
    token = signed(sub=str(uuid4()), session_id=str(identity.session_id))
    response = await client.get(me, headers={"Authorization": "Bearer " + token})
    assert response.status_code == 401


async def test_workspace_access_and_language(client: AsyncClient, identity: Identity) -> None:
    data = {**registration, "language": "si"}
    assert (await client.post(bootstrap, json=data)).json()["language"] == "si"
    assert (await client.get(me + "?workspace=athlete")).status_code == 200
    assert (await client.get(me + "?workspace=admin")).status_code == 403
    assert (await client.get(me + "?workspace=coach")).status_code == 403
    assert (await client.post(bootstrap, json=registration)).json()["language"] == "si"


async def test_pending_language(client: AsyncClient, identity: Identity) -> None:
    data = {**registration, "apply_for_coaching": True, "language": "ta"}
    response = await client.post(bootstrap, json=data)
    assert response.json()["language"] == "ta"
    assert response.json()["status"] == "pending_coach"
    assert (await client.get(me + "?workspace=athlete")).status_code == 403
    assert (await client.get(me + "?workspace=coach")).status_code == 403
