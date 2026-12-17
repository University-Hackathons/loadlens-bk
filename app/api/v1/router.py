from fastapi import APIRouter

from app.api.v1 import (
    accounts,
    analytics,
    dashboard,
    health,
    readiness,
    teams,
    training_logs,
    wellness_logs,
)

router = APIRouter(prefix="/api/v1")
router.include_router(health.router)
router.include_router(accounts.router)
router.include_router(teams.router)
router.include_router(training_logs.router)
router.include_router(wellness_logs.router)
router.include_router(analytics.router)
router.include_router(readiness.router)
router.include_router(dashboard.router)
