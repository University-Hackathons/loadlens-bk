from datetime import UTC, date, datetime, timedelta
from uuid import UUID

import pytest
from pydantic import ValidationError

from app.core.config import Settings
from app.modules.analytics.calculations import MISSING, metric
from app.modules.analytics.engine import DAY, Scope, calculate
from app.modules.analytics.schemas import DailyAnalytics
from app.modules.readiness.demo import DEFAULTS
from app.modules.readiness.engine import evaluate
from app.modules.readiness.rules import RuleSet, Thresholds, demonstration
from app.modules.readiness.schemas import Assessment, Context, ContextSignal
from app.modules.readiness.service import policy, reusable
from app.modules.wellness_logs.schemas import Scores

today = date(2026, 4, 3)
now = datetime(2026, 4, 3, 9, tzinfo=UTC)
scope = Scope(UUID(int=1), "Asia/Colombo", today)
demo = demonstration(DEFAULTS)
type Series = dict[date, DailyAnalytics]


@pytest.fixture
def days() -> Series:
    training = {today - i * DAY: [100] for i in range(1, 29)}
    good = Scores(sleep_quality=4, muscle_soreness=2, fatigue=2, stress=2, mood=4)
    wellness = {today - i * DAY: good for i in range(8)}
    rows = {
        row.day: row
        for row in calculate(scope, today - 28 * DAY, today + DAY, training, set(), wellness)
    }
    # Isolate the decision layer from the separate numerical analytics tests.
    rows[today - DAY].monotony = metric(1)
    rows[today - DAY].strain = metric(700)
    return rows


def assess(days: Series, context: Context | None = None, at: datetime = now) -> Assessment:
    return evaluate(scope, today, days, demo, context or Context(), at)


def test_combined_boundary_and_explanations(days: Series) -> None:
    green = assess(days)
    assert green.status == "GREEN" and not green.triggered_indicators
    assert {"not_medical_clearance", "unvalidated_demonstration"} <= set(green.limitations)
    y = days[today - DAY]
    y.acwr = metric(1.4)
    ratio = assess(days)
    assert ratio.status == "GREEN" and ratio.explanation.key == "readiness.ratio_only"
    y.acwr = metric(1.399)
    y.weekly_load = metric(874.99)
    days[today].wellness_score = metric(60.001)
    assert assess(days).status == "GREEN"
    y.weekly_load = metric(875)
    days[today].wellness_score = metric(60)
    amber = assess(days)
    assert amber.status == "AMBER"
    assert amber.metrics.workload_change_pct.value == 25
    assert amber.metrics.wellness_drop.value == 15
    y.acwr = metric(1.4)
    assert assess(days).status == "RED"
    y.acwr = metric(1)
    y.monotony = metric(2)
    y.strain = metric(5000)
    red = assess(days)
    assert red.status == "RED"
    assert [i.indicator for i in red.triggered_indicators] == [
        "workload_change_pct",
        "monotony",
        "strain",
        "wellness_drop",
    ]
    assert red.triggered_indicators[0].parameters == {"value": 25, "threshold": 25}
    assert red.model_dump_json() == assess(dict(reversed(days.items()))).model_dump_json()
    y.weekly_load = metric(700)
    assert assess(days).status == "AMBER"
    days[today - 28 * DAY].daily_load = MISSING
    assert assess(days).status == "INSUFFICIENT_DATA"


def test_incomplete_and_undefined(days: Series) -> None:
    days[today - DAY].acwr = metric(2)
    days[today - DAY].monotony = metric(3)
    days[today].wellness_score = metric(10)
    assert assess(days).status == "RED"
    for i in range(1, 3):
        days[today - i * DAY].wellness_score = MISSING
    assert assess(days).status == "RED"
    days[today - 3 * DAY].wellness_score = MISSING
    assert assess(days).status == "INSUFFICIENT_DATA"
    days[today - 3 * DAY].wellness_score = metric(75)
    days[today - 8 * DAY].weekly_load = metric(0)
    result = assess(days)
    assert result.metrics.workload_change_pct.reason == "zero_previous_week"
    assert result.status == "INSUFFICIENT_DATA"
    days[today].wellness_score = MISSING
    assert not assess(days).data_completeness.today_wellness


def test_context_expiry_and_stale_snapshots(days: Series) -> None:
    initial = assess(days)
    assert initial.metrics.active_pain is None and initial.metrics.heat_flag is None
    assert reusable(initial, assess(days, at=now + timedelta(minutes=1)))
    assert not reusable(initial, assess(days, at=now + timedelta(hours=6)))
    assert not reusable(initial, assess(days, at=now - timedelta(minutes=1)))
    late = assess(days, at=now + timedelta(hours=9))
    assert late.valid_until == datetime(2026, 4, 3, 18, 30, tzinfo=UTC)
    expiry = now + timedelta(minutes=10)
    active = ContextSignal(active=True, observed_at=now, expires_at=expiry)
    for ctx in (Context(heat=active), Context(pain=active)):
        amber = assess(days, ctx)
        assert amber.status == "AMBER" and amber.valid_until == expiry
        assert "follow_local_reporting_protocol" in amber.suggested_actions
        assert not reusable(initial, amber)
        stale = assess(days, ctx, expiry)
        assert stale.status == "INSUFFICIENT_DATA"
        assert not reusable(amber, stale)
        assert assess(days, ctx, now - timedelta(minutes=1)).status == "INSUFFICIENT_DATA"


def test_rules_are_separate(settings: Settings, days: Series) -> None:
    changed = Thresholds.model_validate({**DEFAULTS.model_dump(), "monotony": 1})
    rules = demonstration(changed)
    assert rules.version != demo.version
    assert evaluate(scope, today, days, rules, Context(), now).status == "AMBER"
    settings.app_env = "production"
    settings.readiness_demo_thresholds = changed
    blocked = evaluate(scope, today, days, policy(settings), Context(), now)
    assert blocked.status == "INSUFFICIENT_DATA"
    assert (
        blocked.rule_mode == "unavailable"
        and blocked.explanation.key == "readiness.no_reviewed_rules"
    )
    with pytest.raises(ValidationError):
        RuleSet(version="reviewed-v1", mode="reviewed", thresholds=DEFAULTS)
    invalid_thresholds: list[dict[str, float | int]] = [
        {"strain": float("inf")},
        {"ttl_minutes": 0},
        {"min_baseline_days": 8},
    ]
    for invalid in invalid_thresholds:
        with pytest.raises(ValidationError):
            Thresholds.model_validate({**DEFAULTS.model_dump(), **invalid})


def test_missing_history() -> None:
    result = assess({})
    assert result.status == "INSUFFICIENT_DATA"
    assert [i.indicator for i in result.triggered_indicators] == [
        "training_days",
        "wellness_days",
        "today_wellness",
    ]
    assert result.metrics.weekly_load.value is None
    assert result.metrics.wellness_score.value is None
