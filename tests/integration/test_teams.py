import asyncio
from collections.abc import Callable, Iterator
from uuid import UUID, uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy import Engine, text
from sqlalchemy.exc import ProgrammingError

from app.core.config import Settings
from app.db.session import Database

pytestmark = [pytest.mark.integration, pytest.mark.anyio]
base = "/api/v1/teams"
team_data = {"name": "U18", "sport": "Cricket", "institution": "College"}
venue = {"name": "Pitch", "latitude": 6.8, "longitude": 80.1, "timezone": "Asia/Colombo"}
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
            conn.execute(text("DELETE FROM auth.users WHERE id=ANY(:ids)"), {"ids": ids})


async def create(client: AsyncClient, coach: Headers) -> str:
    response = await client.post(base, json=team_data, headers=coach)
    assert response.status_code == 201, response.text
    return base + "/" + str(response.json()["id"])


async def issue(client: AsyncClient, path: str, coach: Headers) -> dict[str, str]:
    response = await client.post(path + "/invitations", headers=coach, json={"expires_in_hours": 2})
    assert response.status_code == 201, response.text
    return dict(response.json())


async def test_invites(client: AsyncClient, people: list[Headers], migrator: Engine) -> None:
    coach, _, athlete, *_ = people
    path = await create(client, coach)
    assert (await client.get(path, headers=coach)).json()["athlete_limit"] == 25
    invitation = await issue(client, path, coach)
    listed = await client.get(path + "/invitations", headers=coach)
    assert listed.status_code == 200 and invitation["code"] not in listed.text
    assert "digest" not in listed.text
    assert (
        await client.delete(path + "/invitations/" + invitation["id"], headers=coach)
    ).status_code == 204
    expired = await issue(client, path, coach)
    with migrator.begin() as conn:
        conn.execute(
            text("UPDATE loadlens.team_invitations SET expires_at=now() WHERE id=:id"),
            {"id": expired["id"]},
        )
    for code in [expired["code"], invitation["code"], "fake", "A" * 32]:
        r = await client.post(base + "/join", json={"code": code}, headers=athlete)
        assert r.status_code == 404
    assert (await client.get(path + "/members", headers=coach)).json() == []


async def test_lifecycle(client: AsyncClient, people: list[Headers], migrator: Engine) -> None:
    coach, _, athlete, second, _ = people
    path = await create(client, coach)
    invitation = await issue(client, path, coach)
    join = {"link": invitation["link"]}
    assert (await client.post(base + "/join", json=join, headers=coach)).status_code == 403
    for user in (athlete, second):
        r = await client.post(base + "/join", json=join, headers=user)
        assert r.status_code == 200, r.text
    assert (await client.post(base + "/join", json=join, headers=athlete)).status_code == 409
    members = path + "/members"
    own = (await client.get(members, headers=athlete)).json()
    assert len(own) == 1
    assert len((await client.get(members, headers=coach)).json()) == 2
    assert (await client.delete(members + "/me", headers=athlete)).status_code == 204
    assert (await client.get(members, headers=athlete)).json()[0]["status"] == "left"
    assert (await client.post(base + "/join", json=join, headers=athlete)).status_code == 200
    assert (
        await client.delete(members + "/" + own[0]["athlete_id"], headers=coach)
    ).status_code == 204
    assert (await client.post(base + "/join", json=join, headers=athlete)).status_code == 403
    assert (await client.delete(path, headers=coach)).status_code == 204
    assert (await client.get(path, headers=second)).status_code == 404
    assert (await client.post(base + "/join", json=join, headers=athlete)).status_code == 404
    with migrator.connect() as conn:
        events = conn.scalars(
            text("SELECT status FROM loadlens.membership_events WHERE team_id=:team ORDER BY id"),
            {"team": path.split("/")[-1]},
        ).all()
        assert events == ["active", "active", "left", "active", "removed", "archived"]


async def test_capacity_race(
    client: AsyncClient, people: list[Headers], settings: Settings
) -> None:
    settings.free_team_athlete_limit = 1
    coach = people[0]
    path = await create(client, coach)
    codes = [await issue(client, path, coach) for _ in people[2:]]
    replies = await asyncio.gather(
        *(
            client.post(base + "/join", headers=user, json={"code": invite["code"]})
            for user, invite in zip(people[2:], codes, strict=True)
        )
    )
    assert sorted(r.status_code for r in replies) == [200, 409, 409]
    assert len((await client.get(path + "/members", headers=coach)).json()) == 1


