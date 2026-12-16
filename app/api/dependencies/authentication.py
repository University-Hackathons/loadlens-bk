"""The future identity verifier must return a trusted subject, never a client-supplied ID."""

from uuid import UUID

from fastapi import HTTPException


def verified_actor_id() -> UUID:
    raise HTTPException(status_code=401)
