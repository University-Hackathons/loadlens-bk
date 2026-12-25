from datetime import UTC, datetime, timedelta
from uuid import UUID
from zoneinfo import ZoneInfo

import pytest
from httpx import AsyncClient
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session

from app.jobs.notifications import emit
from tests.integration.test_injuries import consent, subject
from tests.integration.test_injuries import payload as pain
from tests.integration.test_injuries import root as injuries
from tests.integration.test_planner import root as plans
from tests.integration.test_planner import setup
from tests.integration.test_teams import Headers, create
from tests.integration.test_training_history import payload
from tests.integration.test_training_history import url as logs
from tests.integration.test_wellness_history import payload as scores
from tests.integration.test_wellness_history import url as wellness

pytestmark = [pytest.mark.integration, pytest.mark.anyio]
base = "/api/v1/reports"
me = base + "/me"


async def test_empty_and_export_access(
    client: AsyncClient, people: list[Headers], migrator: Engine
) -> None:
    coach, rival, athlete, *_ = people
    team = await create(client, coach)
    path = base + team.removeprefix("/api/v1")
    empty = (await client.get(path, headers=coach)).json()
    assert empty["athletes"] == 0 and empty["days"] == []
    assert empty["total_load"] is empty["mean_wellness"] is empty["sus_score"] is None
    assert empty["compliance"]["combined"]["percent"] is None
    assert (await client.get(me + "?period=range", headers=athlete)).status_code == 422
    for actor, status in (({}, 401), (athlete, 403), (rival, 404)):
        assert (await client.get(path + "/export", headers=actor)).status_code == status
    assert (await client.get(me + "/export", headers=coach)).status_code == 403
    for url, user in ((path, coach), (me, athlete)):
        csv = await client.get(url + "/export", headers=user)
        assert csv.status_code == 200 and csv.headers["content-type"].startswith("text/csv")
        assert csv.headers["cache-control"] == "no-store"
        assert "section,date,metric,value" in csv.text
    with migrator.begin() as c:
        assert c.scalar(text("SELECT count(*) FROM loadlens.report_exports")) == 2


async def test_assignment_reports_and_privacy(
    client: AsyncClient, people: list[Headers], migrator: Engine
) -> None:
    coach, _, athlete, other, _ = people
    plan = await setup(client, people)
    team = plan["team_id"]
    path = base + "/teams/" + team
    uid = await subject(client, athlete)
    now = datetime.now(UTC)
    day = now.astimezone(ZoneInfo("Asia/Colombo")).date()
    at = (now - timedelta(hours=3)).isoformat()
    params = {
        "period": "season",
        "start": str(day - timedelta(days=1)),
        "until": str(day + timedelta(days=1)),
    }
    plan.update(session_at=at, status="scheduled")
    pid = (await client.post(plans, headers=coach, json=plan)).json()["id"]
    assert (
        await client.post(
            logs,
            headers=athlete,
            json=payload(session_at=at, team_id=team, planned_session_id=pid, notes="SECRET"),
        )
    ).status_code == 201
    await client.post(logs, headers=athlete, json=payload(session_at=at))
    for user, share in ((athlete, team), (other, None)):
        assert (
            await client.post(
                wellness, headers=user, json=scores(str(day), shared_team_id=share, notes="SECRET")
            )
        ).status_code == 201
    report = (await client.post(injuries, headers=athlete, json=pain)).json()
    assert (await client.get(path, params=params, headers=coach)).json()[
        "reported_injury_events"
    ] == 0
    share_path = injuries + "/" + report["id"] + "/share"
    await client.post(share_path, headers=athlete, json={**consent, "team_id": team})
    coach_id = await subject(client, coach)
    with Session(migrator) as s, s.begin():
        emit(s, coach_id, "red_flag", "fixture", team_id=UUID(team), member_id=uid, local_day=day)
        s.execute(
            text("""INSERT INTO loadlens.heat_assessments(id,venue_id,assessed_at,payload)
            VALUES(gen_random_uuid(),:venue,now(),jsonb_build_object(
            'recommendation','UNKNOWN','heat_index_c',NULL))"""),
            {"venue": plan["venue_id"]},
        )
    action = f"/api/v1/teams/{team}/dashboard/athletes/{uid}/actions"
    assert (
        await client.post(action, headers=coach, json={"kind": "adjustment", "note": "SECRET"})
    ).status_code == 201
    response = await client.get(path, params=params, headers=coach)
    assert response.status_code == 200, response.text
    data = response.json()
    assert "SECRET" not in response.text
    assert data["sessions"] == 1 and data["total_load"] == 294
    assert data["compliance"]["sessions"]["percent"] == 50
    assert len(data["athlete_compliance"]) == 2
    assert data["days"][-1]["wellness_samples"] == 1 and data["mean_wellness"] == 70
    assert data["coaching"]["adjustments"] == 1
    assert data["coaching"]["red_alerts_followed_by_adjustment"]["percent"] == 100
    assert data["reported_injury_events"] == 1 and data["training_days_lost"] is None
    assert data["heat_history"][0]["recommendation"] == "UNKNOWN"
    own = (await client.get(me, params=params, headers=athlete)).json()
    assert own["total_load"] == 588 and own["compliance"]["sessions"]["percent"] == 100
    session_day = datetime.fromisoformat(at).astimezone(ZoneInfo("Asia/Colombo")).date()
    prior = await client.get(
        me,
        headers=athlete,
        params={
            "period": "range",
            "start": str(session_day - timedelta(days=1)),
            "until": str(session_day),
        },
    )
    assert prior.json()["sessions"] == 0
    assert prior.json()["compliance"]["sessions"]["expected"] == 0
    assert sum(data["readiness"].values()) >= 2
    assert any(data["coaching"]["active_by_week"].values())
    await client.delete(share_path, headers=athlete)
    csv = await client.get(path + "/export", params=params, headers=coach)
    assert "reported_injury_events,0" in csv.text and "SECRET" not in csv.text
    assert str(uid) not in csv.text
