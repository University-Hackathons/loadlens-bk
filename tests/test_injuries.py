from datetime import UTC, datetime, timedelta

import pytest
from pydantic import ValidationError

from app.modules.injuries.context import merge
from app.modules.injuries.schemas import Edit, FollowUp, Guidance
from app.modules.readiness.schemas import Context, ContextSignal


def test_active_signal_preserves_independent_context() -> None:
    now = datetime(2026, 1, 1, tzinfo=UTC)
    pain = ContextSignal(active=True, observed_at=now, expires_at=now + timedelta(days=1))
    heat = pain.model_copy(update={"active": False})
    initial = Context(heat=heat)
    assert merge(initial, pain) == Context(heat=heat, pain=pain)
    assert merge(initial, None).pain is None


def test_follow_up_and_privacy_boundaries() -> None:
    for changes in ({"coach_id": "self"}, {"status": "cleared"}, {"pain_severity": None}, {}):
        with pytest.raises(ValidationError):
            Edit.model_validate(changes)
    for action in ({"action": "prescribe"}, {"action": "check_in", "note": "x" * 501}):
        with pytest.raises(ValidationError):
            FollowUp.model_validate(action)
    assert Edit(description=None).model_dump(exclude_unset=True) == {"description": None}


def test_help_is_available_without_a_severity_threshold() -> None:
    guidance = Guidance()
    assert "1990" in guidance.urgent and "Do not wait" in guidance.urgent
    assert "healthcare professional" in guidance.support and "does not clear" in guidance.support
