from datetime import date, timedelta
from uuid import UUID

import pytest
from httpx import AsyncClient
from sqlalchemy import Engine, text

from app.db.session import Database
from app.jobs.analytics import run
from tests.integration.test_teams import Headers, base, create, issue
from tests.integration.test_training_history import payload
from tests.integration.test_training_history import url as training
from tests.integration.test_wellness_history import payload as check_in
from tests.integration.test_wellness_history import url as wellness

pytestmark = [pytest.mark.integration, pytest.mark.anyio]
root = "/api/v1/analytics"
rest = root + "/rest-days"
history = root + "/history"
me = root + "/me"


async def test_history_edits(client: AsyncClient, people: list[Headers]) -> None:
    user = people[2]
    window = history + "?start=2025-02-01&until=2025-02-08"
    assert (await client.get(window, headers=user)).json()["items"][-1]["weekly_load"][
        "value"
    ] is None
    for i in range(1, 8):
        r = await client.post(rest, headers=user, json={"day": f"2025-02-0{i}"})
        assert r.status_code == 204, r.text
    end = me + "?day=2025-02-07"
    before = (await client.get(end, headers=user)).json()
    assert before["weekly_load"]["value"] == 0
    assert before["monotony"]["status"] == "undefined"
    ids = []
    for instant in ["2025-02-01T18:29:59Z", "2025-02-01T18:30:00Z", "2025-02-02T04:30:00Z"]:
        log = await client.post(training, headers=user, json=payload(session_at=instant))
        assert log.status_code == 201
        ids.append(log.json()["id"])
    days = (await client.get(window, headers=user)).json()["items"]
    assert [d["daily_load"]["value"] for d in days] == [294, 588, 0, 0, 0, 0, 0]
    assert days[-1]["weekly_load"]["value"] == 882
    assert days[1]["data_quality"]["session_count"] == 2
    assert (await client.post(rest, headers=user, json={"day": "2025-02-02"})).status_code == 409
    move = {"session_at": "2025-02-03T01:00:00Z", "rpe": 1}
    assert (await client.patch(training + "/" + ids[1], headers=user, json=move)).status_code == 200
    days = (await client.get(window, headers=user)).json()["items"]
    assert days[-1]["weekly_load"]["value"] == 630
    assert days[1]["daily_load"]["value"] == 294 and days[2]["daily_load"]["value"] == 42
    assert (await client.delete(training + "/" + ids[0], headers=user)).status_code == 204
    after = (await client.get(end, headers=user)).json()
    assert after["weekly_load"]["status"] == "insufficient_data"
    assert after["training_completeness"]["value"] == pytest.approx(600 / 7)
    assert (await client.delete(rest + "/2025-02-07", headers=user)).status_code == 204
    assert (await client.get(end, headers=user)).json()["data_quality"][
        "training_state"
    ] == "missing"


async def test_scoping(client: AsyncClient, people: list[Headers], database: Database) -> None:
    coach, rival, athlete, other, _ = people
    team = await create(client, coach)
    tid = team.split("/")[-1]
    code = (await issue(client, team, coach))["code"]
    assert (
        await client.post(base + "/join", headers=athlete, json={"code": code})
    ).status_code == 200
    profile = (await client.get(me, headers=athlete)).json()
    uid = profile["athlete_id"]
    day = profile["day"]
    url = root + "/athletes/" + uid + "?team_id=" + tid
    assert (await client.get(url, headers=other)).status_code == 403
    assert (await client.get(url, headers=rival)).status_code == 404
    assert (await client.get(history, headers=coach)).status_code == 422
    assert (await client.get(history + "?athlete_id=" + uid, headers=other)).status_code == 422
    assert (await client.post(wellness, headers=athlete, json=check_in(day))).status_code == 201
    assert (await client.get(me, headers=athlete)).json()["wellness_score"]["value"] == 70
    assert (await client.get(url, headers=coach)).json()["wellness"] is None
    assert (
        await client.post(wellness, headers=athlete, json=check_in(day, shared_team_id=tid))
    ).status_code == 200
    assert (await client.get(url, headers=coach)).json()["wellness_score"]["value"] == 70
    assert (await client.delete(wellness + "/sharing/" + tid, headers=athlete)).status_code == 204
    assert (await client.get(url, headers=coach)).json()["wellness"] is None
    assert (await client.post(rest, headers=athlete, json={"day": day})).status_code == 204
    assert (await client.get(url, headers=coach)).json()["daily_load"]["value"] is None
    assert (
        await client.post(rest, headers=athlete, json={"day": day, "shared_team_id": tid})
    ).status_code == 204
    assert (await client.get(url, headers=coach)).json()["daily_load"]["value"] == 0
    for team_id in [None, tid]:
        assert (
            await client.post(training, headers=athlete, json=payload(team_id=team_id))
        ).status_code == 201
    assert (await client.get(me + "?day=2025-04-01", headers=athlete)).json()["daily_load"][
        "value"
    ] == 588
    path = history + f"?athlete_id={uid}&team_id={tid}&start=2025-04-01&until=2025-04-02"
    result = (await client.get(path, headers=coach)).json()["items"][0]
    assert result["daily_load"]["value"] == 294
    assert "private" not in str(result)
    owner = (await client.get(team, headers=coach)).json()["owner_id"]
    with database.session(UUID(owner)) as session:
        assert session.scalar(text("SELECT count(*) FROM loadlens.analytics_snapshots")) == 0
    assert (await client.delete(team + "/members/me", headers=athlete)).status_code == 204
    assert (await client.get(url, headers=coach)).status_code == 404


async def test_job(client: AsyncClient, people: list[Headers], migrator: Engine) -> None:
    athlete = people[2]
    assert run(migrator) >= 3
    query = text(
        "SELECT athlete_id, day, calculated_at FROM loadlens.analytics_snapshots ORDER BY 1,2"
    )
    with migrator.begin() as conn:
        first = conn.execute(query).all()
    assert len(first) >= 105
    run(migrator)
    with migrator.begin() as conn:
        assert conn.execute(query).all() == first
    daily = (await client.get(me, headers=athlete)).json()
    assert daily["calculation_version"] == "v1"
    assert daily["data_quality"]["provisional"]
    assert (await client.post(rest, headers=athlete, json={"day": daily["day"]})).status_code == 204
    run(migrator)
    assert (await client.get(me, headers=athlete)).json()["daily_load"]["value"] == 0
    tomorrow = (date.fromisoformat(daily["day"]) + timedelta(days=1)).isoformat()
    assert (await client.post(rest, headers=athlete, json={"day": tomorrow})).status_code == 422
    assert (await client.get(history + "?start=2020-01-01", headers=athlete)).status_code == 422
    assert (await client.get(me)).status_code == 401


async def test_timezone_rebuild(client: AsyncClient, people: list[Headers]) -> None:
    athlete = people[2]
    data = payload(session_at="2025-02-01T18:30:00Z")
    assert (await client.post(training, headers=athlete, json=data)).status_code == 201
    assert (await client.post(rest, headers=athlete, json={"day": "2025-02-01"})).status_code == 204
    path = history + "?start=2025-02-01&until=2025-02-03"
    old = (await client.get(path, headers=athlete)).json()["items"]
    assert [x["daily_load"]["value"] for x in old] == [0, 294]
    result = await client.patch("/api/v1/users/me", headers=athlete, json={"timezone": "UTC"})
    assert result.status_code == 200
    new = (await client.get(path, headers=athlete)).json()["items"]
    assert [x["daily_load"]["value"] for x in new] == [294, None]
    assert new[0]["timezone"] == "UTC"
