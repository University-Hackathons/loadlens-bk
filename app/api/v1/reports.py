import csv
from datetime import UTC, datetime
from io import StringIO
from typing import Annotated, Any
from uuid import UUID
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Response
from sqlalchemy import insert

from app.api.dependencies.authorization import RequestSession
from app.api.dependencies.readiness import Engine
from app.api.v1.teams import Athlete, Coach, Owned, Participant
from app.core.errors import ErrorResponse
from app.modules.reports import service
from app.modules.reports import summary as dto
from app.modules.reports.models import Export
from app.modules.wellness_logs.schemas import LocalDate

router = APIRouter(
    prefix="/reports",
    tags=["Reports"],
    responses={
        code: {"model": ErrorResponse, "description": description}
        for code, description in {
            401: "Sign in required",
            403: "Role or consent unavailable",
            404: "Team unavailable",
            422: "Invalid dates or period",
        }.items()
    },
)
csv_response: dict[int | str, dict[str, Any]] = {
    200: {"content": {"text/csv": {"schema": {"type": "string"}}}}
}


def dates(
    actor: Participant,
    period: dto.Period = "week",
    start: LocalDate | None = None,
    until: LocalDate | None = None,
) -> dto.Window:
    return service.window(
        period, start, until, datetime.now(UTC).astimezone(ZoneInfo(actor.timezone)).date()
    )


Period = Annotated[dto.Window, Depends(dates)]


@router.get("/me")
def personal(actor: Athlete, session: RequestSession, engine: Engine, period: Period) -> dto.Report:
    """Monday week containing start, or [start, until) for range and season."""
    return service.build(session, actor, None, period, engine)


@router.get("/teams/{team_id}")
def squad(
    team: Owned, actor: Coach, session: RequestSession, engine: Engine, period: Period
) -> dto.Report:
    """Owner only. Current, consented membership and visible records only."""
    return service.build(session, actor, team.id, period, engine)


def export(session: RequestSession, actor_id: UUID, report: dto.Report) -> Response:
    session.execute(
        insert(Export)
        .inline()
        .values(actor_id=actor_id, team_id=report.team_id, **report.window.model_dump())
    )
    buffer = StringIO()
    writer = csv.writer(buffer)
    writer.writerow(["section", "date", "metric", "value"])

    def write(section: str, day: str, data: dict[str, object]) -> None:
        for name, value in data.items():
            if isinstance(value, dict):
                write(section, day, {f"{name}.{k}": v for k, v in value.items()})
            elif isinstance(value, list):
                for entry in value:
                    writer.writerow([section, day, name, entry])
            else:
                writer.writerow([section, day, name, value])

    # Schema contains only controlled labels, identifiers, timestamps and aggregate values.
    write(
        "summary",
        "",
        report.model_dump(mode="json", exclude={"days", "heat_history", "athlete_compliance"}),
    )
    for point in report.days:
        write("day", point.day.isoformat(), point.model_dump(mode="json", exclude={"day"}))
    for advisory in report.heat_history or []:
        write("heat", advisory.assessed_at.isoformat(), advisory.model_dump(mode="json"))
    return Response(
        buffer.getvalue(),
        media_type="text/csv",
        headers={
            "Content-Disposition": 'attachment; filename="loadlens-report.csv"',
            "Cache-Control": "private, no-store",
        },
    )


@router.get("/me/export", response_class=Response, responses=csv_response)
def personal_csv(
    actor: Athlete, session: RequestSession, report: Annotated[dto.Report, Depends(personal)]
) -> Response:
    return export(session, actor.id, report)


@router.get("/teams/{team_id}/export", response_class=Response, responses=csv_response)
def squad_csv(
    actor: Coach, session: RequestSession, report: Annotated[dto.Report, Depends(squad)]
) -> Response:
    return export(session, actor.id, report)
