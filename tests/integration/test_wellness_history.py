import asyncio
from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy import Engine, text
from sqlalchemy.exc import IntegrityError

from app.db.session import Database
from app.modules.wellness_logs import service
from tests.integration.test_teams import Headers, base, create, issue

pytestmark = [pytest.mark.anyio, pytest.mark.integration]
url = "/api/v1/wellness-logs"
today = url + "/today"


def payload(day: str, **changes: object) -> dict[str, object]:
    return {
        "wellness_date": day,
        "idempotency_id": str(uuid4()),
        "sleep_quality": 5,
        "muscle_soreness": 1,
        "fatigue": 2,
        "stress": 4,
        "mood": 3,
        "notes": "private",
        **changes,
    }


async def test_daily_record(client: AsyncClient, people: list[Headers], migrator: Engine) -> None:
    athlete, other = people[2:4]
    missing = (await client.get(today, headers=athlete)).json()
    assert missing["record"] is None
    day = missing["wellness_date"]
    data = payload(day)
    replies = await asyncio.gather(
        *(client.post(url, headers=athlete, json=data) for _ in range(3))
    )
    assert sorted(r.status_code for r in replies) == [200, 200, 201]
    first = replies[0].json()
    assert all(r.json() == first for r in replies)
    assert first["normalized"] == {
        "sleep_quality": 100,
        "muscle_soreness": 100,
        "fatigue": 75,
        "stress": 25,
        "mood": 50,
    }
    assert (await client.post(url, headers=athlete, json={**data, "mood": 5})).status_code == 409
    edit = await client.post(url, headers=athlete, json=payload(day, mood=1))
    assert edit.status_code == 200
    assert edit.json()["id"] == first["id"]
    assert edit.json()["normalized"]["mood"] == 0
    assert edit.json()["updated_at"] > first["updated_at"]
    assert (await client.post(url, headers=athlete, json=data)).json() == edit.json()
    assert (await client.get(today, headers=athlete)).json()["record"] == edit.json()
    assert (await client.get(url, headers=athlete)).json()["total"] == 1
    assert (await client.get(url, headers=other)).json()["items"] == []
    assert (await client.post(url, headers=other, json=data)).status_code == 201
    with pytest.raises(IntegrityError) as exc, migrator.begin() as conn:
        conn.execute(
            text("""INSERT INTO loadlens.wellness_logs
          (id,athlete_id,wellness_date,sleep_quality,muscle_soreness,fatigue,stress,mood,idempotency_id)
          VALUES(:id,:athlete,:day,3,3,3,3,3,:key)"""),
            {"id": uuid4(), "athlete": first["athlete_id"], "day": day, "key": uuid4()},
        )
    assert "uq_wellness_day" in str(exc.value.orig)


async def test_midnight(
    client: AsyncClient, people: list[Headers], monkeypatch: pytest.MonkeyPatch
) -> None:
    athlete, other = people[2:4]
    instant = datetime(2026, 1, 1, 18, 29, 59, tzinfo=UTC)

    class Clock(datetime):
        @classmethod
        def now(cls, tz: object = None) -> "Clock":
            return cls.fromisoformat(instant.isoformat())

    monkeypatch.setattr(service, "datetime", Clock)
    assert (
        await client.patch("/api/v1/users/me", headers=other, json={"timezone": "America/New_York"})
    ).status_code == 200
    first = "2026-01-01"
    second = "2026-01-02"
    data = payload(first)
    assert (await client.post(url, headers=athlete, json=payload(second))).status_code == 422
    assert (await client.post(url, headers=athlete, json=data)).status_code == 201
    instant = instant.replace(minute=30, second=0)
    assert (await client.get(today, headers=athlete)).json() == {
        "wellness_date": second,
        "record": None,
    }
    assert (await client.get(today, headers=other)).json()["wellness_date"] == first
    assert (await client.post(url, headers=athlete, json=payload(first))).status_code == 422
    assert (await client.post(url, headers=athlete, json=data)).status_code == 200
    assert (await client.post(url, headers=athlete, json=payload(second))).status_code == 201
    page = (await client.get(url, params={"start": first, "until": second}, headers=athlete)).json()
    assert page["total"] == 1 and page["items"][0]["wellness_date"] == first
    assert (await client.get(url + "?limit=1", headers=athlete)).json()["items"][0][
        "wellness_date"
    ] == second
    for query in ["start=2026-02-30", "until=20260101", f"start={second}&until={first}"]:
        assert (await client.get(url + "?" + query, headers=athlete)).status_code == 422


