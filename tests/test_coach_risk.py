from datetime import UTC, date, datetime
from uuid import UUID

from app.modules.analytics.engine import DAY, Scope
from app.modules.coach_risk.service import flag_key
from app.modules.readiness.demo import DEFAULTS
from app.modules.readiness.engine import evaluate
from app.modules.readiness.rules import demonstration
from app.modules.readiness.schemas import Context


def test_flag_identity_ignores_refresh_but_binds_membership_and_rules() -> None:
    day = date(2026, 4, 1)
    now = datetime(2026, 4, 1, 8, tzinfo=UTC)
    joined = now - 30 * DAY
    scope = Scope(UUID(int=1), "Asia/Colombo", day, UUID(int=2))
    assessment = evaluate(scope, day, {}, demonstration(DEFAULTS), Context(), now)
    key = flag_key(assessment, joined)
    assessment.assessed_at = now + DAY
    assessment.valid_until = None
    assessment.historical = True
    assessment.limitations.append("historical_reconstruction")
    assert flag_key(assessment, joined) == key
    assert flag_key(assessment, joined + DAY) != key
    assessment.team_id = UUID(int=3)
    assert flag_key(assessment, joined) != key
    assessment.team_id = scope.team_id
    assessment.rule_version = "another-version"
    assert flag_key(assessment, joined) != key
