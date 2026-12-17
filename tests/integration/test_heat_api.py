from datetime import UTC, datetime, timedelta
from uuid import UUID

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import text

from app.api.v1.heat import provider
from app.db.session import Database
from app.integrations.open_meteo import OpenMeteo
from tests.integration.test_teams import Headers, base, create, issue, venue
from tests.test_heat import payload

pytestmark = [pytest.mark.integration, pytest.mark.anyio]
forecast = "/api/v1/heat/forecast"
assessment = "/api/v1/heat/assessment"
history = assessment + "/history"


async def test_heat_scope_and_history(
    app: FastAPI, client: httpx.AsyncClient, people: list[Headers], database: Database
) -> None:
    coach, rival, athlete, *_ = people
    team = await create(client, coach)
    other = await create(client, coach)
    vid = (await client.post(team + "/venues", headers=coach, json=venue)).json()["id"]
    scope = {"team_id": team.split("/")[-1], "venue_id": vid}
    start = datetime.now(UTC).replace(minute=0, second=0, microsecond=0)
    at = (start + timedelta(hours=1, minutes=45)).isoformat()
    plan = {**scope, "session_at": at}
    calls = []

    def respond(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        assert request.url.host == "api.open-meteo.com"
        assert request.url.params["latitude"] == "6.8"
        assert request.url.params["longitude"] == "80.1"
        assert request.url.params["wind_speed_unit"] == "ms"
        assert "authorization" not in request.headers and vid not in str(request.url)
        return httpx.Response(200, json=payload(start))

    with httpx.Client(transport=httpx.MockTransport(respond)) as mock:
        weather = OpenMeteo(mock, 900)
        app.dependency_overrides[provider] = lambda: weather
        assert (await client.get(forecast, params=plan)).status_code == 401
        for actor in (rival, athlete):
            assert (await client.get(forecast, headers=actor, params=plan)).status_code == 404
        assert (
            await client.post(
                assessment, headers=coach, json={**plan, "team_id": other.split("/")[-1]}
            )
        ).status_code == 404
        assert (
            await client.post(assessment, headers=coach, json={**plan, "allow_go": True})
        ).status_code == 422
        assert (
            await client.get(
                forecast, headers=coach, params={**plan, "session_at": "2026-06-01T12:30:00"}
            )
        ).status_code == 422
        assert not calls
        invite = await issue(client, team, coach)
        await client.post(base + "/join", headers=athlete, json={"code": invite["code"]})
        result = await client.get(forecast, headers=athlete, params=plan)
        assert result.status_code == 200, result.text
        assert result.json()["selected"]["temperature_c"] == 32
        assert result.json()["timezone"] == "Asia/Colombo" and len(result.json()["hourly"]) == 2
        assert (await client.post(assessment, headers=athlete, json=plan)).status_code == 403
        preview = await client.get(assessment, headers=coach, params=plan)
        assert preview.status_code == 200
        assert preview.json()["assessment"]["forecast"]["selected"] == result.json()["selected"]
        assert (await client.get(history, headers=coach, params=scope)).json()["items"] == []
        response = await client.post(assessment, headers=coach, json=plan)
        assert response.status_code == 201, response.text
        record = response.json()
        assert record["recommendation"] == "UNKNOWN" and record["heat_index_c"] > 32
        assert "hourly" not in record["forecast"] and len(calls) == 1
        for actor in (athlete, rival):
            assert (await client.get(history, headers=actor, params=scope)).status_code in (
                403,
                404,
            )
            uid = (await client.get("/api/v1/auth/me", headers=actor)).json()["id"]
            with database.session(UUID(uid)) as session:
                assert session.scalar(text("SELECT count(*) FROM loadlens.heat_assessments")) == 0
        assert (await client.get(history, headers=coach, params=scope)).json()["items"] == [record]
        await client.delete(team + "/members/me", headers=athlete)
        assert (await client.get(forecast, headers=athlete, params=plan)).status_code == 404
        await client.delete(team + "/venues/" + vid, headers=coach)
        assert (await client.get(history, headers=coach, params=scope)).status_code == 404


async def test_outage_is_recorded(
    app: FastAPI, client: httpx.AsyncClient, people: list[Headers]
) -> None:
    coach = people[0]
    team = await create(client, coach)
    vid = (await client.post(team + "/venues", headers=coach, json=venue)).json()["id"]
    scope = {"team_id": team.split("/")[-1], "venue_id": vid}
    at = datetime.now(UTC) + timedelta(hours=1)
    with httpx.Client(transport=httpx.MockTransport(lambda _: httpx.Response(429))) as mock:
        weather = OpenMeteo(mock, 900)
        app.dependency_overrides[provider] = lambda: weather
        response = await client.post(
            assessment, headers=coach, json={**scope, "session_at": at.isoformat()}
        )
        assert response.status_code == 201
        record = response.json()
        assert record["recommendation"] == "UNKNOWN" and record["reason"] == "heat.rate_limited"
        assert record["forecast"]["freshness"] == "unavailable" and not record["guidance"]
        assert (await client.get(history, headers=coach, params=scope)).json()["items"] == [record]
