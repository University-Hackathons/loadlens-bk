from fastapi import APIRouter

from app.api.v1 import accounts, health, teams, training_logs

router = APIRouter(prefix="/api/v1")
router.include_router(health.router)
router.include_router(accounts.router)
router.include_router(teams.router)
router.include_router(training_logs.router)
