from datetime import UTC, date, datetime, timedelta
from uuid import UUID

import pytest
from fastapi import FastAPI
from httpx import AsyncClient
from sqlalchemy import Engine, text

from app.db.session import Database
from app.modules.readiness.schemas import Context, ContextSignal
from tests.integration.test_teams import Headers, base, create, issue
from tests.integration.test_wellness_history import payload
from tests.integration.test_wellness_history import url as wellness

pytestmark = [pytest.mark.integration, pytest.mark.anyio]
root = "/api/v1/readiness"
me = root + "/me"
history = root + "/history"
refresh = root + "/recalculate"


async def test_cache_and_recalculation(
    client: AsyncClient, people: list[Headers], migrator: Engine
) -> None:
    athlete = people[2]
    response = await client.get(me, headers=athlete)
    assert response.status_code == 200, response.text
    first = response.json()
    assert first["status"] == "INSUFFICIENT_DATA"
    assert "unvalidated_demonstration" in first["limitations"]
    assert first["metrics"]["acwr"]["value"] is None
    assert first["data_completeness"]["training_days"] == 0
    assert (await client.get(me, headers=athlete)).json() == first
    refreshed = (await client.post(refresh, headers=athlete)).json()
    assert refreshed["assessed_at"] != first["assessed_at"]
    assert refreshed["explanation"] == first["explanation"]
    today = date.fromisoformat(first["day"])
    yesterday = (today - timedelta(days=1)).isoformat()
    assert (
        await client.post("/api/v1/analytics/rest-days", headers=athlete, json={"day": yesterday})
    ).status_code == 204
    with migrator.begin() as conn:
        assert (
            conn.scalar(
                text("SELECT count(*) FROM loadlens.readiness_snapshots WHERE athlete_id=:id"),
                {"id": first["athlete_id"]},
            )
            == 0
        )
    assert (await client.get(me, headers=athlete)).json()["data_completeness"]["training_days"] == 1
    result = (await client.get(history, headers=athlete, params={"start": yesterday})).json()
    assert len(result["items"]) == 2
    assert result["items"][0]["historical"] and result["items"][0]["valid_until"] is None
    assert not result["items"][1]["historical"]
    assert (await client.get(history + "?start=2000-01-01", headers=athlete)).status_code == 422
    assert (await client.get(me + "?day=2999-01-01", headers=athlete)).status_code == 422


async def test_scoped_visibility(
    client: AsyncClient, people: list[Headers], database: Database
) -> None:
    owner, rival, athlete, other, _ = people
    team = await create(client, owner)
    tid = team.split("/")[-1]
    invite = await issue(client, team, owner)
    await client.post(base + "/join", headers=athlete, json={"code": invite["code"]})
    personal = (await client.get(me, headers=athlete)).json()
    day = personal["day"]
    uid = personal["athlete_id"]
    coach_url = f"{root}/athletes/{uid}?team_id={tid}"
    assert (await client.get(me)).status_code == 401
    assert (await client.post(refresh, headers=owner)).status_code == 403
    assert (await client.get(coach_url, headers=other)).status_code == 403
    assert (await client.get(coach_url, headers=rival)).status_code == 404
    assert (await client.get(history, headers=owner)).status_code == 422
    assert (await client.get(history + "?athlete_id=" + uid, headers=other)).status_code == 422
    assert (await client.post(wellness, headers=athlete, json=payload(day))).status_code == 201
    assert (await client.get(me, headers=athlete)).json()["metrics"]["wellness_score"][
        "value"
    ] == 70
    assert (await client.get(coach_url, headers=owner)).json()["metrics"]["wellness_score"][
        "value"
    ] is None
    assert (
        await client.post(wellness, headers=athlete, json=payload(day, shared_team_id=tid))
    ).status_code == 200
    coach_history = history + f"?athlete_id={uid}&team_id={tid}&start={day}"
    shared = (await client.get(coach_history, headers=owner)).json()["items"][0]
    assert shared["metrics"]["wellness_score"]["value"] == 70
    assert "team_visible_data_only" in shared["limitations"]
    await client.delete(wellness + "/sharing/" + tid, headers=athlete)
    assert (await client.get(coach_url, headers=owner)).json()["metrics"]["wellness_score"][
        "value"
    ] is None
    await client.get(me, headers=athlete)
    owner_id = (await client.get(team, headers=owner)).json()["owner_id"]
    with database.session(UUID(owner_id)) as session:
        assert session.scalar(text("SELECT count(*) FROM loadlens.readiness_snapshots")) == 0
    await client.delete(team + "/members/me", headers=athlete)
    assert (await client.get(coach_url, headers=owner)).status_code == 404


