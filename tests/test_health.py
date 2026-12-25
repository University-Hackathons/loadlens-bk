import json
from uuid import uuid4

import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from app.api.dependencies.authorization import RequestSession
from app.core.logging import JsonFormatter
from app.db.session import Database

pytestmark = pytest.mark.anyio


async def test_health_without_database(client: AsyncClient) -> None:
    response = await client.get("/api/v1/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
    assert response.headers["X-Request-ID"]


async def test_ready_success(client: AsyncClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(Database, "ready", lambda self: True)
    response = await client.get("/api/v1/ready")
    assert response.status_code == 200
    assert response.json() == {"status": "ready"}


async def test_unavailable_database(client: AsyncClient) -> None:
    response = await client.get("/api/v1/ready")
    assert response.status_code == 503
    assert response.json() == {
        "code": "service_unavailable",
        "request_id": response.headers["X-Request-ID"],
    }


async def test_docs(client: AsyncClient) -> None:
    assert (await client.get("/docs")).status_code == 200
    schema = (await client.get("/openapi.json")).json()
    assert {path for path in schema["paths"] if not path.startswith("/api/v1/teams")} == {
        "/api/v1/admin/stats",
        "/api/v1/admin/users",
        "/api/v1/admin/teams",
        "/api/v1/admin/institutions",
        "/api/v1/admin/audit",
        "/api/v1/admin/actions",
        "/api/v1/health",
        "/api/v1/heat/forecast",
        "/api/v1/heat/assessment",
        "/api/v1/heat/assessment/history",
        "/api/v1/dashboard/athlete",
        "/api/v1/reports/me",
        "/api/v1/reports/me/export",
        "/api/v1/reports/teams/{team_id}",
        "/api/v1/reports/teams/{team_id}/export",
        "/api/v1/sync/batch",
        "/api/v1/notifications",
        "/api/v1/notifications/read-all",
        "/api/v1/notifications/{notification_id}",
        "/api/v1/notification-preferences",
        "/api/v1/push-subscriptions",
        "/api/v1/push-subscriptions/session",
        "/api/v1/push-subscriptions/{subscription_id}",
        "/api/v1/injury-reports",
        "/api/v1/injury-reports/notifications",
        "/api/v1/injury-reports/{report_id}",
        "/api/v1/injury-reports/{report_id}/share",
        "/api/v1/injury-reports/{report_id}/close",
        "/api/v1/injury-reports/{report_id}/acknowledge",
        "/api/v1/injury-reports/{report_id}/follow-up",
        "/api/v1/injury-reports/guidance",
        "/api/v1/planned-sessions",
        "/api/v1/planned-sessions/preview",
        "/api/v1/planned-sessions/upcoming",
        "/api/v1/planned-sessions/{plan_id}",
        "/api/v1/planned-sessions/{plan_id}/cancel",
        "/api/v1/planned-sessions/{plan_id}/adjustments",
        "/api/v1/readiness/me",
        "/api/v1/readiness/history",
        "/api/v1/readiness/athletes/{athlete_id}",
        "/api/v1/readiness/recalculate",
        "/api/v1/analytics/me",
        "/api/v1/analytics/athletes/{athlete_id}",
        "/api/v1/analytics/history",
        "/api/v1/analytics/rest-days",
        "/api/v1/analytics/rest-days/{day}",
        "/api/v1/wellness-logs",
        "/api/v1/wellness-logs/today",
        "/api/v1/wellness-logs/sharing/{team_id}",
        "/api/v1/training-logs",
        "/api/v1/training-logs/planned-sessions",
        "/api/v1/training-logs/{log_id}",
        "/api/v1/ready",
        "/api/v1/auth/bootstrap",
        "/api/v1/auth/me",
        "/api/v1/users/me",
    }
    team_paths = {p for p in schema["paths"] if p.startswith("/api/v1/teams")}
    assert len(team_paths) == 19
    for p in team_paths:
        for operation in schema["paths"][p].values():
            assert operation["security"] == [{"HTTPBearer": []}]
    for path in (
        "admin/stats",
        "admin/users",
        "admin/teams",
        "admin/institutions",
        "admin/audit",
        "admin/actions",
        "auth/bootstrap",
        "dashboard/athlete",
        "reports/me",
        "reports/me/export",
        "reports/teams/{team_id}",
        "reports/teams/{team_id}/export",
        "sync/batch",
        "notifications",
        "notifications/read-all",
        "notifications/{notification_id}",
        "notification-preferences",
        "push-subscriptions",
        "push-subscriptions/session",
        "push-subscriptions/{subscription_id}",
        "injury-reports",
        "injury-reports/notifications",
        "injury-reports/{report_id}",
        "injury-reports/{report_id}/share",
        "injury-reports/{report_id}/close",
        "injury-reports/{report_id}/acknowledge",
        "injury-reports/{report_id}/follow-up",
        "planned-sessions",
        "planned-sessions/preview",
        "planned-sessions/upcoming",
        "planned-sessions/{plan_id}",
        "planned-sessions/{plan_id}/cancel",
        "planned-sessions/{plan_id}/adjustments",
        "heat/forecast",
        "heat/assessment",
        "heat/assessment/history",
        "readiness/me",
        "readiness/history",
        "readiness/athletes/{athlete_id}",
        "readiness/recalculate",
        "analytics/me",
        "analytics/history",
        "analytics/athletes/{athlete_id}",
        "analytics/rest-days",
        "analytics/rest-days/{day}",
        "wellness-logs",
        "wellness-logs/today",
        "wellness-logs/sharing/{team_id}",
        "auth/me",
        "users/me",
        "training-logs",
        "training-logs/{log_id}",
        "training-logs/planned-sessions",
    ):
        for operation in schema["paths"][f"/api/v1/{path}"].values():
            assert operation["security"] == [{"HTTPBearer": []}]
            assert "401" in operation["responses"]
    assert "content" not in schema["paths"]["/api/v1/users/me"]["delete"]["responses"]["202"]
    assert "503" in schema["paths"]["/api/v1/ready"]["get"]["responses"]


async def test_cors(client: AsyncClient) -> None:
    origin = "http://localhost:3000"
    headers = {"Origin": origin, "Access-Control-Request-Method": "GET"}
    allowed = await client.options("/api/v1/health", headers=headers)
    assert allowed.headers["access-control-allow-origin"] == origin
    headers["Origin"] = "https://example.org"
    denied = await client.options("/api/v1/health", headers=headers)
    assert denied.status_code == 400
    assert "access-control-allow-origin" not in denied.headers


async def test_errors_and_logs_exclude_private_values(
    app: FastAPI, client: AsyncClient, caplog: pytest.LogCaptureFixture
) -> None:
    @app.get("/probe/{value}")
    def probe(value: int) -> None:
        raise RuntimeError("private-exception")

    for url, status in [("/probe/1", 500), ("/probe/private-input", 422), ("/private-path", 404)]:
        response = await client.get(
            url + "?key=private-query", headers={"Authorization": "Bearer private-token"}
        )
        assert response.status_code == status
        assert response.json()["request_id"] == response.headers["X-Request-ID"]
        assert "private-" not in response.text

    logs = "\n".join(JsonFormatter().format(record) for record in caplog.records)
    assert "private-" not in logs
    assert "test-only" not in logs
    assert any(json.loads(line).get("status") == 500 for line in logs.splitlines())


async def test_protected_dependencies_fail_closed(app: FastAPI, client: AsyncClient) -> None:
    @app.get("/protected")
    def protected(session: RequestSession) -> None:
        pytest.fail("Unverified request reached a protected handler")

    response = await client.get("/protected", headers={"X-Actor-ID": str(uuid4())})
    assert response.status_code == 401
