"""Nightly private snapshot materialization. Run as an offline operator."""

from sqlalchemy import Engine, create_engine, select
from sqlalchemy.orm import Session

from app.api.dependencies.authorization import POLICY
from app.core.config import MigrationSettings
from app.modules.accounts.models import Consent, Profile
from app.modules.analytics.engine import DAY, LOOKBACK
from app.modules.analytics.service import personal_scope, snapshots


def run(engine: Engine) -> int:
    with Session(engine) as session:
        ids = session.scalars(
            select(Profile.id).where(
                Profile.role == "athlete",
                Profile.status == "active",
                Profile.deletion_requested_at.is_(None),
            )
        ).all()
    count = 0
    for uid in ids:
        with Session(engine) as session, session.begin():
            profile = session.get(Profile, uid, with_for_update={"key_share": True})
            if (
                not profile
                or profile.role != "athlete"
                or profile.status != "active"
                or profile.deletion_requested_at
            ):
                continue
            kinds = set(
                session.scalars(
                    select(Consent.kind).where(Consent.profile_id == uid, Consent.version == POLICY)
                )
            )
            if not ({"guardian", "assent"} if profile.minor else {"self"}) <= kinds:
                continue
            scope = personal_scope(profile)
            snapshots(session, scope, scope.today - LOOKBACK * DAY, scope.today + DAY, refresh=True)
            count += 1
    return count


if __name__ == "__main__":
    db = create_engine(MigrationSettings().connection_url(), hide_parameters=True)
    try:
        run(db)
    finally:
        db.dispose()
