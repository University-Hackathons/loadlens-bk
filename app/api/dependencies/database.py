from collections.abc import Iterator
from typing import Annotated
from uuid import UUID

from fastapi import Depends, Request
from sqlalchemy.orm import Session

from app.api.dependencies.authorization import authorized_actor_id
from app.db.session import Database


def get_database(request: Request) -> Database:
    database: Database = request.app.state.database
    return database


def get_session(
    database: Annotated[Database, Depends(get_database)],
    actor_id: Annotated[UUID, Depends(authorized_actor_id)],
) -> Iterator[Session]:
    with database.session(actor_id) as session:
        yield session


# Commit or roll back before the response is sent.
RequestSession = Annotated[Session, Depends(get_session, scope="function")]
