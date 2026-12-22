from datetime import UTC, datetime
from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.modules.sync.schemas import Batch, ParsedRecord, TrainingUpdate


def test_batch_bounds_and_deferred_validation() -> None:
    def batch(size: int) -> Batch:
        return Batch.model_validate({"account_id": uuid4(), "records": [None] * size})

    assert len(batch(50).records) == 50
    for count in (0, 51):
        with pytest.raises(ValidationError):
            batch(count)
    with pytest.raises(ValidationError):
        ParsedRecord.model_validate(batch(1).records[0])


def test_edit_contract_and_timestamp() -> None:
    key = {"idempotency_id": str(uuid4())}
    raw = {
        "kind": "training",
        "operation": "update",
        "data": {**key, "notes": None},
        "client_timestamp": "2025-01-03T02:00:00+05:30",
        "base_version": 3,
        "record_id": str(uuid4()),
    }
    record = ParsedRecord.model_validate(raw).root
    assert isinstance(record, TrainingUpdate)
    assert record.client_timestamp == datetime(2025, 1, 2, 20, 30, tzinfo=UTC)
    assert record.data.model_fields_set == {"notes", "idempotency_id"}
    for invalid in (
        {"base_version": True},
        {"base_version": 0},
        {"base_version": "3"},
        {"record_id": None},
        {"client_timestamp": "2025-01-01T00:00:00"},
        {"data": key},
        {"data": {**key, "session_load": 42}},
        {"athlete_id": uuid4()},
        {"authorized": True},
    ):
        with pytest.raises(ValidationError):
            ParsedRecord.model_validate({**raw, **invalid})