async def test_sharing(client: AsyncClient, people: list[Headers], database: Database) -> None:
    owner, rival, athlete, other, _ = people
    team = await create(client, owner)
    team_id = team.split("/")[-1]
    query = url + "?team_id=" + team_id
    day = (await client.get(today, headers=athlete)).json()["wellness_date"]
    data = payload(day, shared_team_id=team_id)
    assert (await client.get(url)).status_code == 401
    assert (await client.post(url, json=data, headers=owner)).status_code == 403
    assert (await client.get(today, headers=owner)).status_code == 403
    assert (await client.get(url, headers=owner)).status_code == 422
    assert (await client.post(url, json=data, headers=athlete)).status_code == 404
    invite = await issue(client, team, owner)
    code = {"code": invite["code"]}
    for user in [athlete, other]:
        assert (await client.post(base + "/join", headers=user, json=code)).status_code == 200
    assert (await client.post(url, headers=athlete, json=payload(day))).status_code == 201
    assert (await client.get(query, headers=owner)).json()["items"] == []
    assert (await client.post(url, headers=athlete, json=data)).status_code == 200
    assert (await client.get(query, headers=rival)).status_code == 404
    assert (await client.get(query, headers=other)).status_code == 422
    shared = (await client.get(query, headers=owner)).json()["items"]
    assert len(shared) == 1 and shared[0]["normalized"]["stress"] == 25
    assert not {"notes", "idempotency_id", "id", "created_at", "updated_at"} & shared[0].keys()
    owner_id = (await client.get(team, headers=owner)).json()["owner_id"]
    with database.session(UUID(owner_id)) as session:
        assert session.scalar(text("SELECT count(*) FROM loadlens.wellness_logs")) == 0
    assert (await client.delete(url + "/sharing/" + team_id, headers=athlete)).status_code == 204
    assert (await client.post(url, headers=athlete, json=data)).json()["shared_team_id"] is None
    assert (await client.get(query, headers=owner)).json()["items"] == []
    again = payload(day, shared_team_id=team_id)
    assert (await client.post(url, headers=athlete, json=again)).status_code == 200
    assert (await client.delete(team + "/members/me", headers=athlete)).status_code == 204
    assert (await client.get(query, headers=owner)).json()["items"] == []
    assert (await client.post(base + "/join", headers=athlete, json=code)).status_code == 200
    assert (await client.get(query, headers=owner)).json()["items"] == []


async def test_check_in_validation(client: AsyncClient, people: list[Headers]) -> None:
    athlete = people[2]
    day = (await client.get(today, headers=athlete)).json()["wellness_date"]
    for changes in [
        {"wellness_date": "2026-02-30"},
        {"wellness_date": day + "T00:00:00Z"},
        {"wellness_date": 0},
        {"sleep_quality": "5"},
        {"stress": True},
        {"notes": "a" * 1001},
        {"athlete_id": str(uuid4())},
        {"normalized": {}},
    ]:
        result = await client.post(url, headers=athlete, json={**payload(day), **changes})
        assert result.status_code == 422
    assert (await client.get(today, headers=athlete)).json()["record"] is None


async def test_consent_withdrawal(
    client: AsyncClient, people: list[Headers], migrator: Engine
) -> None:
    owner, _, athlete, *_ = people
    team = await create(client, owner)
    team_id = team.split("/")[-1]
    invite = await issue(client, team, owner)
    assert (
        await client.post(base + "/join", headers=athlete, json={"code": invite["code"]})
    ).status_code == 200
    day = (await client.get(today, headers=athlete)).json()["wellness_date"]
    log = await client.post(url, headers=athlete, json=payload(day, shared_team_id=team_id))
    query = url + "?team_id=" + team_id
    assert (await client.get(query, headers=owner)).json()["total"] == 1
    with migrator.begin() as conn:
        conn.execute(
            text("DELETE FROM loadlens.consents WHERE profile_id=:id"),
            {"id": log.json()["athlete_id"]},
        )
    assert (await client.get(query, headers=owner)).json()["total"] == 0
    assert (await client.get(today, headers=athlete)).status_code == 403
