from datetime import date

import pytest
from httpx import AsyncClient
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from app.db.session import Database
from app.integrations.fcm import Result
from app.jobs.notifications import emit
from app.modules.notifications.delivery import deliver
from tests.integration.test_injuries import subject
from tests.integration.test_notifications import Provider, inbox, opt_in
from tests.integration.test_teams import Headers, create
from tests.integration.test_training_history import payload, url

pytestmark = [pytest.mark.integration, pytest.mark.anyio]
profile = "/api/v1/users/me"


async def test_language_roundtrip_and_errors(client: AsyncClient, people: list[Headers]) -> None:
    actor = people[2]
    name = "කවීෂා தமிழ் 🏃‍♀️"
    log = await client.post(url, headers=actor, json=payload(notes=name))
    assert log.status_code == 201
    path = url + "/" + log.json()["id"]
    original = None
    for lang in ("si", "ta", "en"):
        changed = await client.patch(
            profile, headers=actor, json={"language": lang, "display_name": name}
        )
        assert changed.status_code == 200
        persisted = (await client.get("/api/v1/auth/me", headers=actor)).json()
        assert persisted["language"] == lang and persisted["display_name"] == name
        saved = (await client.get(path, headers=actor)).json()
        assert saved["notes"] == name and saved["session_load"] == 294
        assessment = (await client.get("/api/v1/readiness/me", headers=actor)).json()
        assert assessment["explanation"]["key"].startswith("readiness.")
        assert "training_days" in assessment["explanation"]["parameters"]
        values = (assessment["metrics"], assessment["explanation"])
        if original is None:
            original = values
        assert values == original
        invalid = await client.patch(profile, headers=actor, json={"language": "fr"})
        assert invalid.status_code == 422 and invalid.json()["code"] == "unprocessable_entity"
        assert (await client.get("/api/v1/auth/me", headers=actor)).json()["language"] == lang


async def test_inbox_renders_current_preference(
    client: AsyncClient, people: list[Headers], database: Database, migrator: Engine
) -> None:
    actor = people[0]
    uid = await subject(client, actor)
    tid = (await create(client, actor)).split("/")[-1]
    await opt_in(client, actor)
    with Session(migrator) as session, session.begin():
        emit(
            session,
            uid,
            "weekly_summary",
            "week",
            team_id=tid,
            local_day=date(2026, 12, 14),
            session_count=17,
        )
    texts = set()
    for lang in ("en", "si", "ta"):
        await client.patch(profile, headers=actor, json={"language": lang})
        item = (await client.get(inbox, headers=actor)).json()["items"][0]
        message = item["message"]
        assert message["language"] == lang and message["key"] == "notifications.weekly_summary"
        assert message["parameters"] == {"week_start": "2026-12-14", "count": 17}
        assert "17" in message["text"] and "2026-12-14" in message["text"]
        texts.add(message["text"])
    assert len(texts) == 3
    provider = Provider(Result("sent"))
    assert deliver(migrator, database, provider) == 1 and provider.languages == ["ta"]
    marked = await client.patch(inbox + "/" + item["id"], headers=actor, json={"read": True})
    assert marked.json()["message"] == message
