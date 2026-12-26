from datetime import date

import pytest
from pydantic import SecretStr

from app.jobs.demo.__main__ import DemoSettings
from app.jobs.demo.scenarios import DAYS, SPORTS, at, heat, scenario, training, wellness
from app.modules.analytics.engine import DAY


@pytest.mark.parametrize(
    "environment,host,database",
    [
        ("production", "127.0.0.1", "loadlens_demo"),
        ("development", "127.0.0.1", "postgres"),
        ("development", "example.org", "loadlens_demo"),
        ("test", "localhost", "loadlens_demo_test"),
    ],
)
def test_no_unsafe_targets(environment: str, host: str, database: str) -> None:
    settings = DemoSettings.model_validate(
        dict(
            app_env=environment,
            loadlens_demo="1",
            demo_database_url=SecretStr(
                f"postgresql://loadlens_migrator:test-only@{host}/{database}"
            ),
        )
    )
    with pytest.raises(ValueError):
        settings.connection_url()


def test_reproducible_scenarios() -> None:
    day = date(2025, 6, 10)
    sport = SPORTS[0]
    logged = [training(1, sport, day, i) for i in range(1, DAYS + 1)]
    assert len([r for r in logged if r]) == 45
    assert logged == [training(1, sport, day, i) for i in range(1, DAYS + 1)]
    assert wellness(5, sport, day, 0) is None
    plan = scenario(sport, day + DAY, [])
    hot = heat(plan, at(day), False)
    assert hot == heat(plan, at(day), False)
    assert hot.forecast.provider == "Synthetic demo"
    assert hot.heat_index_c is not None and hot.heat_index_c > 37
    failed = heat(plan, at(day), True)
    assert failed.reason == "heat.provider_unavailable"
    assert failed.heat_index_c is None
    assert hot.recommendation == failed.recommendation == "UNKNOWN"
