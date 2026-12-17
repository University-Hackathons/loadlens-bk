"""Open-Meteo HTTP boundary. No team identifiers or athlete information leave LoadLens."""

from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from email.utils import parsedate_to_datetime
from math import isfinite
from threading import Lock
from time import sleep
from typing import Any

import httpx

from app.modules.heat.schemas import Hour

URL = "https://api.open-meteo.com/v1/forecast"
UNITS = {
    "temperature_2m": "°C",
    "relative_humidity_2m": "%",
    "shortwave_radiation": "W/m²",
    "wind_speed_10m": "m/s",
}
HOURS = 168
type Coordinates = tuple[float, float]


def utcnow() -> datetime:
    return datetime.now(UTC)


@dataclass(frozen=True)
class Weather:
    hours: tuple[Hour, ...] = ()
    fetched_at: datetime | None = None
    expires_at: datetime | None = None
    issue: str | None = None
    retry_at: datetime | None = None


def parse(data: dict[str, Any]) -> tuple[Hour, ...]:
    hourly = data["hourly"]
    units = data["hourly_units"]
    if (
        data["utc_offset_seconds"] != 0
        or not isinstance(units, dict)
        or units.get("time") != "unixtime"
        or not isinstance(hourly, dict)
    ):
        raise ValueError("Expected epoch seconds in UTC")
    times = hourly["time"]
    if not isinstance(times, list) or not 0 < len(times) <= HOURS:
        raise ValueError("Invalid time axis")

    def value(key: str, i: int) -> float | None:
        series = hourly.get(key)
        if (
            units.get(key) != UNITS[key]
            or not isinstance(series, list)
            or len(series) != len(times)
        ):
            return None
        x = series[i]
        if type(x) not in (float, int) or not isfinite(x):
            return None
        if key == "temperature_2m":
            return float(x) if -100 <= x <= 65 else None
        if x < 0 or (key == "relative_humidity_2m" and x > 100):
            return None
        return float(x)

    rows = []
    for i, t in enumerate(times):
        if type(t) is not int or t % 3600 or (i and t <= times[i - 1]):
            raise ValueError("Invalid hourly timestamp")
        rows.append(
            Hour(
                time=datetime.fromtimestamp(t, UTC),
                temperature_c=value("temperature_2m", i),
                relative_humidity_percent=value("relative_humidity_2m", i),
                shortwave_radiation_w_m2=value("shortwave_radiation", i),
                wind_speed_m_s=value("wind_speed_10m", i),
            )
        )
    return tuple(rows)


def retry_time(header: str | None, now: datetime) -> datetime:
    if header:
        try:
            if header.isdigit():
                return now + timedelta(seconds=max(1, int(header)))
            at = parsedate_to_datetime(header)
            if at > now:
                return at.astimezone(UTC)
        except (TypeError, ValueError, OverflowError):
            pass
    return now + timedelta(minutes=1)


class OpenMeteo:
    def __init__(
        self, client: httpx.Client, ttl: int, clock: Callable[[], datetime] = utcnow
    ) -> None:
        self.client = client
        self.clock = clock
        self.ttl = timedelta(seconds=ttl)
        self.cache: OrderedDict[Coordinates, Weather] = OrderedDict()
        self.lock = Lock()
        self.pending: set[Coordinates] = set()
        self.limited_until: datetime | None = None

    def get(self, latitude: float, longitude: float) -> Weather:
        key = (latitude, longitude)
        now = self.clock()
        with self.lock:
            old = self.cache.get(key, Weather())
            if old.expires_at and now < old.expires_at:
                self.cache.move_to_end(key)
                return old
            if old.fetched_at and now - old.fetched_at > timedelta(hours=6):
                old = Weather()
            if self.limited_until and now < self.limited_until:
                return Weather(
                    old.hours,
                    old.fetched_at,
                    old.expires_at,
                    "heat.rate_limited",
                    self.limited_until,
                )
            if old.retry_at and now < old.retry_at:
                return old
            if key in self.pending:
                return Weather(old.hours, old.fetched_at, old.expires_at, "heat.refresh_pending")
            self.pending.add(key)
        try:
            result = self._fetch(key)
            with self.lock:
                if result.issue == "heat.rate_limited":
                    self.limited_until = result.retry_at
                if result.issue:
                    result = Weather(
                        old.hours, old.fetched_at, old.expires_at, result.issue, result.retry_at
                    )
                self.cache[key] = result
                self.cache.move_to_end(key)
                if len(self.cache) > 256:
                    self.cache.popitem(last=False)
            return result
        finally:
            with self.lock:
                self.pending.remove(key)

    def _fetch(self, key: Coordinates) -> Weather:
        params = {
            "latitude": str(key[0]),
            "longitude": str(key[1]),
            "timezone": "GMT",
            "timeformat": "unixtime",
            "forecast_hours": str(HOURS),
            "hourly": ",".join(UNITS),
            "temperature_unit": "celsius",
            "wind_speed_unit": "ms",
        }
        problem = "heat.provider_unavailable"
        for attempt in range(2):
            try:
                response = self.client.get(URL, params=params)
                now = self.clock()
                if response.status_code == 429:
                    return Weather(
                        issue="heat.rate_limited",
                        retry_at=retry_time(response.headers.get("Retry-After"), now),
                    )
                if response.is_success:
                    hours = parse(response.json())
                    return Weather(hours, now, now + self.ttl)
                if response.status_code < 500 and response.status_code != 408:
                    break
            except httpx.HTTPError:
                pass
            except (ValueError, KeyError, TypeError, OverflowError, OSError):
                problem = "heat.invalid_forecast"
                break
            if not attempt:
                sleep(0.1)
        return Weather(issue=problem, retry_at=self.clock() + timedelta(seconds=30))
