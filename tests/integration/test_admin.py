import asyncio
from collections.abc import AsyncIterator
from datetime import datetime
from uuid import uuid4
from zoneinfo import ZoneInfo

import pytest
from httpx import AsyncClient
from sqlalchemy import Engine, text
from sqlalchemy.exc import IntegrityError, ProgrammingError

from app.db.session import Database
from app.jobs.accounts import review
from tests.integration.test_injuries import payload, root, subject
from tests.integration.test_teams import Headers, base, create, team_data
from tests.integration.test_wellness_history import payload as wellness
from tests.integration.test_wellness_history import url

pytestmark = [pytest.mark.integration, pytest.mark.anyio]
admin = "/api/v1/admin/"
actions = admin + "actions"


@pytest.fixture
async def operator(
    client: AsyncClient, people: list[Headers], migrator: Engine
) -> AsyncIterator[Headers]:
    uid = await subject(client, people[-1])
    with migrator.begin() as c:
        review(c, "admin", uid)
    try:
        yield people[-1]
    finally:
        with migrator.begin() as c:
            # Restore only this fixture's profiles under an exclusive test DB lock.
            c.execute(text("ALTER TABLE loadlens.profiles DISABLE TRIGGER protect_admin"))
            c.execute(text("UPDATE loadlens.profiles SET role='athlete' WHERE id=:id"), {"id": uid})
            c.execute(text("ALTER TABLE loadlens.profiles ENABLE TRIGGER protect_admin"))
            c.execute(
                text("UPDATE loadlens.platform_limits SET accounts=NULL, teams_per_coach=NULL")
            )
            c.execute(text("DELETE FROM loadlens.admin_events WHERE actor_id=:uid"), {"uid": uid})


async def test_privacy(
    client: AsyncClient,
    operator: Headers,
    people: list[Headers],
    database: Database,
    migrator: Engine,
) -> None:
    coach, _, athlete, *_ = people
    uid = await subject(client, operator)
    athlete_id = await subject(client, athlete)
    day = str(datetime.now(ZoneInfo("Asia/Colombo")).date())
    assert (
        await client.post(url, headers=athlete, json=wellness(day, notes="private"))
    ).status_code == 201
    assert (await client.post(root, headers=athlete, json=payload)).status_code == 201
    for path in (root, url, "/api/v1/reports/me"):
        assert (await client.get(path, headers=operator)).status_code == 403
    for route in ("stats", "audit", "users", "teams", "institutions"):
        for headers, status in (({}, 401), (athlete, 403), (coach, 403), (operator, 200)):
            r = await client.get(admin + route, headers=headers)
            assert r.status_code == status, r.text
            assert "private" not in r.text and "confidential" not in r.text
    with database.session(uid) as s:
        for table in ("wellness_logs", "injury_reports"):
            assert s.scalar(text(f"SELECT count(*) FROM loadlens.{table}")) == 0
    with database.session(athlete_id) as s:
        assert not s.scalar(text("SELECT count(*) FROM loadlens.admin_users"))
        assert not s.scalar(text("SELECT loadlens.admin_command('limits',NULL,NULL,NULL,1,1)"))
    with pytest.raises(ProgrammingError), database.session(uid) as s:
        s.execute(text("DELETE FROM loadlens.admin_events"))
    with pytest.raises(IntegrityError), migrator.begin() as c:
        c.execute(text("DELETE FROM auth.users WHERE id=:id"), {"id": uid})
    for actor, status in ((athlete, 403), (coach, 403), (operator, 409)):
        assert (
            await client.post(
                actions, headers=actor, json={"action": "suspend", "target": str(uid)}
            )
        ).status_code == status
    for body in [{"action": "admin"}, {"action": "approve", "role": "admin"}]:
        assert (
            await client.post(actions, headers=operator, json={**body, "target": str(uid)})
        ).status_code == 422


async def test_lifecycle(
    client: AsyncClient, operator: Headers, people: list[Headers], migrator: Engine
) -> None:
    a, b = people[2:4]
    uid, other = [str(await subject(client, h)) for h in (a, b)]
    with migrator.begin() as c:
        c.execute(
            text("UPDATE loadlens.profiles SET status='pending_coach' WHERE id IN (:a,:b)"),
            {"a": uid, "b": other},
        )

    async def act(action: str, target: str = uid) -> int:
        return (
            await client.post(actions, headers=operator, json={"action": action, "target": target})
        ).status_code

    users = await client.get(admin + "users?queue=pending_coach&limit=1", headers=operator)
    assert users.headers["X-Total-Count"] == "2" and len(users.json()) == 1
    assert sorted(await asyncio.gather(act("approve"), act("approve"))) == [204, 409]
    assert await act("reject", other) == 204
    assert (await client.get("/api/v1/auth/me", headers=b)).json()["role"] == "athlete"
    assert (await client.get("/api/v1/auth/me", headers=a)).json()["role"] == "coach"
    assert await act("suspend") == 204
    assert (await client.get(base, headers=a)).status_code == 403
    assert await act("reactivate") == 204
    assert (
        await client.delete("/api/v1/users/me", headers={**a, "X-Confirm-Deletion": "DELETE"})
    ).status_code == 202
    assert await act("reactivate") == 409
    assert await act("review_deletion") == 204
    assert await act("review_deletion") == 409
    rows = (
        await client.get(admin + "users?queue=deletion&review=reviewed", headers=operator)
    ).json()
    assert rows[0]["id"] == uid
    events = (await client.get(admin + "audit?search=" + uid, headers=operator)).json()
    assert [e["action"] for e in events] == ["review_deletion", "reactivate", "suspend", "approve"]


