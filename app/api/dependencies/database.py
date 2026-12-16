from collections.abc import Iterator
from typing import Annotated

from fastapi import Depends, HTTPException, Request
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.api.dependencies.authentication import Actor
from app.db.session import Database


def get_database(request: Request) -> Database:
    database: Database = request.app.state.database
    return database


def get_session(
    database: Annotated[Database, Depends(get_database)], actor: Actor
) -> Iterator[Session]:
    with database.session(actor.subject) as session:
        live = session.execute(
            text("SELECT * FROM loadlens.live_session(:sid)"), {"sid": actor.session_id}
        ).one_or_none()
        if live is None:
            raise HTTPException(401, headers={"WWW-Authenticate": "Bearer"})
        if not live.verified:
            raise HTTPException(403)
        session.info["fresh"] = live.fresh
        yield session


IdentitySession = Annotated[Session, Depends(get_session, scope="function")]
