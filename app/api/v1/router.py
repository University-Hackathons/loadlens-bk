from fastapi import APIRouter

from app.api.v1 import accounts, health

router = APIRouter(prefix="/api/v1")
router.include_router(health.router)
router.include_router(accounts.router)
