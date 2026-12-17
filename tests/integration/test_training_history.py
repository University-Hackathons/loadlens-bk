import asyncio
from uuid import UUID, uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy import Engine, text

from app.db.session import Database
from tests.integration.test_teams import Headers, base, create, issue

pytestmark = [pytest.mark.integration, pytest.mark.anyio]
url = "/api/v1/training-logs"


def payload(**overrides: object) -> dict[str, object]:
    return {
        "idempotency_id": str(uuid4()),
        "session_at": "2025-04-01T06:00:00+05:30",
        "duration_minutes": 42,
        "activity": "practice",
        "rpe": 7,
        "notes": "private",
        **overrides,
    }


async def test_sync(client: AsyncClient, people: list[Headers]) -> None:
    athlete, other = people[2:4]
    data = payload()
    replies = await asyncio.gather(
        *(client.post(url, headers=athlete, json=data) for _ in range(3))
    )
    assert sorted(r.status_code for r in replies) == [200, 200, 201]
    log = replies[0].json()
    assert all(r.json() == log for r in replies)
    assert log["session_load"] == 294 and log["session_at"] == "2025-04-01T00:30:00Z"
    path = url + "/" + log["id"]
    assert (await client.post(url, headers=other, json=data)).status_code == 201
    assert (await client.post(url, headers=athlete, json={**data, "rpe": 3})).status_code == 409
    for patch, expected in [
        ({"rpe": 0}, 0),
        ({"duration_minutes": 720, "rpe": 10}, 7200),
        ({"duration_minutes": 1}, 10),
    ]:
        edited = await client.patch(path, headers=athlete, json=patch)
        assert edited.json()["session_load"] == expected
        assert edited.json()["updated_at"] > log["updated_at"]
    assert (await client.post(url, headers=athlete, json=data)).json()["session_load"] == 10
    assert (await client.delete(path, headers=athlete)).status_code == 204
    assert (await client.get(path, headers=athlete)).status_code == 404
    assert (await client.post(url, headers=athlete, json=data)).status_code == 409
    assert (await client.get(url, headers=athlete)).json()["items"] == []


async def test_history(client: AsyncClient, people: list[Headers]) -> None:
    athlete = people[2]
    for hour in ["05", "06", "06", "07"]:
        data = payload(session_at=f"2025-04-01T{hour}:00:00Z")
        assert (await client.post(url, headers=athlete, json=data)).status_code == 201
    filters: dict[str, str | int] = {
        "start": "2025-04-01T06:00:00Z",
        "until": "2025-04-01T07:00:00Z",
        "limit": "1",
    }
    first = (await client.get(url, headers=athlete, params=filters)).json()
    second = (await client.get(url, headers=athlete, params={**filters, "offset": 1})).json()
    assert first["total"] == second["total"] == 2
    assert first["items"][0]["id"] != second["items"][0]["id"]
    assert (await client.get(url + "?activity=other", headers=athlete)).json()["items"] == []
    for query in [
        "limit=0",
        "limit=101",
        "offset=-1",
        "start=2025-01-01",
        "start=2025-04-01T00:00:00Z&until=2025-03-01T00:00:00Z",
    ]:
        assert (await client.get(url + "?" + query, headers=athlete)).status_code == 422


async def test_permissions(client: AsyncClient, people: list[Headers], database: Database) -> None:
    coach, rival, athlete, other, _ = people
    team = await create(client, coach)
    team_id = team.split("/")[-1]
    data = payload(team_id=team_id)
    assert (await client.post(url, json=data)).status_code == 401
    assert (await client.post(url, headers=coach, json=data)).status_code == 403
    assert (await client.post(url, headers=athlete, json=data)).status_code == 404
    invite = await issue(client, team, coach)
    for user in (athlete, other):
        assert (
            await client.post(base + "/join", headers=user, json={"code": invite["code"]})
        ).status_code == 200
    log = (await client.post(url, headers=athlete, json=data)).json()
    path = url + "/" + log["id"]
    personal = (await client.post(url, headers=athlete, json=payload())).json()
    query = "?team_id=" + team_id
    assert (await client.get(url, headers=coach)).status_code == 422
    assert (await client.get(url + query, headers=rival)).status_code == 404
    assert (await client.get(path + query, headers=rival)).status_code == 404
    assert (await client.get(path, headers=other)).status_code == 404
    assert (await client.get(url + "/" + personal["id"] + query, headers=coach)).status_code == 404
    shown = (await client.get(path + query, headers=coach)).json()
    assert shown["session_load"] == 294
    assert not {"notes", "idempotency_id", "planned_session_id", "submission_hash"} & shown.keys()
    assert (await client.get(url + query, headers=coach)).json()["items"] == [shown]
    for headers, status in [(other, 404), (coach, 403)]:
        assert (await client.patch(path, headers=headers, json={"rpe": 1})).status_code == status
        assert (await client.delete(path, headers=headers)).status_code == status
    owner = (await client.get(team, headers=coach)).json()["owner_id"]
    with database.session(UUID(owner)) as session:
        assert session.scalar(text("SELECT count(*) FROM loadlens.training_logs")) == 0
    assert (await client.delete(team + "/members/me", headers=athlete)).status_code == 204
    assert (await client.get(path + query, headers=coach)).status_code == 404
    assert (await client.get(path, headers=athlete)).status_code == 200
    assert (await client.patch(path, headers=athlete, json={"team_id": team_id})).status_code == 404
    assert (await client.patch(path, headers=athlete, json={"team_id": None})).status_code == 200


async def test_planned_session_scope(
    client: AsyncClient, people: list[Headers], migrator: Engine
) -> None:
    athlete, other = people[2:4]
    athlete_id = (await client.get("/api/v1/auth/me", headers=athlete)).json()["id"]
    with migrator.begin() as conn:
        plan_id = str(uuid4())
        conn.execute(
            text("""INSERT INTO loadlens.planned_sessions (id, athlete_id, title, session_at)
                    VALUES (:id, :athlete, 'Morning practice', '2025-04-01T06:00:00Z')"""),
            {"id": plan_id, "athlete": athlete_id},
        )
    plans_endpoint = url + "/planned-sessions"
    listed = (await client.get(plans_endpoint, headers=athlete)).json()
    assert [row["id"] for row in listed] == [plan_id]
    assert (await client.get(plans_endpoint, headers=other)).json() == []
    data = payload(planned_session_id=plan_id)
    assert (await client.post(url, headers=other, json=data)).status_code == 422
    log = await client.post(url, headers=athlete, json=data)
    assert log.status_code == 201, log.text
    assert log.json()["planned_session_id"] == plan_id

    path = url + "/" + log.json()["id"]
    assert (
        await client.patch(path, headers=athlete, json={"planned_session_id": None})
    ).status_code == 200
    assert (
        await client.patch(path, headers=athlete, json={"planned_session_id": plan_id})
    ).status_code == 200
    foreign = (await client.post(url, headers=other, json=payload())).json()
    assert (
        await client.patch(
            url + "/" + foreign["id"], headers=other, json={"planned_session_id": plan_id}
        )
    ).status_code == 422
