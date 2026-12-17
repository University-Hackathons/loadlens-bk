from datetime import date
from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.modules.wellness_logs.schemas import CheckIn, SharedLog

metrics = ("sleep_quality", "mood", "stress", "muscle_soreness", "fatigue")


@pytest.mark.parametrize("raw", range(1, 6))
def test_direction(raw: int) -> None:
    row = SharedLog.model_validate(
        dict.fromkeys(metrics, raw)
        | {"athlete_id": uuid4(), "wellness_date": date(2026, 1, 1), "shared_team_id": None}
    )
    values = row.model_dump()["normalized"]
    for field in metrics:
        expected = (
            [0, 25, 50, 75, 100] if field in ("sleep_quality", "mood") else [100, 75, 50, 25, 0]
        )
        assert values[field] == expected[raw - 1]


@pytest.mark.parametrize("field", metrics)
@pytest.mark.parametrize("bad", [0, 6, 1.5, True, "1", None])
def test_invalid_scores(field: str, bad: object) -> None:
    with pytest.raises(ValidationError):
        CheckIn.model_validate(
            {
                **dict.fromkeys(metrics, 3),
                "wellness_date": "2026-01-01",
                "idempotency_id": uuid4(),
                field: bad,
            }
        )
