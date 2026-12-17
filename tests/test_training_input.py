from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.modules.training_logs.schemas import CreateLog, EditLog


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("duration_minutes", 0),
        ("duration_minutes", 721),
        ("duration_minutes", 1.5),
        ("rpe", -1),
        ("rpe", 11),
        ("rpe", True),
        ("rpe", None),
        ("rpe", 3.5),
        ("activity", ""),
        ("notes", "x" * 1001),
        ("notes", "\0"),
        ("session_at", "2999-01-01T00:00:00Z"),
        ("session_at", "2020-01-01T00:00:00"),
        ("session_at", 12345),
        ("session_load", 100),
        ("athlete_id", uuid4()),
    ],
)
def test_invalid_log(field: str, value: object) -> None:
    with pytest.raises(ValidationError):
        CreateLog.model_validate(
            {
                "idempotency_id": uuid4(),
                "activity": "strength",
                "duration_minutes": 30,
                "rpe": 0,
                "session_at": "2025-01-01T00:00:00Z",
                field: value,
            }
        )
    with pytest.raises(ValidationError):
        EditLog.model_validate({field: value})


def test_empty_patch() -> None:
    with pytest.raises(ValidationError):
        EditLog.model_validate({})
