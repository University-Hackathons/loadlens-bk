"""Only reviewed releases belong here. Never substitute development thresholds."""

from app.modules.readiness.rules import RuleSet

PRODUCTION = RuleSet(version="unavailable-v1", mode="unavailable", thresholds=None)
