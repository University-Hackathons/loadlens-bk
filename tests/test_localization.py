from typing import get_args

import pytest

from app.core.localization import TEMPLATES, Language, render
from app.integrations.open_meteo import Weather, parse
from app.modules.heat.engine import assess
from app.modules.heat.service import select_hour
from app.modules.notifications.schemas import Kind
from tests.test_heat import hour, now, payload, plan, rules, zone


def test_catalog_interpolation_and_generic_push() -> None:
    for kind in get_args(Kind):
        key = f"notifications.{kind}"
        params: dict[str, int | str] = {}
        if kind == "weekly_summary":
            params = {"week_start": "2026-12-14", "count": 0}
        messages = [render(key, lang, **params) for lang in get_args(Language)]
        assert len({m.text for m in messages}) == 3
        for message in messages:
            assert message.parameters == params
            assert all(str(v) in message.text for v in params.values())
            assert "{" not in message.text
    for lang in get_args(Language):
        push = render("notifications.push", lang)
        assert push.language == lang and push.parameters == {}
        assert "LoadLens" in push.text


def test_missing_translation_falls_back(monkeypatch: pytest.MonkeyPatch) -> None:
    key = "notifications.weekly_summary"
    monkeypatch.delitem(TEMPLATES[key], "ta")
    args: dict[str, int | str] = {"week_start": "2026-12-14", "count": 12}
    english = render(key, "en", **args)
    assert render(key, "ta", **args) == render(key, "unknown", **args) == english
    assert "12" in english.text and "2026-12-14" in english.text


def test_heat_parameters_preserve_numbers() -> None:
    selected = select_hour(plan, zone, Weather(parse(payload()), now, now + hour), now)
    decision = assess(selected, rules(), now)
    assert decision.explanation.key == decision.reason
    assert decision.explanation.parameters == {
        "recommendation": decision.recommendation,
        "heat_index_c": decision.heat_index_c,
        "caution_c": 35,
        "stop_c": 45,
    }
    missing = assess(selected, None, now + hour)
    assert missing.explanation.parameters == {"recommendation": "UNKNOWN"}
