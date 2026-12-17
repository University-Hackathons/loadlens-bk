"""Synthetic values for exercising branches. No clinical validation."""

from app.modules.readiness.rules import Thresholds

DEFAULTS = Thresholds(
    acwr=1.4,
    workload_change_pct=25,
    monotony=2,
    strain=5000,
    wellness_drop=15,
    min_baseline_days=5,
    ttl_minutes=360,
)
