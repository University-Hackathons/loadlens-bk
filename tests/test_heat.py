from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

import httpx
import pytest
from pydantic import ValidationError

from app.integrations.open_meteo import OpenMeteo, Weather, parse
from app.modules.heat.engine import assess, heat_index_c
from app.modules.heat.rules import ReviewedPolicy, Window
from app.modules.heat.schemas import Plan
from app.modules.heat.service import select_hour

now = datetime(2026, 4, 1, 5, tzinfo=UTC)
hour = timedelta(hours=1)
plan = Plan(
    team_id=uuid4(),
    venue_id=uuid4(),
    session_at=datetime.fromisoformat("2026-04-01T12:00:00+05:30"),
)
zone = "Asia/Colombo"


def payload(start: datetime = now) -> dict[str, Any]:
    return {
        "utc_offset_seconds": 0,
        "hourly_units": {
            "time": "unixtime",
            "temperature_2m": "°C",
            "relative_humidity_2m": "%",
            "wind_speed_10m": "m/s",
            "shortwave_radiation": "W/m²",
        },
        "hourly": {
            "time": [int(start.timestamp()), int((start + hour).timestamp())],
            "temperature_2m": [29, 32],
            "relative_humidity_2m": [75, 70],
            "shortwave_radiation": [500, 700],
            "wind_speed_10m": [2, 1],
        },
    }


def rules() -> ReviewedPolicy:
    # Synthetic fixtures only. No production policy is shipped.
    return ReviewedPolicy(
        start=now - hour,
        end=now + 24 * hour,
        source="fixture",
        approval="test",
        reviewer="test",
        school_directive="test",
        version="test",
        caution_c=35,
        stop_c=45,
        allow_go=True,
        include_nata_breaks=True,
    )


def test_nws_table_and_range() -> None:
    # 90 F and 70% RH is about 106 F on the NWS chart.
    assert heat_index_c((90 - 32) / 1.8, 70) == pytest.approx(41.07, abs=0.05)
    assert heat_index_c(35, 10) == pytest.approx(31.9, abs=0.2)
    # 82.4 F at 90% gives 92.7457596472 F plus the 0.46 F adjustment.
    assert heat_index_c(28, 90) == pytest.approx(34.003199804)
    for temp, rh in [(50, 85), (20, 20), (30, 101), (float("nan"), 65), (31, float("inf"))]:
        assert heat_index_c(temp, rh) is None


def test_selection_and_policy() -> None:
    weather = Weather(parse(payload()), now, now + hour)
    selected = select_hour(plan, zone, weather, now)
    assert selected.selected and selected.selected.time == now + hour
    result = assess(selected, None, now)
    assert result.recommendation == "UNKNOWN" and not result.guidance
    index = result.heat_index_c
    assert index
    policy = rules()
    assert assess(selected, policy, now + hour).recommendation == "UNKNOWN"
    assert (
        assess(selected, policy.model_copy(update={"stop_c": index}), now).recommendation == "STOP"
    )
    caution = assess(selected, policy.model_copy(update={"caution_c": index}), now)
    assert caution.recommendation == "CAUTION" and len(caution.guidance) == 2
    go = policy.model_copy(update={"caution_c": index + 1})
    assert assess(selected, go, now).recommendation == "GO"
    assert (
        assess(selected, go.model_copy(update={"allow_go": False}), now).recommendation == "UNKNOWN"
    )
    expired = policy.model_copy(update={"end": plan.session_at})
    assert assess(selected, expired, now).recommendation == "UNKNOWN"
    with pytest.raises(ValidationError):
        ReviewedPolicy.model_validate({**policy.model_dump(), "stop_c": policy.caution_c})
    outside = plan.model_copy(update={"session_at": now + 3 * hour})
    assert select_hour(outside, zone, weather, now).issue == "heat.hour_unavailable"
    assert select_hour(plan, zone, weather, now + 2 * hour).issue == "heat.session_in_past"


def test_closure_overrides_outage() -> None:
    closure = Window(start=plan.session_at, end=plan.session_at + hour, source="test closure")
    policy = rules().model_copy(update={"closures": (closure,)})
    absent = select_hour(plan, zone, Weather(issue="heat.rate_limited"), now)
    assert assess(absent, rules(), now).recommendation == "UNKNOWN"
    result = assess(absent, policy, now)
    assert result.recommendation == "STOP" and result.school_directive == closure.source
    assert not closure.covers(closure.end)


@pytest.mark.parametrize(
    "field", ["temperature_2m", "relative_humidity_2m", "shortwave_radiation", "wind_speed_10m"]
)
def test_partial_data(field: str) -> None:
    raw = payload()
    del raw["hourly"][field]
    selected = select_hour(plan, zone, Weather(parse(raw), now, now + hour), now)
    assert len(selected.missing_fields) == 1
    assert assess(selected, rules(), now).recommendation == "UNKNOWN"


def test_extreme_conditions_and_units() -> None:
    raw = payload()
    raw["hourly"]["temperature_2m"][1] = 39
    selected = select_hour(plan, zone, Weather(parse(raw), now, now + hour), now)
    assert assess(selected, rules(), now).recommendation == "STOP"
    raw["hourly_units"]["wind_speed_10m"] = "km/h"
    raw["hourly"]["relative_humidity_2m"][1] = 110
    raw["hourly"]["temperature_2m"][1] = float("nan")
    raw["hourly"]["shortwave_radiation"] = [500]
    selected = select_hour(plan, zone, Weather(parse(raw), now, now + hour), now)
    assert len(selected.missing_fields) == 4
    assert assess(selected, rules(), now).recommendation == "UNKNOWN"


def test_cache_retry_and_stale_fallback() -> None:
    calls = []
    clock = now

    def respond(req: httpx.Request) -> httpx.Response:
        calls.append(req)
        if len(calls) == 1:
            return httpx.Response(503)
        if len(calls) == 2:
            return httpx.Response(200, json=payload())
        raise httpx.ReadTimeout("test")

    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        provider = OpenMeteo(client, 600, lambda: clock)
        first = provider.get(6.8, 80.1)
        assert len(calls) == 2 and len(first.hours) == 2
        assert provider.get(6.8, 80.1) == first and len(calls) == 2
        clock += timedelta(minutes=10)
        expired = provider.get(6.8, 80.1)
        assert len(calls) == 4 and expired.fetched_at == now
        stale = select_hour(plan, zone, expired, clock)
        assert stale.freshness == "stale" and stale.age_seconds == 600
        assert assess(stale, rules(), clock).recommendation == "UNKNOWN"
        assert provider.get(6.8, 80.1) == expired and len(calls) == 4


def test_rate_limit_and_malformed_response() -> None:
    clock = now
    calls = []

    def respond(req: httpx.Request) -> httpx.Response:
        calls.append(req)
        if len(calls) == 1:
            return httpx.Response(429, headers={"Retry-After": "120"})
        return httpx.Response(200, json={"hourly": {}})

    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        provider = OpenMeteo(client, 600, lambda: clock)
        assert provider.get(6.8, 80.1).retry_at == now + timedelta(seconds=120)
        assert provider.get(7, 81).issue == "heat.rate_limited" and len(calls) == 1
        clock += timedelta(seconds=120)
        assert provider.get(7, 81).issue == "heat.invalid_forecast" and len(calls) == 2
