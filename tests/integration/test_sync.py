import asyncio
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy import Engine, text

from app.db.session import Database
from app.modules.analytics import service as analytics
from tests.integration.test_teams import Headers, create
from tests.integration.test_training_history import payload as training
from tests.integration.test_training_history import url as logs
from tests.integration.test_wellness_history import payload as wellness
from tests.integration.test_wellness_history import url as checkins

pytestmark = [pytest.mark.integration, pytest.mark.anyio]
url = "/api/v1/sync/batch"
stamp = "2025-03-01T10:00:00+05:30"


async def identity(client: AsyncClient, headers: Headers) -> str:
    return str((await client.get("/api/v1/auth/me", headers=headers)).json()["id"])


def item(
    data: dict[str, object], kind: str = "training", operation: str = "create", **fields: object
) -> dict[str, Any]:
    return {"kind": kind, "operation": operation, "client_timestamp": stamp, "data": data, **fields}


def change(uid: str, version: int, **fields: object) -> dict[str, Any]:
    return item(
        {"idempotency_id": str(uuid4()), **fields},
        operation="update",
        record_id=uid,
        base_version=version,
    )


async def send(
    client: AsyncClient, actor: Headers, account: str, *records: object
) -> list[dict[str, Any]]:
    reply = await client.post(url, headers=actor, json={"account_id": account, "records": records})
    assert reply.status_code == 200, reply.text
    assert reply.json()["server_timestamp"].endswith("Z")
    return list(reply.json()["results"])


async def test_partial_replay_and_analytics(
    client: AsyncClient, people: list[Headers], migrator: Engine
) -> None:
    actor = people[2]
    uid = await identity(client, actor)
    now = datetime.now(UTC)
    today = date.fromisoformat(
        (await client.get(checkins + "/today", headers=actor)).json()["wellness_date"]
    )
    day = str(today - timedelta(days=1))
    log = training(session_at=now.isoformat())
    survey = wellness(day)
    records = [
        item(log),
        item(training(rpe=30)),
        item(survey, "wellness"),
        item(log),
        None,
        item(training(session_load=77)),
        item(training(athlete_id=uid)),
        item(training(role="coach")),
        item(training(), client_timestamp="2025-02-01T01:00:00"),
        item(wellness(str(today + timedelta(days=1))), "wellness"),
        item(training(planned_session_id=str(uuid4()))),
    ]
    first = await send(client, actor, uid, *records)
    assert [r["index"] for r in first] == list(range(len(records)))
    assert [r["status"] for r in first] == [
        "success",
        "validation_failure",
        "success",
        "duplicate",
    ] + ["validation_failure"] * 7
    assert first[0]["version"] == 1 and first[0]["processed_at"] != stamp
    assert first[3]["processed_at"] == first[0]["processed_at"]
    assert first[3]["record_id"] == first[0]["record_id"]
    repeated = await send(client, actor, uid, *records)
    assert [r["status"] for r in repeated].count("duplicate") == 3
    assert all(r["status"] != "success" for r in repeated)
    assert (await client.post(logs, headers=actor, json=log)).status_code == 200
    assert (await client.post(checkins, headers=actor, json=survey)).status_code == 200
    assert (await client.get(logs, headers=actor)).json()["total"] == 1
    with migrator.begin() as c:
        args = {"id": uid, "day": today}
        assert (
            c.scalar(
                text("""SELECT payload->'daily_load'->'value' FROM loadlens.analytics_snapshots
            WHERE athlete_id=:id AND day=:day"""),
                args,
            )
            == 294
        )
        assert (
            c.scalar(
                text("""SELECT payload->'wellness'->>'mood' FROM loadlens.analytics_snapshots
            WHERE athlete_id=:id AND day=:day-1"""),
                args,
            )
            == "50"
        )
        assert (
            c.scalar(text("SELECT count(*) FROM loadlens.sync_receipts WHERE athlete_id=:id"), args)
            == 2
        )


async def test_competing_and_deleted_training(client: AsyncClient, people: list[Headers]) -> None:
    actor = people[2]
    uid = await identity(client, actor)
    data = training()
    log = (await client.post(logs, headers=actor, json=data)).json()
    assert (await send(client, actor, uid, item(data)))[0]["status"] == "duplicate"
    target = log["id"]
    edits = [change(target, 1, rpe=r) for r in (4, 8)]
    replies = await asyncio.gather(*(send(client, actor, uid, e) for e in edits))
    assert sorted(r[0]["status"] for r in replies) == ["conflict", "success"]
    assert all(r[0]["version"] == 2 for r in replies)
    edit = edits[next(i for i, r in enumerate(replies) if r[0]["status"] == "success")]
    assert (await send(client, actor, uid, edit))[0]["status"] == "duplicate"
    changed = {**edit, "data": {**edit["data"], "rpe": 1}}
    assert (await send(client, actor, uid, changed))[0]["reason"] == "key_reused"
    assert (
        await client.post(
            logs, headers=actor, json=training(idempotency_id=edit["data"]["idempotency_id"])
        )
    ).status_code == 409
    path = logs + "/" + target
    assert (await client.get(path, headers=actor)).json()["session_load"] == 42 * edit["data"][
        "rpe"
    ]
    assert (await client.patch(path, headers=actor, json={"rpe": 5})).json()["version"] == 3
    stale = await send(client, actor, uid, change(target, 2, rpe=2))
    assert stale[0]["reason"] == "stale_version" and stale[0]["version"] == 3
    delete = item(
        {"idempotency_id": str(uuid4())}, operation="delete", record_id=target, base_version=3
    )
    results = await send(client, actor, uid, delete, delete, item(data))
    assert [r["status"] for r in results] == ["success", "duplicate", "duplicate"]
    assert (await client.get(path, headers=actor)).status_code == 404
    assert (await client.post(logs, headers=actor, json=data)).status_code == 409


