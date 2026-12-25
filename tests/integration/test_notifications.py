from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from uuid import UUID
from zoneinfo import ZoneInfo

import pytest
from httpx import AsyncClient
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.db.session import Database
from app.integrations.fcm import Result
from app.jobs.notifications import emit, schedule
from app.modules.notifications.delivery import deliver
from app.modules.readiness.service import Readiness, policy
from tests.integration.test_coach_risk import join, seed
from tests.integration.test_injuries import consent, payload, root, subject
from tests.integration.test_planner import root as plans
from tests.integration.test_planner import setup
from tests.integration.test_teams import Headers, create

pytestmark = [pytest.mark.integration, pytest.mark.anyio]
inbox = "/api/v1/notifications"
prefs = "/api/v1/notification-preferences"
devices = "/api/v1/push-subscriptions"
device = {"token": "fcm-token-" + "A" * 128}


class Provider:
    def __init__(self, *results: Result):
        self.results = list(results)
        self.sent: list[UUID] = []
        self.languages: list[str] = []

    def send(self, token: str, notification_id: UUID, language: str = "en") -> Result:
        self.languages.append(language)
        assert token == device["token"]
        self.sent.append(notification_id)
        return self.results.pop(0)


async def opt_in(client: AsyncClient, actor: Headers) -> str:
    response = await client.patch(prefs, headers=actor, json={"push_enabled": True})
    assert response.json()["push_enabled"]
    registered = await client.post(devices, headers=actor, json=device)
    assert device["token"] not in registered.text
    return str(registered.json()["id"])


async def test_inbox_permission_and_devices(
    client: AsyncClient, people: list[Headers], migrator: Engine
) -> None:
    a, b = people[2:4]
    for path in [prefs, devices, inbox]:
        assert (await client.get(path)).status_code == 401
    assert not (await client.get(prefs, headers=a)).json()["push_enabled"]
    assert (await client.patch(prefs, headers=a, json={"wellness_hour": 24})).status_code == 422
    sid = await opt_in(client, a)
    assert await opt_in(client, a) == sid
    assert (await client.get(devices, headers=b)).json() == []
    assert (await client.post(devices, headers=b, json=device)).status_code == 409
    assert (await client.delete(devices + "/" + sid, headers=b)).status_code == 404
    uid = await subject(client, a)
    with Session(migrator) as s, s.begin():
        for _ in range(2):
            emit(s, uid, "wellness_reminder", "once")
    page = (await client.get(inbox, headers=a)).json()
    assert page["unread_count"] == page["total"] == 1
    assert (await client.get(inbox, headers=b)).json()["total"] == 0
    path = inbox + "/" + page["items"][0]["id"]
    assert (await client.patch(path, headers=b, json={"read": True})).status_code == 404
    assert (await client.patch(path, headers=a, json={"read": True})).json()["read_at"]
    assert (await client.get(inbox + "?unread_only=true", headers=a)).json()["items"] == []
    assert (await client.patch(path, headers=a, json={"read": False})).json()["read_at"] is None
    dashboard = await client.get("/api/v1/dashboard/athlete", headers=a)
    assert dashboard.json()["unread_notification_count"]["value"] == 1
    assert (await client.post(inbox + "/read-all", headers=a)).status_code == 200
    assert (await client.delete(devices + "/" + sid, headers=a)).status_code == 204
    await client.patch(prefs, headers=a, json={"muted": ["wellness_reminder"]})
    with Session(migrator) as s, s.begin():
        emit(s, uid, "wellness_reminder", "muted")
    assert (await client.get(inbox, headers=a)).json()["unread_count"] == 0


