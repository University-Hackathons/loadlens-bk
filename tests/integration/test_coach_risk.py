from datetime import date, timedelta
from uuid import UUID

import pytest
from fastapi import FastAPI
from httpx import AsyncClient
from sqlalchemy import Engine, event, text

from app.db.session import Database
from tests.integration.test_teams import Headers, base, create, issue
from tests.integration.test_wellness_history import payload
from tests.integration.test_wellness_history import url as wellness

pytestmark = [pytest.mark.integration, pytest.mark.anyio]


async def join(client: AsyncClient, team: str, coach: Headers, athlete: Headers) -> str:
    invite = await issue(client, team, coach)
    assert (
        await client.post(base + "/join", headers=athlete, json={"code": invite["code"]})
    ).status_code == 200
    return str((await client.get("/api/v1/auth/me", headers=athlete)).json()["id"])


async def test_empty_and_permissions(client: AsyncClient, people: list[Headers]) -> None:
    coach, rival, athlete, *_ = people
    dashboard = await create(client, coach) + "/dashboard"
    for suffix in ("", "/counts", "/athletes", "/compliance"):
        path = dashboard + suffix
        assert (await client.get(path)).status_code == 401
        assert (await client.get(path, headers=rival)).status_code == 404
        assert (await client.get(path, headers=athlete)).status_code == 403
        result = (await client.get(path, headers=coach)).json()
        assert result["total"] == 0
    result = (await client.get(dashboard + "/athletes", headers=coach)).json()
    assert result["items"] == [] and set(result["counts"].values()) == {0}
    assert result["training_percent"] is result["wellness_percent"] is None
    for query in ("limit=101", "offset=-1", "date=0001-01-01", "date=2999-01-01", "status=blue"):
        assert (
            await client.get(dashboard + "/athletes?" + query, headers=coach)
        ).status_code == 422


async def test_privacy_and_actions(
    client: AsyncClient, people: list[Headers], database: Database, migrator: Engine
) -> None:
    coach, rival, athlete, *_ = people
    team = await create(client, coach)
    other = await create(client, coach)
    uid = await join(client, team, coach, athlete)
    detail = team + "/dashboard/athletes/" + uid
    alternate = other + "/dashboard/athletes/" + uid
    note = {"kind": "adjustment", "note": "Shorten practice"}
    for path, actor in ((alternate, coach), (detail, rival)):
        for suffix in ("", "/history", "/actions"):
            assert (await client.get(path + suffix, headers=actor)).status_code == 404
        assert (await client.post(path + "/actions", headers=actor, json=note)).status_code == 404
    await join(client, other, coach, athlete)
    tid = team.split("/")[-1]
    day = (await client.get(wellness + "/today", headers=athlete)).json()["wellness_date"]
    data = payload(day, shared_team_id=tid, notes="confidential")
    assert (await client.post(wellness, headers=athlete, json=data)).status_code == 201
    assert (await client.post(wellness, headers=coach, json=data)).status_code == 403
    result = await client.get(detail, headers=coach)
    assert "confidential" not in result.text and result.json()["wellness"]["sleep_quality"] == 5
    assert len(result.json()["trends"]) == 14
    assert (await client.get(alternate, headers=coach)).json()["wellness"] is None
    assert (
        await client.post(detail + "/actions", headers=coach, json={**note, "note": " "})
    ).status_code == 422
    for item in (note, {"kind": "follow_up", "note": "Discuss tomorrow", "follow_up_date": day}):
        assert (await client.post(detail + "/actions", headers=coach, json=item)).status_code == 201
    assert (await client.get(detail + "/actions?offset=1", headers=coach)).json()[0][
        "kind"
    ] == "adjustment"
    assert (await client.get(alternate + "/actions", headers=coach)).json() == []
    for actor in (rival, athlete):
        actor_id = (await client.get("/api/v1/auth/me", headers=actor)).json()["id"]
        with database.session(UUID(actor_id)) as session:
            assert session.scalar(text("SELECT count(*) FROM loadlens.coach_risk_actions")) == 0
    await client.delete(wellness + "/sharing/" + tid, headers=athlete)
    assert (await client.get(detail, headers=coach)).json()["wellness"] is None
    history = (await client.get(detail + "/history?start=" + day, headers=coach)).json()
    assert history["items"][0]["metrics"]["wellness_score"]["value"] is None
    await client.delete(team + "/members/me", headers=athlete)
    assert (await client.get(detail, headers=coach)).status_code == 404
    await join(client, team, coach, athlete)
    assert (await client.get(detail + "/actions", headers=coach)).json() == []
    with migrator.begin() as conn:
        conn.execute(text("DELETE FROM loadlens.consents WHERE profile_id=:id"), {"id": uid})
    hidden = await client.get(team + "/dashboard/athletes", headers=coach)
    assert hidden.status_code == 200
    assert hidden.json()["squad_size"] == 1 and hidden.json()["items"] == []
    assert (await client.get(detail, headers=coach)).status_code == 404


