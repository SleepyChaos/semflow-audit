"""A cache-only worker can resolve an overdue operation still waiting in the queue."""

import logging
from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import update
from sqlmodel import Session

from app.core.db import engine
from app.models import get_datetime_utc
from app.persistence.audit_models import AuditRun
from app.persistence.stage_models import StageRun
from app.research_bridge.archive_replay import replay_scan, replay_stage
from app.research_bridge.stage_cache import CACHE_MISS
from app.services.archive_cache import pinned_chain

logger = logging.getLogger(__name__)
QUEUE = "archive-cache"


def remaining_seconds(identifier, created_at, *, now=None):
    # UUIDs are already random. A stable offset keeps redelivery from extending
    # the waiting period or assigning a second deadline to the same operation.
    deadline = created_at.replace(tzinfo=UTC) + timedelta(
        milliseconds=20_000 + identifier.int % 10_001
    )
    return max(0.0, (deadline - (now or datetime.now(UTC))).total_seconds())


def _eligible(session, operation):
    if isinstance(operation, AuditRun):
        return bool(pinned_chain(session, operation.id, projected=False))
    chain = pinned_chain(session, operation.audit_id)
    return bool(chain and chain["stages"].get(operation.kind))


def schedule_fallback(session, operation):
    if operation.status != "queued" or not _eligible(session, operation):
        return
    from app.jobs.archive_cache import execute_archive_fallback

    try:
        execute_archive_fallback.apply_async(
            args=[str(operation.id), isinstance(operation, AuditRun)],
            countdown=remaining_seconds(operation.id, operation.created_at),
            queue=QUEUE,
        )
    except Exception as exc:
        logger.warning("Archive fallback delivery deferred (%s)", type(exc).__name__)


def attempt_fallback(identifier: str, scan: bool) -> bool:
    model = AuditRun if scan else StageRun
    with Session(engine) as session:
        operation = session.get(model, UUID(identifier))
        if (
            operation is None
            or operation.status != "queued"
            or not _eligible(session, operation)
        ):
            return False
        if remaining_seconds(operation.id, operation.created_at) > 0:
            return False
        result = session.execute(
            update(model)
            .where(model.id == operation.id, model.status == "queued")
            .values(status="running", updated_at=get_datetime_utc())
        )
        if result.rowcount != 1:
            return False
        # The claim is committed only by a successful projector. On cache miss
        # the transaction rolls back and the ordinary queue delivery can claim it.
        try:
            if scan:
                return replay_scan(session, operation) is not None
            audit = session.get(AuditRun, operation.audit_id)
            if audit.status != "completed":
                return False
            if operation.kind == "report":
                from app.services.report_generation import ReportService

                return (
                    ReportService(identifier, None, session=session).replay()
                    is not None
                )
            return replay_stage(session, operation, audit) is not None
        except CACHE_MISS as exc:
            logger.info(
                "Archive fallback %s unavailable (%s)", identifier, type(exc).__name__
            )
            return False
