"""Finalize one reviewed request using a secret available only to the offline operator."""

import argparse
import os
import re
from uuid import UUID

import httpx
from sqlalchemy import Engine, create_engine, text

from app.core.config import MigrationSettings


def finalize(engine: Engine, subject: UUID, client: httpx.Client) -> None:
    query = text("SELECT deletion_requested_at FROM loadlens.profiles WHERE id=:id")
    with engine.connect() as conn:
        if conn.scalar(query, {"id": subject}) is None:
            raise ValueError("No pending request for this account")
    # End the read transaction before Auth performs its cascading delete.
    try:
        response = client.delete(f"admin/users/{subject}")
    except httpx.HTTPError:
        raise RuntimeError(
            "Could not reach Auth. Reconcile pending requests before retry."
        ) from None
    if not response.is_success:
        raise RuntimeError(f"Auth deletion failed (HTTP {response.status_code})")
    with engine.connect() as conn:
        if conn.execute(query, {"id": subject}).first() is not None:
            raise RuntimeError("Auth deletion has not cascaded. Check the project and retry.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--confirm-delete", type=UUID, required=True)
    args = parser.parse_args()
    url = MigrationSettings().connection_url()
    project = re.fullmatch(r"db\.([a-z0-9]+)\.supabase\.co", url.host or "")
    secret = os.environ["SUPABASE_DELETION_SECRET"]
    if not project or not secret.startswith("sb_secret_"):
        raise ValueError("Use the direct Supabase database host and an operator secret key")
    with httpx.Client(
        base_url=f"https://{project[1]}.supabase.co/auth/v1/",
        headers={"apikey": secret},
        trust_env=False,
        timeout=10,
    ) as client:
        finalize(create_engine(url, hide_parameters=True), args.confirm_delete, client)
