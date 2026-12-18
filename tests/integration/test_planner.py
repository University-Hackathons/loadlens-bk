from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID
from zoneinfo import ZoneInfo

import httpx
import pytest
from fastapi import FastAPI
from httpx import AsyncClient
from sqlalchemy import Engine, text

from app.api.v1.heat import provider
from app.db.session import Database
from app.integrations.open_meteo import OpenMeteo
from tests.integration.test_teams import Headers, base, create, issue, venue
from tests.integration.test_training_history import payload
from tests.integration.test_training_history import url as logs
from tests.test_heat import payload as forecast

pytestmark = [pytest.mark.integration, pytest.mark.anyio]
root = "/api/v1/planned-sessions"
upcoming = root + "/upcoming"


async def setup(client: AsyncClient, people: list[Headers]) -> dict[str, Any]:
    coach = people[0]
    team = await create(client, coach)
    vid = (await client.post(team + "/venues", headers=coach, json=venue)).json()["id"]
    rows = []
    for athlete in people[2:4]:
        invitation = await issue(client, team, coach)
        joined = await client.post(
            base + "/join", headers=athlete, json={"code": invitation["code"]}
        )
        assert joined.status_code == 200
        uid = (await client.get("/api/v1/auth/me", headers=athlete)).json()["id"]
        rows.append({"athlete_id": uid})
    return {
        "team_id": team.split("/")[-1],
        "venue_id": vid,
        "title": "Fielding",
        "activity": "practice",
        "duration_minutes": 60,
        "expected_rpe": 5,
        "session_at": "2030-03-01T00:15:00+05:30",
        "assignments": [{**rows[0], "duration_minutes": 30, "expected_rpe": 0}, rows[1]],
    }


async def test_lifecycle(client: AsyncClient, people: list[Headers], database: Database) -> None:
    coach, rival, athlete, second, outsider = people
    data = await setup(client, people)
    params = {"team_id": data["team_id"]}
    assert (await client.post(root, json=data)).status_code == 401
    assert (await client.post(root, headers=athlete, json=data)).status_code == 403
    assert (await client.post(root, headers=rival, json=data)).status_code == 404
    outside = (await client.get("/api/v1/auth/me", headers=outsider)).json()["id"]
    for changes in (
        {"assignments": [{"athlete_id": outside}]},
        {"assignments": data["assignments"] * 2},
        {"expected_rpe": 11},
        {"session_at": "2030-01-01T12:00:00"},
    ):
        assert (await client.post(root, headers=coach, json={**data, **changes})).status_code == 422
    response = await client.post(root, headers=coach, json=data)
    assert response.status_code == 201, response.text
    plan = response.json()
    path = root + "/" + plan["id"]
    assert plan["status"] == "draft" and plan["estimated_load"] == 300
    assert (await client.get(path, headers=athlete, params=params)).status_code == 404
    assert (await client.get(upcoming, headers=athlete)).json() == []
    published = await client.patch(
        path, headers=coach, params=params, json={"status": "scheduled", "expected_rpe": 6}
    )
    assert published.status_code == 200, published.text
    assert published.json()["estimated_load"] == 360
    for actor, load in ((athlete, 0), (second, 360)):
        items = (await client.get(upcoming, headers=actor, params=params)).json()
        assert len(items) == 1 and len(items[0]["assignments"]) == 1
        assert items[0]["assignments"][0]["estimated_load"] == load
        assert (await client.get(path, headers=actor, params=params)).json() == items[0]
        assert (await client.get(logs + "/planned-sessions", headers=actor)).json()[0][
            "id"
        ] == plan["id"]
    uid = data["assignments"][0]["athlete_id"]
    with database.session(UUID(uid)) as session:
        assert (
            session.scalar(text("SELECT count(*) FROM loadlens.athlete_session_assignments")) == 1
        )
    dashboard = (await client.get("/api/v1/dashboard/athlete", headers=athlete)).json()
    upcoming_item = dashboard["upcoming_sessions"][0]
    assert upcoming_item["team_id"] == data["team_id"]
    assert upcoming_item["duration_minutes"] == 30 and upcoming_item["expected_rpe"] == 0
    assert (await client.get(path, headers=rival, params=params)).status_code == 404
    for day, period, n in (
        ("2030-02-28", "month", 0),
        ("2030-03-01", "month", 1),
        ("2030-02-28", "week", 1),
    ):
        result = await client.get(
            root, headers=coach, params={**params, "period": period, "day": day}
        )
        assert len(result.json()["items"]) == n
    notes = path + "/adjustments"
    action = {"athlete_id": uid, "note": "Shorter practice"}
    assert (await client.post(notes, headers=coach, params=params, json=action)).status_code == 201
    assert (await client.get(notes, headers=coach, params=params)).json()[0]["note"] == action[
        "note"
    ]
    assert (await client.get(notes, headers=athlete, params=params)).status_code == 403
    assert (await client.post(path + "/cancel", headers=rival, params=params)).status_code == 404
    assert (await client.post(path + "/cancel", headers=coach, params=params)).json()[
        "status"
    ] == "cancelled"
    assert (await client.get(upcoming, headers=athlete)).json() == []
    assert (await client.get(logs + "/planned-sessions", headers=athlete)).json() == []
    assert (
        await client.patch(path, headers=coach, params=params, json={"title": "new"})
    ).status_code == 409
    assert (
        await client.post(
            logs, headers=athlete, json=payload(**params, planned_session_id=plan["id"])
        )
    ).status_code == 422


