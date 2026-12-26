from collections.abc import Callable
from uuid import uuid4

import pytest
from fastapi import FastAPI
from httpx import AsyncClient
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session

from app.api.v1.heat import provider
from app.integrations.open_meteo import Weather
from app.jobs.demo.__main__ import run
from app.jobs.demo.scenarios import SPORTS, key

pytestmark = [pytest.mark.integration, pytest.mark.anyio]


class Unavailable:
    def get(self, latitude: float, longitude: float) -> Weather:
        return Weather(issue="heat.provider_unavailable")


async def test_demo(
    client: AsyncClient, app: FastAPI, migrator: Engine, signed: Callable[..., str]
) -> None:
    if migrator.url.database != "loadlens_demo_test":
        with Session(migrator) as s, pytest.raises(ValueError):
            run(s, "reset")
        return
    auth = {}
    sessions = []
    with Session(migrator) as s, s.begin():
        assert run(s, "seed")["synthetic"] == "seeded"
        assert run(s, "seed")["synthetic"] == "already seeded"
        examples = run(s, "examples")
        assert s.scalar(text("SELECT count(*) FROM loadlens.weekly_reports")) == 88
        assert s.scalar(text("SELECT count(*) FROM loadlens.training_logs")) == 860
        assert s.scalar(text("SELECT count(*) FROM loadlens.injury_reports")) == 2
        assert s.scalar(text("SELECT count(*) FROM loadlens.heat_assessments")) == 4
        assert s.scalar(text("SELECT count(*) FROM loadlens.notifications")) == 49
        assert (
            s.scalar(
                text(
                    "SELECT count(*) FROM loadlens.weekly_reports "
                    "WHERE team_id IS NOT NULL AND logged>0"
                )
            )
            == 8
        )
        rows = s.execute(text("SELECT handle,id FROM loadlens_demo.identities")).all()
        for row in rows:
            sid = uuid4()
            sessions.append(sid)
            s.execute(
                text("INSERT INTO auth.sessions(id,user_id) VALUES(:sid,:uid)"),
                {"sid": sid, "uid": row.id},
            )
            auth[row.handle] = {
                "Authorization": "Bearer " + signed(sub=str(row.id), session_id=str(sid))
            }
    app.dependency_overrides[provider] = Unavailable
    try:
        for number, status in enumerate(
            ["GREEN", "AMBER", "RED", "INSUFFICIENT_DATA", "INSUFFICIENT_DATA"], 1
        ):
            data = (
                await client.get("/api/v1/readiness/me", headers=auth[f"athlete{number:02}"])
            ).json()
            assert data["status"] == status and data["rule_mode"] == "demonstration"
            if number == 1:
                assert not data["triggered_indicators"]
        coach = auth["coach01"]
        team = {"team_id": str(key(SPORTS[0]))}
        assert (await client.get("/api/v1/reports/teams/" + team["team_id"], headers=coach)).json()[
            "athletes"
        ] == 10
        reply = await client.post(
            "/api/v1/planned-sessions/preview", json=examples["preview"], headers=coach
        )
        assert reply.status_code == 200, reply.text
        assert reply.json()["estimated_load"] == 300
        assert reply.json()["athletes"][0]["assignment"]["estimated_load"] == 105
        for status in ("success", "duplicate"):
            result = await client.post(
                "/api/v1/sync/batch", headers=auth["athlete01"], json=examples["sync"]
            )
            assert result.json()["results"][0]["status"] == status
        with Session(migrator) as s, s.begin():
            s.execute(
                text("INSERT INTO loadlens.institutions VALUES(gen_random_uuid(),'Other',false)")
            )
            with pytest.raises(ValueError, match="ownership"):
                run(s, "reset")
            assert s.scalar(text("SELECT count(*) FROM loadlens.training_logs")) == 861
            s.rollback()
    finally:
        app.dependency_overrides.pop(provider)
        with Session(migrator) as s, s.begin():
            assert run(s, "reset")["synthetic"] == "reset"
            assert run(s, "reset")["synthetic"] == "already reset"
            assert s.scalar(text("SELECT count(*) FROM loadlens.profiles")) == 0
            assert s.scalar(text("SELECT count(*) FROM loadlens_demo.identities")) == 22
            s.execute(text("DELETE FROM auth.sessions WHERE id=ANY(:ids)"), {"ids": sessions})
