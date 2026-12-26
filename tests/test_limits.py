from collections.abc import AsyncIterator, Callable
from uuid import uuid4

import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from app.api.dependencies.authentication import Actor
from app.core import limits

pytestmark = pytest.mark.anyio


async def test_body_limit(client: AsyncClient) -> None:
    async def chunks() -> AsyncIterator[bytes]:
        for _ in range(3):
            yield b" " * 1048576

    for body in (b"x" * 2097153, chunks()):
        r = await client.post(
            "/api/v1/sync/batch", content=body, headers={"Content-Type": "application/json"}
        )
        assert r.status_code == 413, r.text
        assert r.json() == {
            "code": "request_entity_too_large",
            "request_id": r.headers["x-request-id"],
        }
        assert r.headers["cache-control"] == "no-store"


async def test_budget(
    app: FastAPI, client: AsyncClient, signed: Callable[..., str], monkeypatch: pytest.MonkeyPatch
) -> None:
    @app.get("/budget")
    def probe(actor: Actor) -> bool:
        return True

    clock = 1.0
    monkeypatch.setattr(limits, "monotonic", lambda: clock)
    app.state.account_budget = limits.AccountBudget(1)
    uid = str(uuid4())

    async def request(user: str) -> int:
        r = await client.get(
            "/budget",
            headers={
                "Authorization": "Bearer " + signed(sub=user),
                "Origin": "http://localhost:3000",
            },
        )
        if r.status_code == 429:
            assert r.headers["retry-after"] == "60"
            assert "X-Total-Count" in r.headers["access-control-expose-headers"]
        return r.status_code

    assert await request(uid) == 200
    assert await request(uid) == 429
    assert await request(str(uuid4())) == 200
    clock += 60
    assert await request(uid) == 200
