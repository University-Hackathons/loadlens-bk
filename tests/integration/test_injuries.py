from datetime import UTC, date, datetime, timedelta
from uuid import UUID

import httpx
import pytest
from fastapi import FastAPI
from httpx import AsyncClient
from sqlalchemy import Engine, text
from sqlalchemy.exc import ProgrammingError

from app.api.v1.heat import provider
from app.db.session import Database
from app.integrations.open_meteo import OpenMeteo
from app.jobs.injury_retention import run
from tests.integration.test_teams import Headers, base, create, issue, venue

pytestmark = [pytest.mark.integration, pytest.mark.anyio]
root = "/api/v1/injury-reports"
events = root + "/notifications"
me = "/api/v1/readiness/me"
consent = {"consent_version": "injury-v1"}
payload = {
    **consent,
    "body_area": "knee",
    "onset_date": "2025-01-01",
    "pain_severity": 5,
    "description": "confidential narrative",
}


async def join(client: AsyncClient, team: str, coach: Headers, athlete: Headers) -> None:
    code = (await issue(client, team, coach))["code"]
    assert (
        await client.post(base + "/join", headers=athlete, json={"code": code})
    ).status_code == 200


async def subject(client: AsyncClient, actor: Headers) -> UUID:
    return UUID((await client.get("/api/v1/auth/me", headers=actor)).json()["id"])


async def test_private_and_scoped_access(
    client: AsyncClient, people: list[Headers], database: Database, migrator: Engine
) -> None:
    coach, rival, athlete, mate, _ = people
    team = await create(client, coach)
    second = await create(client, coach)
    other = await create(client, rival)
    for path, owner in ((team, coach), (second, coach), (other, rival)):
        await join(client, path, owner, athlete)
    await join(client, team, coach, mate)
    team_id = team.split("/")[-1]
    params = {"team_id": team_id}
    assert (await client.post(root, json=payload)).status_code == 401
    assert (await client.post(root, headers=coach, json=payload)).status_code == 403
    created = await client.post(root, headers=athlete, json={**payload, **params})
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["description"] == payload["description"] and body["shared_at"] is None
    assert "1990" in body["guidance"]["urgent"]
    path = root + "/" + body["id"]
    assert (await client.get(root, headers=coach, params=params)).json()["total"] == 0
    assert (await client.get(path, headers=coach, params=params)).status_code == 404
    assert (await client.get(events, headers=coach)).json() == []
    assert (await client.get(root, headers=athlete)).json()["items"][0]["id"] == body["id"]
    assert (await client.post(path + "/share", headers=athlete, json=params)).status_code == 422
    shared = await client.post(path + "/share", headers=athlete, json={**params, **consent})
    assert shared.status_code == 200, shared.text
    assert shared.json()["shared_at"]
    for actor, tid in (
        (rival, team_id),
        (coach, second.split("/")[-1]),
        (rival, other.split("/")[-1]),
        (mate, team_id),
    ):
        assert (await client.get(path, headers=actor, params={"team_id": tid})).status_code == 404
    for actor in (rival, mate, coach):
        actor_id = await subject(client, actor)
        with database.session(actor_id) as session:
            assert (
                session.scalar(text("SELECT count(*) FROM loadlens.injury_private_descriptions"))
                == 0
            )
            assert session.scalar(text("SELECT count(*) FROM loadlens.injury_reports")) == int(
                actor == coach
            )
    with database.session(await subject(client, coach)) as session:
        assert session.scalar(text("DELETE FROM loadlens.injury_reports RETURNING id")) is None
    with (
        pytest.raises(ProgrammingError),
        database.session(await subject(client, athlete)) as session,
    ):
        session.execute(text("SELECT * FROM loadlens.injury_access"))
    response = await client.get(path, headers=coach, params=params)
    assert response.status_code == 200 and response.json()["description"] is None
    assert "confidential" not in response.text and response.json()["updates"] == []
    assert response.headers["cache-control"] == "no-store"
    assert (await client.delete(path, headers=coach)).status_code == 403
    assert (await client.patch(path, headers=mate, json={"pain_severity": 4})).status_code == 404
    edited = await client.patch(path, headers=athlete, json={"description": "private edit"})
    assert edited.json()["description"] == "private edit"
    assert (await client.get(path, headers=coach, params=params)).json() == response.json()
    follow = path + "/follow-up"
    action = {"action": "check_in", "note": "Arrange a private conversation tomorrow."}
    assert (await client.post(follow, headers=coach, params=params, json=action)).status_code == 409
    for _ in range(2):
        ack = await client.post(path + "/acknowledge", headers=coach, params=params)
        assert ack.status_code == 200 and ack.json()["acknowledged"]
    update = await client.post(follow, headers=coach, params=params, json=action)
    assert update.status_code == 200 and len(update.json()["updates"]) == 2
    assert update.json()["updates"][-1]["note"] == action["note"]
    assert (
        await client.post(follow, headers=coach, params=params, json={"action": "clear"})
    ).status_code == 422
    athlete_update = (await client.get(path, headers=athlete)).json()["updates"][-1]
    assert athlete_update["action"] == "check_in" and athlete_update["note"] == action["note"]
    inbox = await client.get(events, headers=athlete)
    assert [e["kind"] for e in inbox.json()] == ["follow_up", "acknowledged"]
    assert "knee" not in inbox.text and "confidential" not in inbox.text
    assert action["note"] not in inbox.text
    assert (await client.get(events, headers=coach)).json()[0]["kind"] == "shared"
    assert (await client.delete(path + "/share", headers=athlete)).status_code == 200
    assert (await client.get(events, headers=coach)).json() == []
    assert (await client.get(path, headers=coach, params=params)).status_code == 404
    assert (
        await client.post(path + "/share", headers=athlete, json={**params, **consent})
    ).status_code == 200
    again = (await client.get(path, headers=coach, params=params)).json()
    assert again["updates"] == [] and not again["acknowledged"]
    await client.delete(team + "/members/me", headers=athlete)
    await join(client, team, coach, athlete)
    assert (await client.get(path, headers=coach, params=params)).status_code == 404
    assert (await client.delete(path, headers=athlete)).status_code == 204
    assert (await client.get(path, headers=athlete)).status_code == 404
    with migrator.begin() as conn:
        for table in ("private_descriptions", "report_updates", "notification_events"):
            assert (
                conn.scalar(
                    text(f"SELECT count(*) FROM loadlens.injury_{table} WHERE report_id=:id"),
                    {"id": body["id"]},
                )
                == 0
            )
        operations = set(
            conn.scalars(
                text("SELECT operation FROM loadlens.injury_access WHERE report_id=:id"),
                {"id": body["id"]},
            )
        )
        assert {
            "created",
            "list",
            "read",
            "shared",
            "revoked",
            "acknowledged",
            "follow_up",
            "deleted",
        } <= operations