async def test_live_color_invalidated_by_deletion(
    app: FastAPI, client: AsyncClient, people: list[Headers], migrator: Engine
) -> None:
    athlete = people[2]
    assessment = (await client.get(me, headers=athlete)).json()
    args = {"id": assessment["athlete_id"], "day": date.fromisoformat(assessment["day"])}
    # The same three training days per week, plus four confirmed rest days.
    with migrator.begin() as conn:
        training_id = conn.scalar(
            text("""
          INSERT INTO loadlens.training_logs(id,athlete_id,session_at,activity,duration_minutes,
            rpe,idempotency_id,submission_hash)
          SELECT gen_random_uuid(),:id,((:day - n) + time '08:00') AT TIME ZONE 'Asia/Colombo',
            'practice',30,4,gen_random_uuid(),'test'
          FROM generate_series(1,28) n WHERE n%7 IN (1,3,5) RETURNING id
        """),
            args,
        )
        conn.execute(
            text("""
          INSERT INTO loadlens.rest_days(athlete_id,day)
          SELECT :id,:day-n FROM generate_series(1,28) n WHERE n%7 NOT IN (1,3,5)
        """),
            args,
        )
        conn.execute(
            text("""
          INSERT INTO loadlens.wellness_logs(id,athlete_id,wellness_date,sleep_quality,
            muscle_soreness,fatigue,stress,mood,idempotency_id)
          SELECT gen_random_uuid(),:id,:day-n,4,2,2,2,4,gen_random_uuid()
          FROM generate_series(0,7) n
        """),
            args,
        )
    green = (await client.get(me, headers=athlete)).json()
    assert green["status"] == "GREEN"
    assert green["metrics"]["weekly_load"]["value"] == 360
    assert green["metrics"]["wellness_baseline"]["value"] == 75
    app.state.settings.app_env = "production"
    unavailable = (await client.get(me, headers=athlete)).json()
    assert unavailable["status"] == "INSUFFICIENT_DATA"
    assert unavailable["rule_mode"] == "unavailable"
    app.state.settings.app_env = "test"

    now = datetime.now(UTC)
    expiry = now + timedelta(minutes=20)

    def provider(*args: object) -> dict[date, Context]:
        signal = ContextSignal(active=True, observed_at=now - timedelta(hours=1), expires_at=expiry)
        return {date.fromisoformat(assessment["day"]): Context(heat=signal)}

    app.state.readiness_provider = provider
    active = (await client.get(me, headers=athlete)).json()
    assert active["status"] == "AMBER"
    assert active["metrics"]["heat_flag"] is True
    expiry = now
    expired = (await client.get(me, headers=athlete)).json()
    assert expired["status"] == "INSUFFICIENT_DATA" and "heat_stale" in expired["limitations"]
    del app.state.readiness_provider
    assert (await client.get(me, headers=athlete)).json()["status"] == "GREEN"
    assert (
        await client.delete(f"/api/v1/training-logs/{training_id}", headers=athlete)
    ).status_code == 204
    missing = (await client.get(me, headers=athlete)).json()
    assert missing["status"] == "INSUFFICIENT_DATA"
    assert missing["data_completeness"]["training_days"] == 27
