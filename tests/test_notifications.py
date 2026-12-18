import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import httpx
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from app.integrations.fcm import TOKEN_URL, Firebase, Result
from app.jobs.notifications import due


def test_local_schedule_and_dst() -> None:
    monday = datetime(2026, 1, 5, 2, 29, tzinfo=UTC)
    after = monday + timedelta(minutes=1)
    assert "wellness" not in due(monday, "Asia/Colombo", "athlete", 8)
    assert due(after, "Asia/Colombo", "athlete", 8)["wellness"] == "2026-01-05"
    assert "weekly" not in due(monday, "Asia/Colombo", "coach", 8)
    assert due(after, "Asia/Colombo", "coach", 8)["weekly"] == "2026-01-05"
    assert due(after, "America/New_York", "athlete", 8)["nightly"] == "2026-01-04"
    first = datetime(2026, 11, 1, 5, 30, tzinfo=UTC)
    second = first + timedelta(hours=1)
    for slot in ("nightly", "wellness"):
        assert (
            due(first, "America/New_York", "athlete", 1)[slot]
            == due(second, "America/New_York", "athlete", 1)[slot]
        )
    spring = datetime(2026, 3, 8, 7, 0, tzinfo=UTC)
    assert due(spring, "America/New_York", "athlete", 2)["wellness"] == "2026-03-08"


def test_firebase_wire_contract_and_errors(tmp_path: Path) -> None:
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    credentials = tmp_path / "fixture.json"
    credentials.write_text(
        json.dumps(
            {
                "client_email": "example@example.org",
                "project_id": "test",
                "private_key": key.private_bytes(
                    serialization.Encoding.PEM,
                    serialization.PrivateFormat.PKCS8,
                    serialization.NoEncryption(),
                ).decode(),
            }
        )
    )
    uid = uuid4()
    auth = []
    responses = iter(
        [
            httpx.Response(429, headers={"Retry-After": "125"}),
            httpx.Response(503),
            httpx.Response(400, json={"error": {"details": []}}),
            httpx.Response(
                404,
                json={
                    "error": {
                        "details": [
                            {
                                "@type": "type.googleapis.com/google.firebase.fcm.v1.FcmError",
                                "errorCode": "UNREGISTERED",
                            }
                        ]
                    }
                },
            ),
            httpx.Response(200, json={"name": "ok"}),
        ]
    )

    def handler(request: httpx.Request) -> httpx.Response:
        if str(request.url) == TOKEN_URL:
            auth.append(True)
            return httpx.Response(200, json={"access_token": "restricted", "expires_in": 3600})
        assert request.headers["authorization"] == "Bearer restricted"
        assert str(request.url) == "https://fcm.googleapis.com/v1/projects/test/messages:send"
        assert json.loads(request.content) == {
            "message": {
                "token": "device",
                "webpush": {
                    "headers": {"TTL": "1800"},
                    "notification": {
                        "title": "LoadLens",
                        "body": "Open LoadLens to view an update.",
                        "tag": str(uid),
                    },
                },
            }
        }
        return next(responses)

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        provider = Firebase(client, credentials)
        expected = [
            Result("retry", 125),
            Result("retry"),
            Result("failed"),
            Result("invalid"),
            Result("sent"),
        ]
        assert [provider.send("device", uid) for _ in expected] == expected
        assert len(auth) == 1