async def test_readiness_scope_and_closure(
    app: FastAPI, client: AsyncClient, people: list[Headers], migrator: Engine
) -> None:
    coach, _, athlete, *_ = people
    team = await create(client, coach)
    await join(client, team, coach, athlete)
    tid = team.split("/")[-1]
    uid = await subject(client, athlete)
    personal = (await client.get(me, headers=athlete)).json()
    today = date.fromisoformat(personal["day"])
    with migrator.begin() as conn:
        args = {"id": uid, "day": today}
        conn.execute(
            text("""
          INSERT INTO loadlens.training_logs(id,athlete_id,session_at,activity,duration_minutes,
            rpe,idempotency_id,submission_hash)
          SELECT gen_random_uuid(),:id,((:day - n) + time '08:00') AT TIME ZONE 'Asia/Colombo',
            'practice',30,4,gen_random_uuid(),'test'
          FROM generate_series(1,28) n WHERE n%7 IN (1,3,5)"""),
            args,
        )
        conn.execute(
            text("""INSERT INTO loadlens.rest_days(athlete_id,day)
          SELECT :id,:day-n FROM generate_series(1,28) n WHERE n%7 NOT IN (1,3,5)"""),
            args,
        )
        conn.execute(
            text("""INSERT INTO loadlens.wellness_logs(id,athlete_id,wellness_date,
          sleep_quality,muscle_soreness,fatigue,stress,mood,idempotency_id)
          SELECT gen_random_uuid(),:id,:day-n,4,2,2,2,4,gen_random_uuid()
          FROM generate_series(0,7) n"""),
            args,
        )
    assert (await client.get(me, headers=athlete)).json()["status"] == "GREEN"
    report = (await client.post(root, headers=athlete, json=payload)).json()
    path = root + "/" + report["id"]
    mine = (await client.get(me, headers=athlete)).json()
    assert mine["status"] == "AMBER" and mine["metrics"]["active_pain"] is True
    assert any(i["indicator"] == "pain" for i in mine["triggered_indicators"])
    coach_path = f"/api/v1/readiness/athletes/{uid}?team_id={tid}"
    squad = team + "/dashboard/athletes/" + str(uid)

    vid = (await client.post(team + "/venues", headers=coach, json=venue)).json()["id"]
    plan = {
        "team_id": tid,
        "venue_id": vid,
        "title": "Practice",
        "activity": "practice",
        "duration_minutes": 30,
        "expected_rpe": 5,
        "assignments": [{"athlete_id": str(uid)}],
        "session_at": (datetime.now(UTC) + timedelta(hours=2)).isoformat(),
    }

    async def check(expected: bool | None) -> None:
        response = await client.get(coach_path, headers=coach)
        assert response.json()["metrics"]["active_pain"] is expected
        item = (await client.get(squad, headers=coach)).json()["athlete"]
        assert item["readiness"]["metrics"]["active_pain"] is expected
        assert "confidential" not in response.text
        with httpx.Client(transport=httpx.MockTransport(lambda _: httpx.Response(429))) as mock:
            weather = OpenMeteo(mock, 600)
            app.dependency_overrides[provider] = lambda: weather
            preview = await client.post(
                "/api/v1/planned-sessions/preview", headers=coach, json=plan
            )
            assert preview.status_code == 200, preview.text
            assert preview.json()["athletes"][0]["readiness"]["metrics"]["active_pain"] is expected
            assert "confidential" not in preview.text

    await check(None)
    await client.post(path + "/share", headers=athlete, json={**consent, "team_id": tid})
    await check(True)
    changed = await client.patch(
        path, headers=athlete, json={"pain_severity": 0, "description": None}
    )
    assert changed.json()["description"] is None
    await check(True)
    await client.delete(path + "/share", headers=athlete)
    await check(None)
    assert (await client.get(me, headers=athlete)).json()["metrics"]["active_pain"] is True
    await client.post(path + "/share", headers=athlete, json={**consent, "team_id": tid})
    closed = await client.post(path + "/close", headers=athlete)
    assert closed.json()["status"] == "closed" and closed.json()["shared_at"] is None
    await check(None)
    assert (await client.get(me, headers=athlete)).json()["metrics"]["active_pain"] is None
    assert (await client.patch(path, headers=athlete, json={"status": "active"})).status_code == 409
    with migrator.begin() as conn:
        assert conn.scalar(
            text("""SELECT count(*) FROM loadlens.injury_access
           WHERE report_id=:id AND operation='readiness'"""),
            {"id": report["id"]},
        )
        assert not conn.scalar(
            text("""SELECT count(*) FROM loadlens.readiness_snapshots
           WHERE athlete_id=:uid AND payload->'metrics'->>'active_pain'='true'"""),
            {"uid": uid},
        )