def seed(db: Engine, team: str, uid: str, day: date, name: str, drop: bool) -> str:
    args = {"team": team, "id": uid, "day": day, "name": name, "drop": drop}
    with db.begin() as conn:
        conn.execute(text("UPDATE loadlens.profiles SET display_name=:name WHERE id=:id"), args)
        log_id = conn.scalar(
            text("""
            INSERT INTO loadlens.training_logs(id,athlete_id,team_id,session_at,activity,
              duration_minutes,rpe,idempotency_id,submission_hash)
            SELECT gen_random_uuid(),:id,:team,((:day - n) + time '08:00')
              AT TIME ZONE 'Asia/Colombo',
              'practice',30,4,gen_random_uuid(),'test'
            FROM generate_series(1,28) n WHERE n<7 OR n%7 IN (1,3,5) RETURNING id
        """),
            args,
        )
        conn.execute(
            text("""
            INSERT INTO loadlens.rest_days(athlete_id,shared_team_id,day)
            SELECT :id,:team,:day-n FROM generate_series(7,28) n WHERE n%7 NOT IN (1,3,5)
        """),
            args,
        )
        conn.execute(
            text("""
            INSERT INTO loadlens.wellness_logs(id,athlete_id,shared_team_id,wellness_date,
              sleep_quality,muscle_soreness,fatigue,stress,mood,idempotency_id)
            SELECT gen_random_uuid(),:id,:team,:day-n,CASE WHEN n=0 AND :drop THEN 1 ELSE 5 END,
              2,2,2,4,gen_random_uuid() FROM generate_series(0,7) n
        """),
            args,
        )
    return str(log_id)


async def test_priority_and_review(
    client: AsyncClient, people: list[Headers], migrator: Engine, app: FastAPI
) -> None:
    coach, rival, red, amber, missing = people
    team = await create(client, coach)
    tid = team.split("/")[-1]
    root = team + "/dashboard"
    roster = root + "/athletes"
    day = date.fromisoformat(
        (await client.get(wellness + "/today", headers=red)).json()["wellness_date"]
    )
    uid = await join(client, team, coach, red)
    log = seed(migrator, tid, uid, day, "Zara", True)
    assert (await client.delete("/api/v1/training-logs/" + log, headers=coach)).status_code == 403
    db = app.state.database.engine

    async def queries() -> int:
        statements = []

        def capture(connection: object, cursor: object, sql: str, *args: object) -> None:
            statements.append(sql)

        event.listen(db, "before_cursor_execute", capture)
        try:
            assert (await client.get(roster, headers=coach)).status_code == 200
        finally:
            event.remove(db, "before_cursor_execute", capture)
        return len(statements)

    one = await queries()
    second = await join(client, team, coach, amber)
    seed(migrator, tid, second, day, "Alex", False)
    third = await join(client, team, coach, missing)
    assert await queries() == one
    result = (await client.get(roster, headers=coach)).json()
    assert result["counts"] == {"RED": 1, "AMBER": 1, "GREEN": 0, "INSUFFICIENT_DATA": 1}
    assert [r["athlete_id"] for r in result["items"]] == [uid, second, third]
    page = (await client.get(roster + "?limit=1&offset=1", headers=coach)).json()
    assert page["total"] == 3
    assert [a["athlete_id"] for a in page["items"]] == [second]
    filtered = (await client.get(roster + "?name=AR&status=RED", headers=coach)).json()
    assert filtered["total"] == 1 and filtered["items"][0]["display_name"] == "Zara"
    assert (await client.get(roster + "?name=%25", headers=coach)).json()["total"] == 0
    gaps = (await client.get(root + "/compliance?missing_check_in=true", headers=coach)).json()
    assert gaps["total"] == 1 and gaps["items"][0]["athlete_id"] == third
    past = (
        await client.get(roster + "?date=" + str(day - timedelta(days=7)), headers=coach)
    ).json()
    assert past["counts"]["INSUFFICIENT_DATA"] == 3
    assert (
        await client.get(
            root + "/compliance?date=" + str(day - timedelta(days=7)) + "&missing_training=false",
            headers=coach,
        )
    ).json()["total"] == 2
    detail = roster + "/" + uid
    data = {"flag_id": result["items"][0]["flag_id"], "day": day.isoformat()}
    assert (await client.post(detail + "/review", headers=coach, json=data)).status_code == 200
    row = (await client.get(detail, headers=coach)).json()["athlete"]
    assert row["reviewed"] and not row["acknowledged"]
    ack = detail + "/acknowledge"
    assert (await client.post(ack, headers=rival, json=data)).status_code == 404
    assert (
        await client.post(roster + "/" + second + "/acknowledge", headers=coach, json=data)
    ).status_code == 409
    first = await client.post(ack, headers=coach, json=data)
    assert first.status_code == 200
    assert (await client.post(ack, headers=coach, json=data)).json() == first.json()
    assert (await client.get(root + "/counts", headers=coach)).json()["unacknowledged_flags"] == 1
    acknowledged = (await client.get(detail, headers=coach)).json()["athlete"]
    assert acknowledged["acknowledged"] and acknowledged["readiness"]["status"] == "RED"
    assert len((await client.get(detail + "/actions", headers=coach)).json()) == 2
    # Only the athlete may amend evidence. Even if the status stays RED, the flag changes.
    with migrator.begin() as conn:
        conn.execute(
            text("UPDATE loadlens.training_logs SET duration_minutes=31 WHERE id=:id"), {"id": log}
        )
    updated = (await client.get(detail, headers=coach)).json()["athlete"]
    assert updated["readiness"]["status"] == "RED" and not updated["acknowledged"]
    assert updated["flag_id"] != data["flag_id"]
    assert (await client.post(ack, headers=coach, json=data)).status_code == 409
    data["flag_id"] = updated["flag_id"]
    await client.delete(wellness + "/sharing/" + tid, headers=red)
    assert (await client.post(ack, headers=coach, json=data)).status_code == 409
