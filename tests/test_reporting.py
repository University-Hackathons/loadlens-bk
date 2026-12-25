from datetime import date
from uuid import uuid4

import pytest
from fastapi import HTTPException

from app.modules.reports.service import compliance, window


def test_compliance_uses_assignments_and_distinct_athlete_days() -> None:
    a, b = uuid4(), uuid4()
    day = date(2026, 1, 1)
    rate = compliance(
        [(a, day, True), (a, day, False), (b, day, True)], {(a, day), (b, date(2026, 1, 2))}
    )
    assert rate.sessions.percent == 66.67
    assert rate.check_ins.percent == 50
    assert rate.combined.percent == 60
    assert compliance([], set()).combined.percent is None


def test_week_and_season_bounds() -> None:
    day = date(2026, 1, 1)
    w = window("week", None, None, day)
    assert w.start == date(2025, 12, 29) and w.until == date(2026, 1, 5)
    assert window("season", date(2024, 1, 1), date(2025, 1, 1), day).period == "season"
    for end in (None, day, date(2027, 1, 3)):
        with pytest.raises(HTTPException):
            window("range", day, end, day)