async def test_validation_and_retention(
    client: AsyncClient, people: list[Headers], migrator: Engine
) -> None:
    athlete = people[2]
    day = (await client.get(me, headers=athlete)).json()["day"]
    future = str(date.fromisoformat(day) + timedelta(days=1))
    for invalid in (
        {"pain_severity": 11},
        {"pain_severity": True},
        {"onset_date": future},
        {"consent_version": "unknown"},
        {"report_date": future},
        {"coach_id": "x"},
    ):
        assert (
            await client.post(root, headers=athlete, json={**payload, **invalid})
        ).status_code == 422
    data = (await client.post(root, headers=athlete, json=payload)).json()
    with migrator.begin() as conn:
        conn.execute(
            text("UPDATE loadlens.injury_reports SET expires_at=now() WHERE id=:id"),
            {"id": data["id"]},
        )
    assert (await client.get(root, headers=athlete)).json()["total"] == 0
    assert (await client.get(me, headers=athlete)).json()["metrics"]["active_pain"] is None
    run(migrator)
    run(migrator)
    with migrator.begin() as conn:
        assert not conn.scalar(
            text("SELECT count(*) FROM loadlens.injury_reports WHERE id=:id"), {"id": data["id"]}
        )


async def test_minor_and_account_deletion(
    client: AsyncClient, people: list[Headers], migrator: Engine
) -> None:
    coach, _, athlete, *_ = people
    team = await create(client, coach)
    await join(client, team, coach, athlete)
    args = {"id": await subject(client, athlete)}
    with migrator.begin() as conn:
        conn.execute(text("UPDATE loadlens.profiles SET minor=true WHERE id=:id"), args)
        conn.execute(
            text(
                "INSERT INTO loadlens.consents(profile_id,kind,version) VALUES (:id,'assent','v1')"
            ),
            args,
        )
    assert (await client.post(root, headers=athlete, json=payload)).status_code == 403
    with migrator.begin() as conn:
        conn.execute(
            text("""INSERT INTO loadlens.consents(profile_id,kind,version,evidence_ref)
             VALUES (:id,'guardian','v1','test')"""),
            args,
        )
    report = (await client.post(root, headers=athlete, json=payload)).json()
    path = root + "/" + report["id"]
    params = {"team_id": team.split("/")[-1]}
    assert (
        await client.post(path + "/share", headers=athlete, json={**params, **consent})
    ).status_code == 200
    assert (await client.get(path, headers=coach, params=params)).status_code == 200
    with migrator.begin() as conn:
        conn.execute(
            text("DELETE FROM loadlens.consents WHERE profile_id=:id AND kind='guardian'"), args
        )
    assert (await client.get(path, headers=coach, params=params)).status_code == 404
    with migrator.begin() as conn:
        conn.execute(text("DELETE FROM auth.users WHERE id=:id"), args)
        for table in ("reports", "access"):
            assert not conn.scalar(
                text(f"SELECT count(*) FROM loadlens.injury_{table} WHERE athlete_id=:id"), args
            )
