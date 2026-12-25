from uuid import uuid4

import pytest
from pydantic import RootModel, ValidationError

from app.modules.admin.schemas import Command


def test_admin_closed_commands() -> None:
    adapter = RootModel[Command]
    uid = str(uuid4())
    for data in (
        {"action": "approve", "target": uid, "role": "admin"},
        {"action": "grant_admin", "target": uid},
        {"action": "guardian", "target": uid, "evidence": "private text"},
        {"action": "limits", "accounts": False, "teams_per_coach": 1},
        {"action": "team_limit", "target": uid, "athlete_limit": 0},
        {"action": "assign", "target": uid},
    ):
        with pytest.raises(ValidationError):
            adapter.model_validate(data)
