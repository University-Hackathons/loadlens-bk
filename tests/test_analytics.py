from datetime import date
from math import inf, nan
from uuid import uuid4

import pytest

from app.modules.analytics import calculations as c
from app.modules.analytics.engine import DAY, Scope, calculate
from app.modules.wellness_logs.schemas import Scores


def test_load_week() -> None:
    assert c.session_load(45, 7).value == 315
    assert c.daily_load([315, 85]).value == 400
    assert c.daily_load([]) == c.MISSING
    assert c.daily_load([], rest=True).value == 0
    assert c.daily_load([0]).value == 0
    # Mean 3, sum of squared deviations 28, population SD 2.
    week = [99, 0, 1, 2, 3, 4, 5, 6]
    assert c.weekly_load(week).value == 21
    assert c.monotony(week).value == 1.5
    assert c.strain(week).value == 31.5
    assert c.weekly_load([1] * 6) == c.SHORT
    assert c.monotony([None] + [0] * 6) == c.SHORT
    assert c.monotony([10] * 7).reason == "zero_variation"
    assert c.strain([0] * 7).status == "undefined"
    assert c.completeness([0, None, None, 4, None, 2, None]).value == pytest.approx(300 / 7)


def test_seed_and_gap() -> None:
    # A single impulse decays by 3/4 six times. 4096*(3/4)^6 = 729.
    series = c.acute_ewma([4096] + [0] * 6 + [None] + [40] * 7)
    assert series[5] == c.SHORT and series[6].value == pytest.approx(729)
    assert series[7] == c.MISSING and series[13] == c.SHORT and series[14].value == 40
    # 27 days of 100 then +116. Acute adds 29 and chronic adds 8.
    loads = [100] * 27 + [216]
    acute = c.acute_ewma(loads)
    chronic = c.chronic_ewma(loads)
    assert chronic[-2] == c.SHORT
    assert acute[-1].value == 129
    assert chronic[-1].value == pytest.approx(108)
    assert c.acwr(acute[-1], chronic[-1]).value == pytest.approx(43 / 36)
    assert c.acwr(acute[-2], chronic[-2]) == c.SHORT
    assert c.acwr(c.metric(0), c.metric(0)).reason == "zero_chronic"


@pytest.mark.parametrize("bad", [nan, inf, -inf])
def test_nonfinite(bad: float) -> None:
    assert c.daily_load([bad]) == c.INVALID
    assert c.session_load(20, bad) == c.INVALID
    assert c.acute_ewma([10] * 7 + [bad])[-1] == c.INVALID
    assert c.monotony([1] * 6 + [bad]) == c.INVALID
    assert c.wellness_mean([bad] * 7) == c.INVALID


def test_wellness() -> None:
    ratings = Scores(sleep_quality=5, muscle_soreness=1, fatigue=2, stress=4, mood=3)
    assert c.wellness_score(ratings).value == 70
    assert c.wellness_score(None) == c.MISSING
    values = [40] * 21 + [60] * 7 + [70] * 7
    assert c.wellness_trend(values).value == 10
    assert c.baseline_difference(values).value == 25
    assert c.baseline_difference([None, *values[1:]]) == c.SHORT


def test_range_does_not_truncate_seed() -> None:
    end = date(2025, 5, 1)
    scope = Scope(uuid4(), "Asia/Colombo", end)
    training = {end - i * DAY: [0] for i in range(51)}
    training[end - 50 * DAY] = [100]
    snapshot = next(calculate(scope, end, end + DAY, training, set(), {}))
    assert snapshot.chronic_ewma.value == pytest.approx(100 * (27 / 29) ** 50)
    assert snapshot.data_quality.consecutive_training_days == 51
    assert snapshot.wellness_score == c.MISSING
