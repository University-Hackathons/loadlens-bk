import json
import time
from collections.abc import AsyncIterator, Callable
from uuid import uuid4

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr

from app.core.config import Settings
from app.main import create_app

LOCAL_URL = "postgresql://loadlens_runtime:test-only@127.0.0.1:1/loadlens_test"


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture
def settings() -> Settings:
    return Settings(
        _env_file=None,
        app_env="test",
        supabase_issuer="https://project.example/auth/v1",
        database_url=SecretStr(LOCAL_URL),
        cors_origins=["http://localhost:3000"],
    )


@pytest.fixture
def app(settings: Settings) -> FastAPI:
    return create_app(settings)


@pytest.fixture
async def client(app: FastAPI) -> AsyncIterator[AsyncClient]:
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client,
    ):
        yield client


@pytest.fixture
def signed(app: FastAPI, monkeypatch: pytest.MonkeyPatch) -> Callable[..., str]:
    private = ec.generate_private_key(ec.SECP256R1())
    jwk = json.loads(jwt.algorithms.ECAlgorithm.to_jwk(private.public_key()))
    jwk.update(kid="test", alg="ES256", use="sig")
    monkeypatch.setattr(jwt.PyJWKClient, "fetch_data", lambda self: {"keys": [jwk]})
    issuer = "https://project.example/auth/v1"

    def encode(**overrides: object) -> str:
        now = int(time.time())
        claims = {
            "sub": str(uuid4()),
            "session_id": str(uuid4()),
            "role": "authenticated",
            "aud": "authenticated",
            "iss": issuer,
            "iat": now,
            "exp": now + 300,
            "user_metadata": {"role": "admin"},
            **overrides,
        }
        return jwt.encode(claims, private, algorithm="ES256", headers={"kid": "test"})

    return encode
