"""Pure daily indicators. See ANALYTICS.md before changing the conventions."""

from collections.abc import Sequence
from math import isfinite
from typing import Literal

import numpy as np
import pandas as pd
from pydantic import BaseModel, ConfigDict, FiniteFloat

from app.modules.wellness_logs.schemas import Scores, normalize

VERSION = "v1"
WEEK = 7
CHRONIC = 28
type Values = Sequence[float | None]


class Metric(BaseModel):
    model_config = ConfigDict(frozen=True)
    status: Literal["ok", "insufficient_data", "undefined"]
    value: FiniteFloat | None = None
    reason: str | None = None


MISSING = Metric(status="insufficient_data", reason="missing_observation")
SHORT = Metric(status="insufficient_data", reason="incomplete_window")
INVALID = Metric(status="undefined", reason="invalid_number")


def metric(value: float) -> Metric:
    return Metric(status="ok", value=value) if isfinite(value) else INVALID


def session_load(minutes: float, rpe: float) -> Metric:
    if not (0 < minutes <= 720 and 0 <= rpe <= 10):
        return INVALID
    return metric(minutes * rpe)


def daily_load(sessions: Values, *, rest: bool = False) -> Metric:
    if not sessions:
        return metric(0) if rest else MISSING
    if rest:
        return Metric(status="undefined", reason="conflicting_records")
    if None in sessions:
        return MISSING
    if any(x is not None and (x < 0 or not isfinite(x)) for x in sessions):
        return INVALID
    return metric(sum(x for x in sessions if x is not None))


def window(values: Values, size: int) -> Metric:
    tail = values[-size:]
    if len(tail) < size or None in tail:
        return SHORT
    return daily_load(tail)


def weekly_load(values: Values) -> Metric:
    return window(values, WEEK)


def ewma(values: Values, span: int) -> list[Metric]:
    """Preserve calendar gaps. Separate groups ensure pandas never bridges missing data."""
    if span < 1:
        raise ValueError("Positive span required")
    if not values:
        return []
    data = pd.Series(np.asarray(values, dtype=np.float64))
    broken = ~np.isfinite(data) | (data < 0)
    groups = broken.cumsum()
    smoothed = (
        data.mask(broken)
        .groupby(groups, sort=False)
        .ewm(alpha=2 / (span + 1), adjust=False, min_periods=span)
        .mean()
    )
    result = []
    for raw, average in zip(values, smoothed.to_numpy(), strict=True):
        if raw is None:
            result.append(MISSING)
        elif not isfinite(raw) or raw < 0:
            result.append(INVALID)
        else:
            result.append(SHORT if np.isnan(average) else metric(float(average)))
    return result


def acute_ewma(values: Values) -> list[Metric]:
    return ewma(values, WEEK)


def chronic_ewma(values: Values) -> list[Metric]:
    return ewma(values, CHRONIC)


def acwr(acute: Metric, chronic: Metric) -> Metric:
    if acute.value is None:
        return acute
    if chronic.value is None:
        return chronic
    if chronic.value == 0:
        return Metric(status="undefined", reason="zero_chronic")
    return metric(acute.value / chronic.value)


def monotony(values: Values) -> Metric:
    total = weekly_load(values)
    if total.value is None:
        return total
    with np.errstate(over="ignore", invalid="ignore"):
        sd = float(np.std(np.asarray(values[-WEEK:], dtype=np.float64), ddof=0, dtype=np.float64))
    if not isfinite(sd):
        return INVALID
    if sd == 0:
        return Metric(status="undefined", reason="zero_variation")
    return metric(total.value / WEEK / sd)


def strain(values: Values) -> Metric:
    total = weekly_load(values)
    variation = monotony(values)
    if total.value is None:
        return total
    if variation.value is None:
        return variation
    return metric(total.value * variation.value)


def wellness_score(scores: Scores | None) -> Metric:
    if scores is None:
        return MISSING
    return metric(float(np.mean(list(normalize(scores).model_dump().values()))))


def wellness_mean(values: Values, size: int = WEEK) -> Metric:
    total = window(values, size)
    return total if total.value is None else metric(total.value / size)


def baseline_difference(values: Values, prior_days: int = CHRONIC) -> Metric:
    recent = wellness_mean(values)
    prior = wellness_mean(values[:-WEEK], prior_days)
    if recent.value is None:
        return recent
    if prior.value is None:
        return prior
    return metric(recent.value - prior.value)


def wellness_trend(values: Values) -> Metric:
    return baseline_difference(values, WEEK)


def completeness(values: Values) -> Metric:
    if len(values) < WEEK:
        return SHORT
    valid = sum(x is not None and isfinite(x) and x >= 0 for x in values[-WEEK:])
    return metric(100 * valid / WEEK)