async def test_teams(
    client: AsyncClient, operator: Headers, people: list[Headers], migrator: Engine
) -> None:
    coach = people[0]

    async def act(action: str, **body: object) -> int:
        return (
            await client.post(actions, headers=operator, json={"action": action, **body})
        ).status_code

    assert await act("limits", accounts=5, teams_per_coach=1) == 204
    tid = (await create(client, coach)).split("/")[-1]
    assert (await client.post(base, headers=coach, json=team_data)).status_code == 409
    assert await act("create_institution", name="පාසල") == 204
    iid = (await client.get(admin + "institutions?status=active", headers=operator)).json()[0]["id"]
    assert await act("rename_institution", target=iid, name="பள்ளி") == 204
    assert await act("assign", target=tid, institution_id=iid) == 204
    assert await act("archive_institution", target=iid) == 409
    assert await act("team_limit", target=tid, athlete_limit=3) == 204
    assert (await client.get(base, headers=coach)).json()[0]["athlete_limit"] == 3
    assert await act("archive_team", target=tid) == 204
    assert await act("archive_institution", target=iid) == 204
    assert (await client.get(base, headers=coach)).json() == []
    with migrator.begin() as c:
        c.execute(text("DELETE FROM loadlens.institution_teams WHERE team_id=:id"), {"id": tid})
        c.execute(text("DELETE FROM loadlens.institutions WHERE id=:id"), {"id": iid})


async def test_consent_and_account_limit(
    client: AsyncClient, operator: Headers, people: list[Headers], migrator: Engine
) -> None:
    athlete = people[2]
    uid = await subject(client, athlete)
    with migrator.begin() as c:
        c.execute(text("DELETE FROM loadlens.profiles WHERE id=:id"), {"id": uid})

    async def cap(value: int) -> None:
        r = await client.post(
            actions,
            headers=operator,
            json={"action": "limits", "accounts": value, "teams_per_coach": None},
        )
        assert r.status_code == 204

    await cap(4)
    data = {"display_name": "A", "age_band": "under_18", "accepted_policy": "v1"}
    path = "/api/v1/auth/bootstrap"
    assert (await client.post(path, json=data, headers=athlete)).status_code == 409
    await cap(5)
    assert (await client.post(path, json=data, headers=athlete)).status_code == 200
    assert (await client.post(path, json=data, headers=athlete)).status_code == 200
    for action in ("approve", "reactivate"):
        assert (
            await client.post(
                actions, headers=operator, json={"action": action, "target": str(uid)}
            )
        ).status_code == 409
    evidence = str(uuid4())
    approval = {"action": "guardian", "target": str(uid), "evidence": evidence}
    assert (await client.post(actions, headers=operator, json=approval)).status_code == 204
    assert (await client.post(actions, headers=operator, json=approval)).status_code == 409
    r = await client.get(admin + "users?search=" + str(uid), headers=operator)
    assert r.json()[0]["consents"] == ["assent", "guardian"]
    assert (
        evidence not in r.text
        and evidence not in (await client.get(admin + "audit", headers=operator)).text
    )
    assert (await client.get(base, headers=athlete)).status_code == 200


async def test_concurrent_admin_deletion(
    client: AsyncClient, operator: Headers, people: list[Headers], migrator: Engine
) -> None:
    second = people[3]
    uid = await subject(client, second)
    with migrator.begin() as c:
        review(c, "admin", uid)
    try:
        responses = await asyncio.gather(
            *(
                client.delete(
                    "/api/v1/users/me", headers={**headers, "X-Confirm-Deletion": "DELETE"}
                )
                for headers in (second, operator)
            )
        )
        assert sorted(r.status_code for r in responses) == [202, 409]
        with migrator.begin() as c:
            assert (
                c.scalar(
                    text("""SELECT count(*) FROM loadlens.profiles WHERE role='admin'
                AND status='active' AND deletion_requested_at IS NULL""")
                )
                == 1
            )
    finally:
        with migrator.begin() as c:
            c.execute(
                text("UPDATE loadlens.profiles SET deletion_requested_at=NULL WHERE role='admin'")
            )
            c.execute(text("UPDATE loadlens.profiles SET role='athlete' WHERE id=:id"), {"id": uid})
