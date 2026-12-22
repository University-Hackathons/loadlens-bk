from fastapi import APIRouter

from app.api.dependencies.authorization import RequestSession
from app.api.v1.training_logs import Athlete
from app.core.errors import ErrorResponse
from app.modules.sync import schemas as dto
from app.modules.sync.service import process

router = APIRouter(prefix="/sync", tags=["Offline synchronization"])


@router.post(
    "/batch",
    responses={
        code: {"model": ErrorResponse, "description": message}
        for code, message in {
            401: "Session expired or invalid",
            403: "Account, consent or role mismatch",
            422: "Invalid envelope or batch size outside 1-50",
        }.items()
    },
)
def sync_batch(batch: dto.Batch, session: RequestSession, athlete: Athlete) -> dto.Response:
    """Process records in order. Reuse data.idempotency_id for retries, with a fresh UUID
    per distinct mutation. Updates and deletes require the last observed base_version.
    Fetch current state before resolving conflicts. No automatic last-write-wins."""
    return process(session, athlete, batch)
