from datetime import date, datetime, timedelta
from uuid import uuid4

import pytest
from fastapi import FastAPI
from httpx import AsyncClient
from sqlalchemy import Engine, event, text

from tests.integration.test_teams import Headers, base, create, issue
from tests.integration.test_training_history import payload
from tests.integration.test_wellness_history import payload as check_in

pytestmark = [pytest.mark.integration, pytest.mark.anyio]
url = "/api/v1/dashboard/athlete"


async def test_empty_and_incomplete(client: AsyncClient, people: list[Headers]) -> None:
    athlete = people[2]
    response = await client.get(url, headers=athlete)
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    data = response.json()
    assert data["profile"]["role"] == "athlete"
    assert data["memberships"] == data["recent_training_logs"] == data["upcoming_sessions"] == []
    assert data["unread_notification_count"] == {
        "status": "unavailable",
        "reason": "not_implemented",
        "value": None,
    }
    assert data["readiness"]["status"] == "INSUFFICIENT_DATA"
    assert data["weekly_training_load"]["status"] == "insufficient_data"
    assert data["weekly_training_load"]["value"] is None
    assert data["analytics"]["data_quality"]["training_state"] == "missing"
    assert data["logging_completeness"]["training"]["value"] == 0
    day = data["analytics"]["day"]
    assert data["wellness_today"] == {"wellness_date": day, "completed": False}
    assert [point["day"] for point in data["trends"]] == [
        (date.fromisoformat(day) - timedelta(days=offset)).isoformat()
        for offset in range(13, -1, -1)
    ]
    for point in data["trends"]:
        assert all(
            point[metric]["value"] is None
            for metric in ("acute_ewma", "chronic_ewma", "wellness_score")
        )
    assert (
        await client.post("/api/v1/wellness-logs", headers=athlete, json=check_in(day))
    ).status_code == 201
    assert (
        await client.post("/api/v1/analytics/rest-days", headers=athlete, json={"day": day})
    ).status_code == 204
    updated = (await client.get(url, headers=athlete)).json()
    assert updated["wellness_today"]["completed"]
    assert updated["analytics"]["daily_load"]["value"] == 0
    assert updated["analytics"]["data_quality"]["training_state"] == "rest"
    assert updated["weekly_training_load"]["value"] is None
    assert updated["logging_completeness"]["wellness"]["value"] == pytest.approx(100 / 7)
    assert updated["readiness"]["status"] == "INSUFFICIENT_DATA"
    assert updated["readiness"]["data_completeness"]["today_wellness"]


async def test_established_athlete(
    client: AsyncClient, people: list[Headers], migrator: Engine
) -> None:
    coach, _, athlete, other, _ = people
    uid = (await client.get("/api/v1/auth/me", headers=athlete)).json()["id"]
    other_id = (await client.get("/api/v1/auth/me", headers=other)).json()["id"]
    active = []
    for i in range(4):
        path = await create(client, coach)
        invite = await issue(client, path, coach)
        assert (
            await client.post(base + "/join", headers=athlete, json={"code": invite["code"]})
        ).status_code == 200
        if i == 0:
            assert (await client.delete(path, headers=coach)).status_code == 204
        elif i == 1:
            assert (await client.delete(path + "/members/me", headers=athlete)).status_code == 204
        else:
            active.append(path.split("/")[-1])
    day = (await client.get("/api/v1/wellness-logs/today", headers=athlete)).json()["wellness_date"]
    with migrator.begin() as conn:
        params = {"id": uid, "day": date.fromisoformat(day)}
        conn.execute(
            text("""
          INSERT INTO loadlens.training_logs(id,athlete_id,session_at,activity,duration_minutes,
            rpe,idempotency_id,submission_hash,notes)
          SELECT gen_random_uuid(),:id,((:day - n) + time '08:00') AT TIME ZONE 'Asia/Colombo',
            'practice',30,4,gen_random_uuid(),'secret-hash','private note'
          FROM generate_series(1,28) n WHERE n%7 IN (1,3,5)
        """),
            params,
        )
        conn.execute(
            text("""
          INSERT INTO loadlens.rest_days(athlete_id,day)
          SELECT :id,:day-n FROM generate_series(0,28) n WHERE n%7 NOT IN (1,3,5)
        """),
            params,
        )
        conn.execute(
            text("""
          INSERT INTO loadlens.wellness_logs(id,athlete_id,wellness_date,sleep_quality,
            muscle_soreness,fatigue,stress,mood,idempotency_id)
          SELECT gen_random_uuid(),:id,:day-n,4,2,2,2,4,gen_random_uuid()
          FROM generate_series(0,7) n
        """),
            params,
        )
        conn.execute(
            text("""INSERT INTO loadlens.planned_sessions(id,athlete_id,title,session_at)
                VALUES(:id,:uid,:title,now()+:hours * interval '1 hour')"""),
            [{"id": uuid4(), "uid": uid, "title": f"Session {n}", "hours": n} for n in range(-1, 8)]
            + [{"id": uuid4(), "uid": other_id, "title": "Hidden", "hours": 1}],
        )
    assert (
        await client.post("/api/v1/training-logs", headers=other, json=payload())
    ).status_code == 201
    response = await client.get(url, headers=athlete)
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["profile"]["id"] == uid
    assert {team["team_id"] for team in data["memberships"]} == set(active)
    assert data["readiness"] == (await client.get("/api/v1/readiness/me", headers=athlete)).json()
    assert data["readiness"]["status"] == "GREEN"
    assert data["weekly_training_load"]["value"] == 360
    analytics = (await client.get("/api/v1/analytics/me", headers=athlete)).json()
    assert data["trends"][-1] == {
        key: analytics[key] for key in ("day", "acute_ewma", "chronic_ewma", "wellness_score")
    }
    assert data["trends"][-1]["wellness_score"]["value"] is not None
    assert data["analytics"] == {k: analytics[k] for k in data["analytics"]}
    assert [point["day"] for point in data["trends"]] == [
        (date.fromisoformat(day) - timedelta(days=n)).isoformat() for n in reversed(range(14))
    ]
    assert data["trends"][-1] == {k: analytics[k] for k in data["trends"][-1]}
    assert data["trends"][0]["wellness_score"]["value"] is None
    assert data["logging_completeness"]["training"]["value"] == 100
    assert data["logging_completeness"]["wellness"]["value"] == 100
    logs = data["recent_training_logs"]
    assert len(logs) == 5
    times = [datetime.fromisoformat(row["session_at"]) for row in logs]
    assert times == sorted(times, reverse=True)
    assert [plan["title"] for plan in data["upcoming_sessions"]] == [
        f"Session {n}" for n in range(1, 6)
    ]
    for private in ("secret-hash", "private note", "Hidden", "notes", "idempotency_id", other_id):
        assert private not in response.text


