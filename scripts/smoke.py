"""Read-only production probes. Never echo response contents or credentials."""

import argparse
import getpass
from urllib.parse import urlsplit

import httpx


def probe(base: str, origin: str, authenticated: bool) -> None:
    for value in (base, origin):
        parsed = urlsplit(value)
        local = parsed.hostname in {"localhost", "127.0.0.1"} and parsed.scheme == "http"
        if (
            not parsed.hostname
            or parsed.username is not None
            or (not local and parsed.scheme != "https")
            or value != f"{parsed.scheme}://{parsed.netloc}"
        ):
            raise SystemExit("Use explicit HTTPS origins without paths or credentials")
    with httpx.Client(base_url=base + "/api/v1/", timeout=10, trust_env=False) as client:
        for route, status in (("health", "ok"), ("ready", "ready")):
            response = client.get(route)
            if response.status_code != 200 or response.json() != {"status": status}:
                raise SystemExit(f"{route} failed (HTTP {response.status_code})")
            print(route, status)
        for site, allowed in ((origin, True), ("https://unlisted.invalid", False)):
            response = client.options(
                "auth/me",
                headers={
                    "Origin": site,
                    "Access-Control-Request-Method": "GET",
                    "Access-Control-Request-Headers": "authorization",
                },
            )
            actual = response.headers.get("access-control-allow-origin")
            if (response.status_code, actual) != ((200, site) if allowed else (400, None)):
                raise SystemExit("Unexpected CORS preflight")
        response = client.get("auth/me")
        if (
            response.status_code != 401
            or response.headers.get("cache-control") != "no-store"
            or not response.headers.get("x-request-id")
        ):
            raise SystemExit("Anonymous access check failed")
        print("CORS and anonymous denial passed")
        if authenticated:
            token = getpass.getpass("Verified, provisioned smoke account access token: ")
            response = client.get("auth/me", headers={"Authorization": "Bearer " + token})
            if response.status_code != 200 or not response.json().get("id"):
                raise SystemExit(f"Profile failed (HTTP {response.status_code})")
            print("Verified profile passed")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("base")
    parser.add_argument("origin")
    parser.add_argument("--authenticated", action="store_true")
    args = parser.parse_args()
    probe(args.base, args.origin, args.authenticated)
