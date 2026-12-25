from fastapi import APIRouter

from app.api.v1 import (
    accounts,
    admin,
    analytics,
    coach_risk,
    dashboard,
    health,
    heat,
    injuries,
    notifications,
    planner,
    readiness,
    reports,
    sync,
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
router.include_router(coach_risk.router)
router.include_router(heat.router)
router.include_router(planner.router)
router.include_router(injuries.router)
router.include_router(notifications.router)
router.include_router(sync.router)
router.include_router(reports.router)
router.include_router(admin.router)
