from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Protocol
from uuid import UUID
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.modules.accounts.models import Profile
from app.modules.analytics import service as analytics
from app.modules.analytics.calculations import VERSION
from app.modules.analytics.engine import DAY, Scope
from app.modules.analytics.schemas import DailyAnalytics
from app.modules.injuries import context as injuries
from app.modules.readiness.engine import evaluate
from app.modules.readiness.models import ReadinessSnapshot
from app.modules.readiness.production import PRODUCTION
from app.modules.readiness.rules import RuleSet, demonstration
from app.modules.readiness.schemas import Assessment, Context, History


class ContextProvider(Protocol):
    """Only return flags authorized for this actor and scope, keyed by athlete local date."""

    def __call__(
        self, session: Session, scope: Scope, start: date, until: date
    ) -> Mapping[date, Context]: ...


def no_context(session: Session, scope: Scope, start: date, until: date) -> Mapping[date, Context]:
    return {}


def policy(settings: Settings) -> RuleSet:
    if settings.app_env == "production":
        return PRODUCTION
    return demonstration(settings.readiness_demo_thresholds)


def resolve(
    session: Session, actor: Profile, athlete_id: UUID | None, team_id: UUID | None
) -> Scope:
    if actor.role == "athlete" and athlete_id is None and team_id is None:
        return analytics.personal_scope(actor)
    if actor.role == "coach" and athlete_id and team_id:
        return analytics.coach_scope(session, athlete_id, team_id)
    raise HTTPException(422)


def reusable(saved: Assessment, fresh: Assessment) -> bool:
    if saved.assessed_at > fresh.assessed_at:
        return False
    if not saved.historical:
        if saved.valid_until is None or saved.valid_until <= fresh.assessed_at:
            return False
        if fresh.valid_until is None or saved.valid_until > fresh.valid_until:
            return False
    omit = {"assessed_at", "valid_until"}
    return saved.model_dump(exclude=omit) == fresh.model_dump(exclude=omit)


@dataclass(frozen=True)
class Readiness:
    rules: RuleSet
    provider: ContextProvider = no_context

    def personal_today(
        self, session: Session, athlete: Profile
    ) -> tuple[Assessment, dict[date, DailyAnalytics]]:
        """Return both outputs from one read of the personal evidence window."""
        scope = analytics.personal_scope(athlete)
        history, days = self._window(session, scope, scope.today, scope.today + DAY)
        return history.items[0], days

    def assess(
        self, session: Session, scope: Scope, start: date, until: date, *, force: bool = False
    ) -> History:
        history, _ = self._window(session, scope, start, until, force=force)
        return history

    def _window(
        self, session: Session, scope: Scope, start: date, until: date, *, force: bool = False
    ) -> tuple[History, dict[date, DailyAnalytics]]:
        if (
            start <= date.min + 62 * DAY
            or until > scope.today + DAY
            or not 0 < (until - start).days <= 90
        ):
            raise HTTPException(422)
        days = {
            row.day: row for row in analytics.snapshots(session, scope, start - 28 * DAY, until)
        }
        contexts = dict(self.provider(session, scope, start, until))
        if start <= scope.today < until:
            signal = injuries.active(session, [scope.athlete_id], scope.team_id).get(
                scope.athlete_id
            )
            contexts[scope.today] = injuries.merge(contexts.get(scope.today, Context()), signal)
        saved: dict[date, ReadinessSnapshot] = {}
        if scope.team_id is None:
            # The verified profile lock serializes personal reads and log edits.
            session.flush()
            saved = {
                row.day: row
                for row in session.scalars(
                    select(ReadinessSnapshot).where(
                        ReadinessSnapshot.athlete_id == scope.athlete_id,
                        ReadinessSnapshot.calculation_version == VERSION,
                        ReadinessSnapshot.rule_version == self.rules.version,
                        ReadinessSnapshot.day >= start,
                        ReadinessSnapshot.day < until,
                    )
                )
            }
        now = datetime.now(UTC)
        if now.astimezone(ZoneInfo(scope.timezone)).date() != scope.today:
            # The local day changed while resolving evidence. Retry with a fresh scope.
            raise HTTPException(409)
        results = []
        for i in range((until - start).days):
            day = start + i * DAY
            item = evaluate(scope, day, days, self.rules, contexts.get(day, Context()), now)
            # Never persist a derived pain flag beyond report access or retention.
            if scope.team_id is None and item.metrics.active_pain is not True:
                row = saved.get(day)
                if row is None:
                    row = ReadinessSnapshot(
                        athlete_id=scope.athlete_id,
                        day=day,
                        calculation_version=VERSION,
                        rule_version=self.rules.version,
                    )
                    session.add(row)
                elif not force:
                    prior = Assessment.model_validate(row.payload)
                    if reusable(prior, item):
                        results.append(prior)
                        continue
                row.assessed_at = item.assessed_at
                row.valid_until = item.valid_until
                row.payload = item.model_dump(mode="json")
            results.append(item)
        return History(today=scope.today, items=results), days

    def single(
        self,
        session: Session,
        actor: Profile,
        day: date | None,
        athlete_id: UUID | None = None,
        team_id: UUID | None = None,
        *,
        force: bool = False,
    ) -> Assessment:
        scope = resolve(session, actor, athlete_id, team_id)
        selected = day or scope.today
        if selected > scope.today:
            raise HTTPException(422)
        return self.assess(session, scope, selected, selected + DAY, force=force).items[0]

    def history(
        self,
        session: Session,
        actor: Profile,
        start: date | None,
        until: date | None,
        athlete_id: UUID | None,
        team_id: UUID | None,
    ) -> History:
        scope = resolve(session, actor, athlete_id, team_id)
        end = until or scope.today + DAY
        if end <= date.min + 28 * DAY:
            raise HTTPException(422)
        return self.assess(session, scope, start or end - 28 * DAY, end)