async def test_personal_access(
    client: AsyncClient, people: list[Headers], migrator: Engine
) -> None:
    coach, _, athlete, other, disabled = people
    assert (await client.get(url)).status_code == 401
    assert (await client.get(url, headers=coach)).status_code == 403
    other_id = (await client.get("/api/v1/auth/me", headers=other)).json()["id"]
    own = (await client.get(url, headers=athlete, params={"athlete_id": other_id})).json()
    assert own["profile"]["id"] != other_id
    disabled_id = (await client.get("/api/v1/auth/me", headers=disabled)).json()["id"]
    with migrator.begin() as conn:
        conn.execute(
            text("UPDATE loadlens.profiles SET status='disabled' WHERE id=:id"), {"id": disabled_id}
        )
        conn.execute(text("DELETE FROM loadlens.consents WHERE profile_id=:id"), {"id": other_id})
    for denied in (disabled, other):
        assert (await client.get(url, headers=denied)).status_code == 403


async def test_bounded_queries(
    app: FastAPI, client: AsyncClient, people: list[Headers], migrator: Engine
) -> None:
    coach, _, athlete, *_ = people
    db = app.state.database.engine
    statements: list[str] = []

    def capture(connection: object, cursor: object, statement: str, *args: object) -> None:
        statements.append(statement.lower())

    async def measure() -> int:
        statements.clear()
        event.listen(db, "before_cursor_execute", capture)
        try:
            response = await client.get(url, headers=athlete)
            assert response.status_code == 200
        finally:
            event.remove(db, "before_cursor_execute", capture)
        assert sum("from loadlens.analytics_snapshots" in q for q in statements) == 1
        assert sum("from loadlens.teams " in q for q in statements) == 1
        assert sum("from loadlens.planned_sessions" in q for q in statements) == 1
        assert sum("from loadlens.training_logs" in q and "order by" in q for q in statements) == 1
        assert all("submission_hash" not in q and ".notes" not in q for q in statements)
        return len(statements)

    cold = await measure()
    warm = await measure()
    for _ in range(6):
        path = await create(client, coach)
        invite = await issue(client, path, coach)
        assert (
            await client.post(base + "/join", headers=athlete, json={"code": invite["code"]})
        ).status_code == 200
        assert (
            await client.post("/api/v1/training-logs", headers=athlete, json=payload())
        ).status_code == 201
    uid = (await client.get("/api/v1/auth/me", headers=athlete)).json()["id"]
    with migrator.begin() as conn:
        conn.execute(
            text("""INSERT INTO loadlens.planned_sessions(id,athlete_id,title,session_at)
          SELECT gen_random_uuid(),:id,'Plan',now()+n*interval '1 day'
          FROM generate_series(1,12) n"""),
            {"id": uid},
        )
    assert await measure() == cold
    assert await measure() == warm