async def test_completion_is_not_an_actual_log(client: AsyncClient, people: list[Headers]) -> None:
    coach, _, athlete, *_ = people
    data = await setup(client, people)
    data.update(session_at="2025-04-01T06:00:00+05:30", status="scheduled")
    response = await client.post(root, headers=coach, json=data)
    pid = response.json()["id"]
    params = {"team_id": data["team_id"]}
    completed = await client.patch(
        root + "/" + pid, params=params, headers=coach, json={"status": "completed"}
    )
    assert completed.json()["status"] == "completed"
    assert (await client.get(logs, headers=athlete)).json()["total"] == 0
    actual = payload(planned_session_id=pid)
    assert (await client.post(logs, headers=athlete, json=actual)).status_code == 422
    logged = await client.post(logs, headers=athlete, json={**actual, **params})
    assert logged.status_code == 201 and logged.json()["session_load"] == 294


async def test_projection(
    app: FastAPI, client: AsyncClient, people: list[Headers], migrator: Engine
) -> None:
    coach, rival, athlete, *_ = people
    data = await setup(client, people)
    now = datetime.now(UTC)
    # Use a profile zone in which the next two hours are on the same local day.
    zone = "UTC" if now.hour < 21 else "Asia/Colombo"
    today = now.astimezone(ZoneInfo(zone)).date()
    uid = data["assignments"][0]["athlete_id"]
    args = {"uid": uid, "team": data["team_id"], "day": today, "zone": zone}
    with migrator.begin() as conn:
        conn.execute(text("UPDATE loadlens.profiles SET timezone=:zone WHERE id=:uid"), args)
        conn.execute(
            text("""INSERT INTO loadlens.training_logs
            (id,athlete_id,team_id,session_at,activity,duration_minutes,rpe,idempotency_id,submission_hash)
            SELECT gen_random_uuid(),:uid,:team,((:day-n)+time '10:00') AT TIME ZONE :zone,
                'practice',20,5,gen_random_uuid(),'test' FROM generate_series(1,28) n"""),
            args,
        )
    data.update(
        session_at=(now + timedelta(hours=1)).isoformat(), assignments=[{"athlete_id": uid}]
    )
    prior = await client.post(root, headers=coach, json={**data, "status": "scheduled"})
    assert prior.status_code == 201
    candidate = {
        **data,
        "session_at": (now + timedelta(hours=2)).isoformat(),
        "assignments": [{"athlete_id": uid, "duration_minutes": 40}],
    }
    calls = []

    def respond(req: httpx.Request) -> httpx.Response:
        calls.append(req)
        return httpx.Response(
            200,
            json=forecast((now + timedelta(hours=1)).replace(minute=0, second=0, microsecond=0)),
        )

    with httpx.Client(transport=httpx.MockTransport(respond)) as mock:
        weather = OpenMeteo(mock, 600)
        app.dependency_overrides[provider] = lambda: weather
        path = root + "/preview"
        assert (await client.post(path, headers=rival, json=candidate)).status_code == 404
        assert not calls
        response = await client.post(path, headers=coach, json=candidate)
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["heat"]["forecast"]["selected"]["temperature_c"] == 32
        item = body["athletes"][0]
        assert item["current"]["daily_load"]["value"] is None
        assert item["readiness"]["data_completeness"]["training_days"] == 28
        assert item["assignment"]["estimated_load"] == 200 and item["other_scheduled_load"] == 300
        projected = item["projected"]
        assert projected["weekly_load"]["value"] == 1100
        assert projected["acute_ewma"]["value"] == pytest.approx(200)
        assert projected["chronic_ewma"]["value"] == pytest.approx(100 + 800 / 29)
        replacement = await client.post(
            path, headers=coach, json={**candidate, "replaces_id": prior.json()["id"]}
        )
        assert replacement.json()["athletes"][0]["projected"]["weekly_load"]["value"] == 800
        distant = await client.post(
            path,
            headers=coach,
            json={**candidate, "session_at": (now + timedelta(days=4)).isoformat()},
        )
        distant_item = distant.json()["athletes"][0]
        assert distant_item["projected"]["weekly_load"]["value"] is None
        assert distant_item["projected"]["data_quality"]["missing_training_days_7d"] == 3
        assert distant.json()["heat"]["recommendation"] == "UNKNOWN"
        with migrator.begin() as conn:
            conn.execute(
                text("""INSERT INTO loadlens.rest_days(athlete_id,shared_team_id,day)
                VALUES(:uid,:team,:day)"""),
                args,
            )
        conflict = (await client.post(path, headers=coach, json=candidate)).json()["athletes"][0]
        assert conflict["rest_conflict"] and conflict["projected"]["daily_load"]["value"] is None
        assert conflict["current"]["daily_load"]["value"] == 0
    assert (await client.get(logs, headers=athlete)).json()["total"] == 28
    assert len((await client.get(upcoming, headers=athlete)).json()) == 1
    with migrator.begin() as conn:
        for table in ("analytics_snapshots", "readiness_snapshots"):
            assert (
                conn.scalar(
                    text(f"SELECT count(*) FROM loadlens.{table} WHERE athlete_id=:uid"), args
                )
                == 0
            )
        assert (
            conn.scalar(
                text("SELECT count(*) FROM loadlens.heat_assessments WHERE venue_id=:vid"),
                {"vid": data["venue_id"]},
            )
            == 0
        )


