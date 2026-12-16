from collections.abc import Callable

import pytest
from httpx import AsyncClient


@pytest.mark.anyio
async def test_invalid_tokens(client: AsyncClient, signed: Callable[..., str]) -> None:
    token = signed()
    for bad in [
        "broken",
        token.rsplit(".", 1)[0] + ".AAAA",
        signed(exp=1),
        signed(aud="other"),
        signed(iss="https://other.example/auth/v1"),
        signed(role="service_role"),
        signed(sub="broken"),
        signed(is_anonymous=True),
    ]:
        response = await client.get("/api/v1/auth/me", headers={"Authorization": "Bearer " + bad})
        assert response.status_code == 401


@pytest.mark.anyio
async def test_protected_methods_require_tokens(client: AsyncClient) -> None:
    for method, path in (
        ("GET", "auth/me"),
        ("POST", "auth/bootstrap"),
        ("PATCH", "users/me"),
        ("DELETE", "users/me"),
    ):
        response = await client.request(method, "/api/v1/" + path)
        assert response.status_code == 401
        assert response.headers["www-authenticate"] == "Bearer"
        assert response.headers["cache-control"] == "no-store"
