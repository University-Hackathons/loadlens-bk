"""Pure readiness decisions. All timestamps and upstream signals are supplied explicitly."""

from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from app.modules.analytics.calculations import MISSING, SHORT, VERSION, Metric, metric
from app.modules.analytics.engine import DAY, Scope
from app.modules.analytics.schemas import DailyAnalytics
from app.modules.readiness.rules import RuleSet
from app.modules.readiness.schemas import (
    Assessment,
    Completeness,
    Context,
    Explanation,
    Indicator,
    Metrics,
    Status,
)


def change(current: Metric, previous: Metric) -> Metric:
    if current.value is None or previous.value is None:
        return SHORT
    if previous.value == 0:
        return Metric(status="undefined", reason="zero_previous_week")
    return metric(100 * (current.value - previous.value) / previous.value)


def classify(fired: list[Indicator], insufficient: bool) -> tuple[Status, str, list[str]]:
    """Apply precedence after collecting every explanation, retaining fixed ordering."""
    status: Status = "INSUFFICIENT_DATA"
    names = {item.indicator for item in fired}
    # Correlated measurements are grouped. ACWR alone never changes a color.
    load = "workload_change_pct" in names
    variation = bool(names & {"monotony", "strain"})
    recovery = "wellness_drop" in names
    contextual = bool(names & {"pain", "heat"})
    if insufficient:
        reason = "incomplete_evidence"
        actions = ["check_missing_or_stale_data", "discuss_with_athlete"]
    elif (
        recovery and (load or variation) and (contextual or (load and variation) or "acwr" in names)
    ):
        status = "RED"
        reason = "combined_priority_review"
        actions = ["prioritize_coach_review", "discuss_with_athlete", "reconsider_session_plan"]
    elif load or variation or recovery or contextual:
        status = "AMBER"
        reason = "review_indicators"
        actions = ["discuss_with_athlete", "review_session_plan"]
    else:
        status = "GREEN"
        reason = "ratio_only" if "acwr" in names else "no_review_flags"
        actions = ["continue_monitoring", "check_in_before_training"]
    if contextual:
        actions.append("follow_local_reporting_protocol")
    return status, reason, actions


def evaluate(
    scope: Scope,
    day: date,
    days: dict[date, DailyAnalytics],
    rules: RuleSet,
    context: Context,
    now: datetime,
) -> Assessment:
    """Use the 28 complete local dates before day plus the check-in on day."""
    if now.tzinfo is None or day > scope.today:
        raise ValueError("Expected an aware assessment time and a nonfuture local day")
    current = days.get(day)
    yesterday = days.get(day - DAY)
    previous = days.get(day - 8 * DAY)
    limits = rules.thresholds
    historical = day < scope.today
    midnight = datetime.combine(day + DAY, time.min, ZoneInfo(scope.timezone)).astimezone(UTC)
    at = midnight - timedelta(microseconds=1) if historical else now
    expiry = min(midnight, now + timedelta(minutes=limits.ttl_minutes)) if limits else midnight
    limitations = ["not_medical_clearance", "not_injury_prediction"]
    if rules.mode == "demonstration":
        limitations.append("unvalidated_demonstration")
    if historical:
        limitations.append("historical_reconstruction")
    if scope.team_id:
        limitations.append("team_visible_data_only")

    flags: dict[str, bool | None] = {}
    stale = False
    for key, signal in (("pain", context.pain), ("heat", context.heat)):
        flags[key] = None
        if signal is None:
            limitations.append(key + "_unavailable")
        elif not signal.observed_at <= at < signal.expires_at:
            limitations.append(key + "_stale")
            stale = True
        else:
            flags[key] = signal.active
            expiry = min(expiry, signal.expires_at)

    training = sum(
        row.daily_load.value is not None
        for i in range(1, 29)
        if (row := days.get(day - i * DAY)) is not None
    )
    prior = [
        row.wellness_score.value
        for i in range(1, 8)
        if (row := days.get(day - i * DAY)) is not None
    ]
    observations = [v for v in prior if v is not None]
    score = current.wellness_score if current else MISSING
    baseline = metric(sum(observations) / len(observations)) if observations else SHORT
    drop = (
        metric(baseline.value - score.value)
        if baseline.value is not None and score.value is not None
        else SHORT
    )
    coverage = Completeness(
        training_days=training,
        training_percent=100 * training / 28,
        wellness_days=len(observations),
        wellness_percent=100 * len(observations) / 7,
        wellness_required=limits.min_baseline_days if limits else None,
        today_wellness=score.value is not None,
    )
    weekly = yesterday.weekly_load if yesterday else SHORT
    previous_week = previous.weekly_load if previous else SHORT
    metrics = Metrics(
        acwr=yesterday.acwr if yesterday else SHORT,
        weekly_load=weekly,
        previous_weekly_load=previous_week,
        workload_change_pct=change(weekly, previous_week),
        monotony=yesterday.monotony if yesterday else SHORT,
        strain=yesterday.strain if yesterday else SHORT,
        wellness_score=score,
        wellness_baseline=baseline,
        wellness_drop=drop,
        active_pain=flags["pain"],
        heat_flag=flags["heat"],
    )

    fired: list[Indicator] = []

    def trigger(name: str, value: float | bool, threshold: float | bool) -> None:
        fired.append(
            Indicator(
                indicator=name,
                key="readiness.indicator." + name,
                value=value,
                threshold=threshold,
                parameters={"value": value, "threshold": threshold},
            )
        )

    status: Status = "INSUFFICIENT_DATA"
    reason = "no_reviewed_rules"
    actions = ["review_available_observations"]
    if limits is None:
        limitations.append(reason)
    else:
        if training < 28:
            trigger("training_days", training, 28)
        if len(observations) < limits.min_baseline_days:
            trigger("wellness_days", len(observations), limits.min_baseline_days)
        if score.value is None:
            trigger("today_wellness", False, True)
        insufficient = bool(fired) or stale
        for name in ("acwr", "workload_change_pct", "monotony", "strain", "wellness_drop"):
            measurement: Metric = getattr(metrics, name)
            threshold: float = getattr(limits, name)
            if measurement.value is None:
                limitations.append(name + "_unavailable")
                insufficient = True
            elif name == "wellness_drop" and len(observations) < limits.min_baseline_days:
                continue
            elif measurement.value >= threshold:
                trigger(name, measurement.value, threshold)
        for name, flag in flags.items():
            if flag:
                trigger(name, True, True)
        status, reason, actions = classify(fired, insufficient)
    return Assessment(
        athlete_id=scope.athlete_id,
        team_id=scope.team_id,
        day=day,
        timezone=scope.timezone,
        status=status,
        assessed_at=now,
        valid_until=None if historical else expiry,
        historical=historical,
        rule_version=rules.version,
        rule_mode=rules.mode,
        calculation_version=current.calculation_version if current else VERSION,
        triggered_indicators=fired,
        metrics=metrics,
        explanation=Explanation(
            key="readiness." + reason,
            parameters={
                "training_days": training,
                "wellness_days": len(observations),
                "indicator_count": len(fired),
            },
        ),
        suggested_actions=actions,
        data_completeness=coverage,
        limitations=limitations,
    )
