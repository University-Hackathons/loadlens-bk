"""FCM HTTP v1. No user data, links, domain event names or credentials in errors."""

from dataclasses import dataclass
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from pathlib import Path
from time import time
from typing import Literal, Protocol
from uuid import UUID

import httpx
import jwt
from pydantic import BaseModel, Field, SecretStr

from app.core.localization import render

TOKEN_URL = "https://oauth2.googleapis.com/token"
SCOPE = "https://www.googleapis.com/auth/firebase.messaging"


@dataclass(frozen=True)
class Result:
    state: Literal["sent", "invalid", "retry", "failed"]
    retry_after: int = 0


class PushProvider(Protocol):
    def send(self, token: str, notification_id: UUID, language: str = "en") -> Result: ...


class Credentials(BaseModel):
    model_config = {"hide_input_in_errors": True}
    project_id: str = Field(pattern=r"^[a-zA-Z0-9-]+$")
    client_email: str
    private_key: SecretStr


def delay(response: httpx.Response) -> int:
    value = response.headers.get("Retry-After", "")
    try:
        if value.isdigit():
            return min(int(value), 86400)
        return max(0, int((parsedate_to_datetime(value) - datetime.now(UTC)).total_seconds()) + 1)
    except (ValueError, TypeError, OverflowError):
        return 0


class Firebase:
    def __init__(self, client: httpx.Client, path: Path):
        self.client = client
        self.credentials = Credentials.model_validate_json(path.read_bytes())
        self.access = ""
        self.expires = 0

    def authorize(self) -> str:
        now = int(time())
        if now >= self.expires:
            assertion = jwt.encode(
                {
                    "iss": self.credentials.client_email,
                    "scope": SCOPE,
                    "aud": TOKEN_URL,
                    "iat": now,
                    "exp": now + 3600,
                },
                self.credentials.private_key.get_secret_value(),
                algorithm="RS256",
            )
            response = self.client.post(
                TOKEN_URL,
                data={
                    "grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer",
                    "assertion": assertion,
                },
            )
            response.raise_for_status()
            body = response.json()
            self.access = str(body["access_token"])
            self.expires = now + int(body["expires_in"]) - 60
        return self.access

    def send(self, token: str, notification_id: UUID, language: str = "en") -> Result:
        try:
            url = f"https://fcm.googleapis.com/v1/projects/{self.credentials.project_id}/messages:send"
            response = self.client.post(
                url,
                headers={"Authorization": "Bearer " + self.authorize()},
                json={
                    "message": {
                        "token": token,
                        "webpush": {
                            "headers": {"TTL": "1800"},
                            "notification": {
                                "title": "LoadLens",
                                "body": render("notifications.push", language).text,
                                "tag": str(notification_id),
                            },
                        },
                    }
                },
            )
            if response.is_success:
                return Result("sent")
            if response.status_code == 401:
                self.expires = 0
            if response.status_code in (401, 408, 429) or response.status_code >= 500:
                return Result("retry", delay(response))
            details = response.json()["error"].get("details", [])
            for item in details:
                if item.get("@type") == "type.googleapis.com/google.firebase.fcm.v1.FcmError" and (
                    item.get("errorCode") in {"UNREGISTERED", "INVALID_ARGUMENT"}
                ):
                    return Result("invalid")
            return Result("failed")
        except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError, jwt.PyJWTError):
            return Result("retry")