async def test_injury_alert_and_retry(
    client: AsyncClient, people: list[Headers], migrator: Engine, database: Database
) -> None:
    coach, rival, athlete, *_ = people
    team = await create(client, coach)
    await join(client, team, coach, athlete)
    await opt_in(client, coach)
    path = (
        root
        + "/"
        + (await client.post(root, headers=athlete, json=payload)).json()["id"]
        + "/share"
    )
    assert (await client.get(inbox, headers=coach)).json()["total"] == 0
    grant = {**consent, "team_id": team.split("/")[-1]}
    assert (await client.post(path, headers=athlete, json=grant)).status_code == 200
    assert (await client.get(inbox, headers=rival)).json()["items"] == []
    result = await client.get(inbox, headers=coach)
    assert result.json()["items"][0]["kind"] == "pain_report"
    assert "knee" not in result.text and "confidential" not in result.text
    provider = Provider(Result("retry", 120), Result("sent"), Result("invalid"))
    assert deliver(migrator, database, provider) == 1
    assert deliver(migrator, database, provider) == 0
    with migrator.begin() as c:
        assert c.scalar(text("SELECT attempts FROM loadlens.notification_delivery")) == 1
        c.execute(text("UPDATE loadlens.notification_delivery SET next_at=now()"))
    with ThreadPoolExecutor(2) as pool:
        assert sum(pool.map(lambda _: deliver(migrator, database, provider), range(2))) == 1
    assert len(provider.sent) == 2 and provider.sent[0] == provider.sent[1]
    with migrator.begin() as c:
        assert c.scalar(text("SELECT state FROM loadlens.notification_delivery")) == "sent"
    await client.delete(path, headers=athlete)
    assert (await client.get(inbox, headers=coach)).json()["total"] == 0
    await client.post(path, headers=athlete, json=grant)
    await client.delete(path, headers=athlete)
    assert deliver(migrator, database, provider) == 1
    assert len(provider.sent) == 2
    await client.post(path, headers=athlete, json=grant)
    assert deliver(migrator, database, provider) == 1
    assert (await client.get(devices, headers=coach)).json() == []


async def test_jobs(
    client: AsyncClient,
    people: list[Headers],
    migrator: Engine,
    database: Database,
    settings: Settings,
) -> None:
    coach, rival, athlete, other, silent = people
    team = await create(client, coach)
    tid = team.split("/")[-1]
    uid = await join(client, team, coach, athlete)
    now = datetime.now(ZoneInfo("Asia/Colombo")).replace(hour=13, minute=0)
    seed(migrator, tid, uid, now.date(), "Player", True)
    await client.patch(prefs, headers=silent, json={"enabled": False})
    engine = Readiness(policy(settings))
    with ThreadPoolExecutor(2) as pool:
        list(pool.map(lambda _: schedule(migrator, database, engine, now), range(2)))
    schedule(migrator, database, engine, now)
    assert (await client.get(inbox, headers=silent)).json()["total"] == 0
    assert (await client.get(inbox, headers=other)).json()["total"] == 1
    assert (await client.get(inbox, headers=athlete)).json()["total"] == 0
    assert (await client.get(inbox, headers=rival)).json()["total"] == 0
    result = (await client.get(inbox, headers=coach)).json()
    assert sorted(r["kind"] for r in result["items"]) == ["red_flag", "weekly_summary"]
    weekly_count = next(r for r in result["items"] if r["kind"] == "weekly_summary")[
        "session_count"
    ]
    assert weekly_count > 0
    with migrator.begin() as c:
        assert c.scalar(text("SELECT count(*) FROM loadlens.weekly_reports")) == 4
        assert (
            c.scalar(
                text("SELECT sessions FROM loadlens.weekly_reports WHERE team_id=:id"), {"id": tid}
            )
            == weekly_count
        )
        assert (
            c.scalar(
                text("SELECT total_load FROM loadlens.weekly_reports WHERE actor_id=:id"),
                {"id": uid},
            )
            > 0
        )
    with migrator.begin() as c:
        for name in ("analytics", "readiness"):
            assert c.scalar(
                text(f"SELECT count(*) FROM loadlens.{name}_snapshots WHERE athlete_id=:id"),
                {"id": uid},
            )
    await client.delete(team + "/members/me", headers=athlete)
    assert (await client.get(inbox, headers=coach)).json()["total"] == 1