async def test_cancel_preserves_log_and_rejoin_requires_assignment(
    client: AsyncClient, people: list[Headers]
) -> None:
    coach, _, athlete, *_ = people
    data = await setup(client, people)
    scope = {"team_id": data["team_id"]}
    team = base + "/" + data["team_id"]
    other = await create(client, coach)
    wrong = (await client.post(other + "/venues", headers=coach, json=venue)).json()["id"]
    assert (
        await client.post(root, headers=coach, json={**data, "venue_id": wrong})
    ).status_code == 404
    scheduled = {**data, "status": "scheduled"}
    pid = (await client.post(root, headers=coach, json=scheduled)).json()["id"]
    path = root + "/" + pid
    actual = await client.post(logs, headers=athlete, json=payload(**scope, planned_session_id=pid))
    assert actual.status_code == 201
    assert (await client.post(path + "/cancel", headers=coach, params=scope)).status_code == 200
    edit = await client.patch(logs + "/" + actual.json()["id"], headers=athlete, json={"rpe": 6})
    assert edit.status_code == 200 and edit.json()["session_load"] == 252
    next_plan = (await client.post(root, headers=coach, json=scheduled)).json()["id"]
    await client.delete(team + "/members/me", headers=athlete)
    assert (await client.get(upcoming, headers=athlete)).json() == []
    invite = await issue(client, team, coach)
    await client.post(base + "/join", headers=athlete, json={"code": invite["code"]})
    assert (await client.get(upcoming, headers=athlete)).json() == []
    restored = await client.patch(
        root + "/" + next_plan,
        params=scope,
        headers=coach,
        json={"assignments": data["assignments"]},
    )
    assert restored.status_code == 200 and len(restored.json()["assignments"]) == 2
    assert len((await client.get(upcoming, headers=athlete)).json()) == 1
