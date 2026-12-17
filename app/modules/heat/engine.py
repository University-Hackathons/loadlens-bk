from datetime import datetime
from math import isfinite, sqrt
from uuid import uuid4

from app.modules.heat.rules import ReviewedPolicy
from app.modules.heat.schemas import Assessment, Forecast


def heat_index_c(temperature_c: float, rh: float) -> float | None:
    """NWS heat index in shade. Restrict extrapolation to the supported warm range."""
    t = temperature_c * 1.8 + 32
    if not (isfinite(t) and 80 <= t <= 112 and 0 <= rh <= 100):
        return None
    simple = 0.5 * (t + 61 + (t - 68) * 1.2 + rh * 0.094)
    hi = (simple + t) / 2
    if hi >= 80:
        hi = (
            -42.379
            + 2.04901523 * t
            + 10.14333127 * rh
            - 0.22475541 * t * rh
            - 0.00683783 * t * t
            - 0.05481717 * rh * rh
            + 0.00122874 * t * t * rh
            + 0.00085282 * t * rh * rh
            - 0.00000199 * t * t * rh * rh
        )
        if rh < 13:
            hi -= (13 - rh) / 4 * sqrt((17 - abs(t - 95)) / 17)
        elif rh > 85 and t <= 87:
            hi += (rh - 85) / 10 * (87 - t) / 5
    return (hi - 32) / 1.8


def assess(forecast: Forecast, policy: ReviewedPolicy | None, now: datetime) -> Assessment:
    # A cached selection may expire between retrieval and evaluation.
    if forecast.freshness == "fresh" and (
        forecast.expires_at is None or now >= forecast.expires_at or forecast.session_at < now
    ):
        forecast = forecast.model_copy(
            update={"freshness": "stale", "issue": "heat.stale_forecast"}
        )
    hour = forecast.selected
    index = None
    if (
        forecast.freshness == "fresh"
        and hour
        and hour.temperature_c is not None
        and hour.relative_humidity_percent is not None
    ):
        index = heat_index_c(hour.temperature_c, hour.relative_humidity_percent)
    result = Assessment(
        id=uuid4(),
        assessed_at=now,
        forecast=forecast,
        heat_index_c=index,
        recommendation="UNKNOWN",
        reason="heat.policy_unavailable",
        rule_version=None,
        source=None,
        school_directive=None,
        guidance=[],
    )
    if policy:
        result.rule_version = policy.version
        result.source = policy.source
        result.school_directive = policy.school_directive
        for closure in policy.closures:
            if closure.covers(forecast.session_at):
                result.recommendation = "STOP"
                result.reason = "heat.official_closure"
                result.school_directive = closure.source
                return result
    if forecast.freshness != "fresh" or forecast.issue or forecast.missing_fields:
        result.reason = forecast.issue or "heat.incomplete_forecast"
    elif index is None:
        result.reason = "heat.outside_method_range"
    elif policy and policy.covers(forecast.session_at) and policy.covers(now):
        if policy.stop_c is None or policy.caution_c is None:
            return result
        result.caution_c = policy.caution_c
        result.stop_c = policy.stop_c
        if index >= policy.stop_c:
            result.recommendation = "STOP"
            result.reason = "heat.stop_threshold"
        elif index >= policy.caution_c:
            result.recommendation = "CAUTION"
            result.reason = "heat.caution_threshold"
        elif policy.allow_go:
            result.recommendation = "GO"
            result.reason = "heat.below_reviewed_thresholds"
        else:
            result.reason = "heat.go_not_authorized"
        if policy.include_nata_breaks and result.recommendation in ("GO", "CAUTION"):
            result.guidance = ["heat.nata2015.shaded_breaks", "heat.nata2015.time_to_drink"]
    return result