async def test_wellness_compare_and_swap(client: AsyncClient, people: list[Headers]) -> None:
    actor = people[2]
    uid = await identity(client, actor)
    day = (await client.get(checkins + "/today", headers=actor)).json()["wellness_date"]
    first = wellness(day)
    current = (await client.post(checkins, headers=actor, json=first)).json()
    edit = item(
        wellness(day, mood=1), "wellness", "update", record_id=current["id"], base_version=1
    )
    results = await send(
        client, actor, uid, item(first, "wellness"), item(wellness(day), "wellness"), edit, edit
    )
    assert [r["status"] for r in results] == ["duplicate", "conflict", "success", "duplicate"]
    assert results[1]["reason"] == "day_exists"
    assert results[2]["version"] == 2
    latest = (await client.post(checkins, headers=actor, json=wellness(day, mood=4))).json()
    assert latest["version"] == 3
    stale = {**edit, "base_version": 2, "data": wellness(day)}
    results = await send(client, actor, uid, edit, stale)
    assert results[0]["status"] == "duplicate" and results[0]["version"] == 2
    assert results[1]["reason"] == "stale_version" and results[1]["version"] == 3
    assert (await client.get(checkins + "/today", headers=actor)).json()["record"]["mood"] == 4


async def test_scope_and_bounds(
    client: AsyncClient, people: list[Headers], database: Database, signed: Callable[..., str]
) -> None:
    coach, _, actor, other, _ = people
    uid = await identity(client, actor)
    peer = await identity(client, other)
    batch = {"account_id": uid, "records": [item(training())]}
    expired = {"Authorization": "Bearer " + signed(sub=uid, exp=10)}
    for headers, status in (({}, 401), (expired, 401), (coach, 403), (other, 403)):
        assert (await client.post(url, headers=headers, json=batch)).status_code == status
    for invalid in ([], [None] * 51):
        assert (
            await client.post(url, headers=actor, json={**batch, "records": invalid})
        ).status_code == 422
    team = (await create(client, coach)).split("/")[-1]
    good, failed, private = await send(
        client,
        actor,
        uid,
        *batch["records"],
        item(training(team_id=team)),
        item(wellness("2025-04-01", shared_team_id=team), "wellness"),
    )
    assert failed["reason"] == private["reason"] == "unavailable"
    cross = await send(client, other, peer, change(good["record_id"], 1, rpe=1))
    assert cross[0]["reason"] == "unavailable" and cross[0]["version"] is None
    with database.session(UUID(peer)) as s:
        assert s.scalar(text("SELECT count(*) FROM loadlens.sync_receipts")) == 0
    assert (await client.get(logs, headers=other)).json()["total"] == 0


async def test_interrupted_then_retried(
    client: AsyncClient, people: list[Headers], monkeypatch: pytest.MonkeyPatch, migrator: Engine
) -> None:
    actor = people[2]
    uid = await identity(client, actor)
    records = [item(training()), item(wellness("2025-03-01"), "wellness")]

    def interrupt(*args: object) -> None:
        raise RuntimeError("simulated interruption")

    with monkeypatch.context() as patch:
        patch.setattr(analytics, "snapshots", interrupt)
        response = await client.post(
            url, headers=actor, json={"account_id": uid, "records": records}
        )
        assert response.status_code == 500 and "simulated" not in response.text
    with migrator.begin() as c:
        for table in ("training_logs", "wellness_logs", "wellness_submissions", "sync_receipts"):
            assert (
                c.scalar(
                    text(f"SELECT count(*) FROM loadlens.{table} WHERE athlete_id=:id"), {"id": uid}
                )
                == 0
            )
    # Two callers retry without knowing whether a prior response arrived.
    results = await asyncio.gather(*(send(client, actor, uid, *records) for _ in range(2)))
    assert sorted([r["status"] for r in rows] for rows in results) == [
        ["duplicate"] * 2,
        ["success"] * 2,
    ]


async def test_offline_ratings_preserve_privacy(client: AsyncClient, people: list[Headers]) -> None:
    from tests.integration.test_coach_risk import join

    coach, _, actor, *_ = people
    team = await create(client, coach)
    tid = team.split("/")[-1]
    uid = await join(client, team, coach, actor)
    day = (await client.get(checkins + "/today", headers=actor)).json()["wellness_date"]
    first = wellness(day, shared_team_id=tid)
    current = (await client.post(checkins, headers=actor, json=first)).json()
    data = wellness(day, mood=1)
    del data["notes"]
    edit = item(data, "wellness", "update", record_id=current["id"], base_version=1)
    altered = {**edit, "data": {**data, "notes": None}}
    saved, reused = await send(client, actor, uid, edit, altered)
    assert saved["version"] == 2 and reused["reason"] == "key_reused"
    current = (await client.get(checkins + "/today", headers=actor)).json()["record"]
    assert current["notes"] == "private" and current["shared_team_id"] == tid
    await client.delete(team + "/members/me", headers=actor)
    patch = {**edit, "base_version": 2, "data": {**data, "mood": 4, "idempotency_id": str(uuid4())}}
    assert (await send(client, actor, uid, patch))[0]["reason"] == "unavailable"
    await join(client, team, coach, actor)
    assert (await send(client, actor, uid, patch))[0]["reason"] == "unavailable"
    coach_view = await client.get(checkins, params={"team_id": tid}, headers=coach)
    assert coach_view.json()["total"] == 0
    patch["data"]["shared_team_id"] = None
    assert (await send(client, actor, uid, patch))[0]["version"] == 3
    assert (await client.get(checkins + "/today", headers=actor)).json()["record"][
        "shared_team_id"
    ] is None
