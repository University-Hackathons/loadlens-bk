"""Compute the minimum current pain context under the same RLS as report retrieval."""

from uuid import UUID

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.modules.readiness.schemas import Context, ContextSignal


def active(
    session: Session, athletes: list[UUID], team_id: UUID | None
) -> dict[UUID, ContextSignal]:
    # Use a single statement snapshot for the authorized read and its mandatory audit.
    rows = session.execute(
        text("""
        WITH visible AS MATERIALIZED (
          SELECT id,athlete_id,created_at,expires_at FROM loadlens.injury_reports
          WHERE athlete_id=ANY(:ids) AND status<>'closed'
            AND ((CAST(:team AS uuid) IS NULL AND athlete_id=loadlens.actor_id())
              OR (team_id=:team AND coach_id=loadlens.actor_id()))
        ), logged AS (
          INSERT INTO loadlens.injury_access(id,actor_id,athlete_id,report_id,operation)
          SELECT gen_random_uuid(),loadlens.actor_id(),athlete_id,id,'readiness' FROM visible
        )
        SELECT athlete_id,min(created_at) AS observed,max(expires_at) AS expiry
        FROM visible GROUP BY athlete_id
    """),
        {"ids": athletes, "team": team_id},
    )
    return {
        r.athlete_id: ContextSignal(active=True, observed_at=r.observed, expires_at=r.expiry)
        for r in rows
    }


def merge(context: Context, signal: ContextSignal | None) -> Context:
    return context.model_copy(update={"pain": signal}) if signal else context