async def test_plans_and_missing_log(
    client: AsyncClient,
    people: list[Headers],
    migrator: Engine,
    database: Database,
    settings: Settings,
) -> None:
    coach, _, athlete, logged, *_ = people
    plan = await setup(client, people)
    now = datetime.now(UTC)
    plan.update(status="scheduled", session_at=(now - timedelta(hours=2)).isoformat())
    response = await client.post(plans, headers=coach, json=plan)
    assert response.status_code == 201, response.text
    pid = response.json()["id"]
    logged_id = await subject(client, logged)
    with migrator.begin() as c:
        c.execute(
            text("""INSERT INTO loadlens.training_logs(id,athlete_id,team_id,
          planned_session_id,session_at,activity,duration_minutes,rpe,idempotency_id,submission_hash)
          VALUES(gen_random_uuid(),:uid,:team,:pid,:time,'practice',30,3,gen_random_uuid(),'test')"""),
            {"uid": logged_id, "team": plan["team_id"], "pid": pid, "time": plan["session_at"]},
        )
    for tick in (now, now + timedelta(minutes=16)):
        schedule(migrator, database, Readiness(policy(settings)), tick)
    for actor, expected in ((athlete, 1), (logged, 0)):
        items = (await client.get(inbox, headers=actor)).json()["items"]
        assert sum(i["kind"] == "training_reminder" for i in items) == expected
        assert sum(i["kind"] == "session_update" for i in items) == 1


async def test_stop_delivery(
    client: AsyncClient, people: list[Headers], migrator: Engine, database: Database
) -> None:
    athlete = people[2]
    uid = await subject(client, athlete)
    await opt_in(client, athlete)
    today = datetime.now(ZoneInfo("Asia/Colombo")).date()
    provider = Provider(Result("sent"))
    with Session(migrator) as s, s.begin():
        emit(s, uid, "wellness_reminder", "one", local_day=today)
    await client.patch(prefs, headers=athlete, json={"push_enabled": False})
    assert deliver(migrator, database, provider) == 0
    await opt_in(client, athlete)
    with Session(migrator) as s, s.begin():
        emit(s, uid, "wellness_reminder", "two", local_day=today)
    assert (await client.delete(devices + "/session", headers=athlete)).status_code == 204
    assert deliver(migrator, database, provider) == 0
    await opt_in(client, athlete)
    with Session(migrator) as s, s.begin():
        emit(s, uid, "wellness_reminder", "three", local_day=today)
        s.execute(text("DELETE FROM auth.sessions WHERE user_id=:uid"), {"uid": uid})
    assert deliver(migrator, database, provider) == 1
    assert not provider.sent


async def test_plan_notifications_coalesce_edits_and_retries(
    client: AsyncClient, people: list[Headers]
) -> None:
    coach, _, athlete, *_ = people
    proposal = await setup(client, people)
    draft = (await client.post(plans, headers=coach, json=proposal)).json()
    path = plans + "/" + draft["id"]
    params = {"team_id": draft["team_id"]}
    assert (await client.get(inbox, headers=athlete)).json()["items"] == []
    for patch in ({"status": "scheduled"}, {"expected_rpe": 6}, {"expected_rpe": 6}):
        response = await client.patch(path, headers=coach, params=params, json=patch)
        assert response.status_code == 200, response.text
    for _ in range(2):
        assert (
            await client.post(path + "/cancel", headers=coach, params=params)
        ).status_code == 200
    result = (await client.get(inbox + "?limit=2", headers=athlete)).json()
    assert result["has_more"] and result["total"] == 3
    assert all(item["plan_id"] == draft["id"] for item in result["items"])


async def test_retry_limit_and_permanent_failure(
    client: AsyncClient, people: list[Headers], migrator: Engine, database: Database
) -> None:
    actor = people[2]
    await opt_in(client, actor)
    uid = await subject(client, actor)
    provider = Provider(*([Result("retry")] * 6), Result("failed"))
    day = datetime.now(ZoneInfo("Asia/Colombo")).date()
    for key, attempts in (("temporary", 6), ("permanent", 1)):
        with Session(migrator) as s, s.begin():
            emit(s, uid, "wellness_reminder", key, local_day=day)
        for _ in range(attempts):
            with migrator.begin() as c:
                c.execute(text("UPDATE loadlens.notification_delivery SET next_at=now()"))
            assert deliver(migrator, database, provider) == 1
        assert deliver(migrator, database, provider) == 0
    with migrator.begin() as c:
        assert sorted(
            c.scalars(
                text("""SELECT attempts FROM loadlens.notification_delivery
            WHERE state='failed'""")
            )
        ) == [1, 6]
    assert len(provider.sent) == 7
