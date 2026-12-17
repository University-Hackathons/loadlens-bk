from datetime import UTC, datetime

from app.integrations.open_meteo import Weather
from app.modules.heat.schemas import Forecast, Plan


def select_hour(plan: Plan, timezone: str, weather: Weather, now: datetime) -> Forecast:
    at = plan.session_at.astimezone(UTC)
    target = at.replace(minute=0, second=0, microsecond=0)
    selected = next((h for h in weather.hours if h.time == target), None)
    missing = [k for k, v in selected.model_dump().items() if v is None] if selected else []
    forecast = Forecast(
        team_id=plan.team_id,
        venue_id=plan.venue_id,
        timezone=timezone,
        session_at=at,
        fetched_at=weather.fetched_at,
        expires_at=weather.expires_at,
        age_seconds=int((now - weather.fetched_at).total_seconds()) if weather.fetched_at else None,
        lead_seconds=int((at - now).total_seconds()),
        retry_at=weather.retry_at,
        selected=selected,
        freshness="unavailable",
        issue=weather.issue,
        missing_fields=missing,
    )
    if at < now:
        forecast.issue = "heat.session_in_past"
    elif not selected:
        forecast.issue = weather.issue or "heat.hour_unavailable"
    elif (
        not weather.fetched_at
        or not weather.expires_at
        or not weather.fetched_at <= now < weather.expires_at
    ):
        forecast.freshness = "stale"
        forecast.issue = weather.issue or "heat.stale_forecast"
    else:
        forecast.freshness = "fresh"
        if missing:
            forecast.issue = "heat.incomplete_forecast"
    return forecast
