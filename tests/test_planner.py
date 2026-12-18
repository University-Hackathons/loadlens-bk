from datetime import date
from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.modules.planner.schemas import Assignment
from app.modules.planner.service import calendar_range, effective


def test_boundaries() -> None:
    assert calendar_range(date(2024, 2, 29), "month") == (date(2024, 2, 1), date(2024, 3, 1))
    assert calendar_range(date(2025, 1, 1), "week") == (date(2024, 12, 30), date(2025, 1, 6))


def test_zero_override() -> None:
    assert effective(Assignment(athlete_id=uuid4(), expected_rpe=0), 75, 6).estimated_load == 0
    assert (
        effective(Assignment(athlete_id=uuid4(), duration_minutes=20), 75, 6).estimated_load == 120
    )
    with pytest.raises(ValidationError):
        Assignment(athlete_id=uuid4(), duration_minutes=0)
