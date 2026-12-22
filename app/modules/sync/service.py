from datetime import UTC, date, datetime
from hashlib import sha256
from uuid import UUID

from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.modules.accounts.models import Profile
from app.modules.analytics import service as analytics
from app.modules.analytics.engine import DAY, LOOKBACK
from app.modules.sync import schemas as dto
from app.modules.sync.models import Receipt
from app.modules.teams.models import Membership
from app.modules.training_logs import service as training
from app.modules.training_logs.models import DeletedSubmission, TrainingLog
from app.modules.training_logs.schemas import EditLog
from app.modules.wellness_logs import service as wellness
from app.modules.wellness_logs.models import WellnessLog, WellnessSubmission


class Conflict(Exception):
    def __init__(self, reason: str, current: TrainingLog | WellnessLog | None = None):
        self.reason = reason
        self.current = current


def check_version(row: TrainingLog | WellnessLog, mutation: dto.Existing) -> None:
    if row.version != mutation.base_version:
        raise Conflict("stale_version", row)


def write_training(
    session: Session,
    athlete: Profile,
    record: dto.TrainingCreate | dto.TrainingUpdate | dto.TrainingDelete,
) -> tuple[UUID, int, bool]:
    if isinstance(record, dto.TrainingCreate):
        if not 1 < record.data.session_at.year < 9999:
            raise HTTPException(422, "invalid_date")
        log, created = training.create(session, athlete, record.data)
        return log.id, log.version, created

    log = training.own_log(session, athlete, record.record_id)
    key = record.data.idempotency_id
    if session.get(DeletedSubmission, (athlete.id, key)) or session.scalar(
        select(TrainingLog.id).where(
            TrainingLog.athlete_id == athlete.id, TrainingLog.idempotency_id == key
        )
    ):
        raise Conflict("key_reused")
    check_version(log, record)
    if isinstance(record, dto.TrainingDelete):
        training.remove(session, athlete, log)
        return log.id, log.version + 1, True
    patch = EditLog.model_validate(
        record.data.model_dump(exclude_unset=True, exclude={"idempotency_id"})
    )
    if patch.session_at and not 1 < patch.session_at.year < 9999:
        raise HTTPException(422, "invalid_date")
    training.edit(session, athlete, log, patch)
    return log.id, log.version, True


def write_wellness(
    session: Session, athlete: Profile, record: dto.WellnessCreate | dto.WellnessUpdate
) -> tuple[UUID, int, bool]:
    data = record.data
    prior = session.get(WellnessSubmission, (athlete.id, data.idempotency_id))
    current = wellness.daily(session, athlete.id, data.wellness_date)
    if isinstance(record, dto.WellnessUpdate):
        if not current or current.id != record.record_id:
            raise HTTPException(404)
        if prior:
            raise Conflict("key_reused")
        check_version(current, record)
        if current.shared_team_id and "shared_team_id" not in data.model_fields_set:
            # The coach view uses updated_at to enforce membership epochs. An edit
            # must not reactivate an old grant after leaving and rejoining.
            training.check_team(session, current.shared_team_id)
            membership = session.get(Membership, (current.shared_team_id, athlete.id))
            if not membership or membership.updated_at > current.updated_at:
                raise HTTPException(404)
    elif current and not prior:
        raise Conflict("day_exists", current)
    if data.wellness_date <= date.min + LOOKBACK * DAY:
        raise HTTPException(422)
    log, _ = wellness.save(session, athlete, data, offline=True)
    return log.id, log.version, prior is None


def apply(session: Session, athlete: Profile, record: dto.Record, index: int) -> dto.Result:
    key = record.data.idempotency_id
    # Canonical schema order. An omitted patch field differs from explicitly clearing it.
    digest = sha256(
        record.model_dump_json(
            exclude={"client_timestamp"}, exclude_unset=record.operation == "update"
        ).encode()
    ).hexdigest()
    receipt = session.get(Receipt, (athlete.id, record.kind, key))
    changed = False
    if receipt:
        if receipt.digest != digest:
            raise Conflict("key_reused")
    else:
        if isinstance(record, (dto.WellnessCreate, dto.WellnessUpdate)):
            uid, version, changed = write_wellness(session, athlete, record)
        else:
            uid, version, changed = write_training(session, athlete, record)
        receipt = Receipt(
            athlete_id=athlete.id,
            kind=record.kind,
            idempotency_id=key,
            digest=digest,
            record_id=uid,
            version=version,
            client_timestamp=record.client_timestamp,
        )
        session.add(receipt)
        session.flush()
    return dto.Result(
        index=index,
        idempotency_id=key,
        status="success" if changed else "duplicate",
        record_id=receipt.record_id,
        version=receipt.version,
        processed_at=receipt.processed_at,
    )


def process(session: Session, athlete: Profile, batch: dto.Batch) -> dto.Response:
    if batch.account_id != athlete.id:
        raise HTTPException(403)
    results = []
    # The request's profile lock serializes online and offline mutations for this athlete.
    for index, raw in enumerate(batch.records):
        try:
            record = dto.ParsedRecord.model_validate(raw).root
        except ValidationError:
            results.append(
                dto.Result(index=index, status="validation_failure", reason="invalid_record")
            )
            continue
        key = record.data.idempotency_id
        try:
            with session.begin_nested():
                result = apply(session, athlete, record, index)
        except Conflict as exc:
            result = dto.Result(
                index=index,
                idempotency_id=key,
                status="conflict",
                reason=exc.reason,
                record_id=exc.current.id if exc.current else None,
                version=exc.current.version if exc.current else None,
            )
        except HTTPException as exc:
            if exc.status_code not in (404, 409, 422):
                raise
            if exc.status_code == 422:
                result = dto.Result(
                    index=index,
                    idempotency_id=key,
                    status="validation_failure",
                    reason="invalid_plan"
                    if record.kind == "training" and exc.detail != "invalid_date"
                    else "invalid_date",
                )
            else:
                result = dto.Result(
                    index=index,
                    idempotency_id=key,
                    status="conflict",
                    reason="unavailable" if exc.status_code == 404 else "key_reused",
                )
        results.append(result)
    if any(r.status == "success" for r in results):
        # Database triggers invalidate from the earliest changed date. Rebuild the current
        # evidence window once per batch and leave older ranges to historical reads.
        scope = analytics.personal_scope(athlete)
        analytics.snapshots(session, scope, scope.today - LOOKBACK * DAY, scope.today + DAY)
    return dto.Response(server_timestamp=datetime.now(UTC), results=results)