async def test_team_context(client: AsyncClient, people: list[Headers], database: Database) -> None:
    owner, rival, athlete, outsider, _ = people
    first = await create(client, owner)
    second = await create(client, rival)
    other = (await client.get(second, headers=rival)).json()["owner_id"]
    assert (await client.post(base, headers=athlete, json=team_data)).status_code == 403
    assert (await client.patch(first, headers=rival, json={"name": "X"})).status_code == 404
    assert (await client.patch(first, headers=owner, json={"name": "XI"})).json()["name"] == "XI"
    assert (await client.delete(first, headers=rival)).status_code == 404
    for suffix in ["", "/members", "/venues", "/invitations"]:
        assert (await client.get(first + suffix, headers=rival)).status_code == 404
    for path, coach in [(first, owner), (second, rival)]:
        invite = await issue(client, path, coach)
        assert (
            await client.post(base + "/join", headers=athlete, json={"code": invite["code"]})
        ).status_code == 200
    assert len((await client.get(base, headers=athlete)).json()) == 2
    assert (await client.get(base, headers=outsider)).json() == []
    assert (await client.get(first + "/invitations", headers=athlete)).status_code == 403
    url = first + "/venues"
    response = await client.post(url, json=venue, headers=owner)
    assert response.status_code == 201, response.text
    vid = response.json()["id"]
    assert (await client.get(url, headers=athlete)).json() == [response.json()]
    assert (await client.delete(second + "/venues/" + vid, headers=rival)).status_code == 404
    assert (
        await client.patch(url + "/" + vid, headers=owner, json={"latitude": 91})
    ).status_code == 422
    assert (await client.patch(url + "/" + vid, headers=owner, json={"name": "A"})).json()[
        "name"
    ] == "A"
    assert (await client.delete(url + "/" + vid, headers=owner)).status_code == 204
    with database.session(UUID(other)) as session:
        assert (
            session.scalar(
                text("SELECT count(*) FROM loadlens.teams WHERE id=:id"),
                {"id": first.split("/")[-1]},
            )
            == 0
        )
    with pytest.raises(ProgrammingError), database.session(UUID(other)) as session:
        session.execute(text("SELECT digest FROM loadlens.team_invitations"))


async def test_dashboard_rotation_and_coach_visibility(
    client: AsyncClient, people: list[Headers]
) -> None:
    coach, other, athlete, *_ = people
    path = await create(client, coach)
    old = await issue(client, path, coach)
    endpoint = path + "/invitations"
    rotate = {"replace_active": True}
    assert (await client.post(endpoint, headers=other, json=rotate)).status_code == 404
    fresh = await client.post(endpoint, headers=coach, json=rotate)
    assert fresh.status_code == 201
    join = base + "/join"
    invalid = await client.post(join, headers=athlete, json={"code": old["code"]})
    assert invalid.status_code == 404
    assert (await client.get(path, headers=athlete)).status_code == 404
    joined = await client.post(join, headers=athlete, json={"link": fresh.json()["link"]})
    assert joined.status_code == 200
    assert (await client.get(path, headers=athlete)).json()["coach_name"] == "Player"
    member = (await client.get(path + "/members", headers=coach)).json()[0]
    assert set(member) == {"athlete_id", "display_name", "status", "updated_at"}
    assert (await client.delete(path + "/members/me", headers=athlete)).status_code == 204
    assert (await client.get(path, headers=athlete)).status_code == 404


async def test_duplicate_race_and_last_seat_reuse(
    client: AsyncClient, people: list[Headers], settings: Settings, migrator: Engine
) -> None:
    settings.free_team_athlete_limit = 1
    owner, _, athlete, other, _ = people
    path = await create(client, owner)
    invite = await issue(client, path, owner)
    body = {"code": invite["code"]}
    replies = await asyncio.gather(
        *(client.post(base + "/join", headers=athlete, json=body) for _ in range(3))
    )
    assert sorted(r.status_code for r in replies) == [200, 409, 409]
    assert (await client.delete(path + "/members/me", headers=athlete)).status_code == 204
    assert (await client.post(base + "/join", headers=other, json=body)).status_code == 200
    with migrator.connect() as conn:
        rows = conn.execute(
            text("""SELECT actor_id, athlete_id, status FROM loadlens.membership_events
            WHERE team_id=:id ORDER BY id"""),
            {"id": path.split("/")[-1]},
        ).all()
        assert [row.status for row in rows] == ["active", "left", "active"]
        assert all(row.actor_id == row.athlete_id for row in rows)


async def test_foreign_resources_and_validation(client: AsyncClient, people: list[Headers]) -> None:
    coach, other, athlete, *_ = people
    path = await create(client, coach)
    another = await create(client, coach)
    invitation = await issue(client, path, coach)
    for endpoint, headers in [(another, coach), (path, other)]:
        denied = await client.delete(endpoint + "/invitations/" + invitation["id"], headers=headers)
        assert denied.status_code == 404
    assert (
        await client.patch(path, json={"athlete_limit": 1000}, headers=coach)
    ).status_code == 422
    assert (
        await client.post(path + "/venues", json={**venue, "timezone": "bad"}, headers=coach)
    ).status_code == 422
    wrong_origin = invitation["link"].replace("/join#", ".bad/join#")
    assert (
        await client.post(base + "/join", headers=athlete, json={"link": wrong_origin})
    ).status_code == 404
    result = await client.post(base + "/join", headers=athlete, json={"code": invitation["code"]})
    assert result.status_code == 200
    member = (await client.get(path + "/members", headers=coach)).json()[0]
    for endpoint, headers in [(another, coach), (path, other)]:
        denied = await client.delete(endpoint + "/members/" + member["athlete_id"], headers=headers)
        assert denied.status_code == 404
    assert (await client.get(path, headers=athlete)).status_code == 200
