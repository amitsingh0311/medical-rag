"""Aggregate operational data only for the authenticated administrator's hospital."""

import asyncio
from datetime import UTC, datetime, timedelta
from time import perf_counter
from typing import Any

from fastapi import APIRouter, Depends, Request, Response
from redis.exceptions import RedisError
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import (
    get_database_session,
    record_audit,
    require_database,
    require_permission,
)
from app.auth.models import AuditEvent, HospitalMembership
from app.core.telemetry import distribution
from app.documents.models import DocumentProcessingJob as Job
from app.rag.budget import summary

router = APIRouter(tags=["operations"])


@router.get("/operations")
async def operations(
    request: Request,
    response: Response,
    member: HospitalMembership = Depends(require_permission("hospital.settings.manage")),
    db: AsyncSession | None = Depends(get_database_session),
) -> dict[str, Any]:
    response.headers["Cache-Control"] = "private, no-store"
    session = require_database(db)
    hospital = member.hospital_id
    start = perf_counter()
    await session.execute(select(1))
    database_ms = round((perf_counter() - start) * 1000, 2)
    redis_ms = None
    redis = request.app.state.redis
    if redis is not None and hasattr(redis, "ping"):
        try:
            start = perf_counter()
            if await asyncio.wait_for(redis.ping(), timeout=1):
                redis_ms = round((perf_counter() - start) * 1000, 2)
        except (RedisError, OSError, TimeoutError):
            pass
    since = datetime.now(UTC) - timedelta(hours=24)
    counts = await session.execute(
        select(Job.status, func.count())
        .where(Job.hospital_id == hospital, Job.created_at >= since)
        .group_by(Job.status)
    )
    jobs = (
        await session.execute(
            select(Job.created_at, Job.started_at, Job.completed_at)
            .where(
                Job.hospital_id == hospital, Job.created_at >= since, Job.started_at.is_not(None)
            )
            .order_by(Job.created_at.desc())
            .limit(1000)
        )
    ).all()
    audit = (
        await session.execute(
            select(AuditEvent.event_code, AuditEvent.outcome, func.count())
            .where(AuditEvent.hospital_id == hospital, AuditEvent.occurred_at >= since)
            .group_by(AuditEvent.event_code, AuditEvent.outcome)
            .order_by(AuditEvent.event_code)
        )
    ).all()
    result = request.app.state.monitor.summary(hospital)
    result.update(
        budget=await summary(session, hospital, request.app.state.settings),
        database_ms=database_ms,
        redis_ms=redis_ms,
        jobs=dict(counts.all()),
        queue=distribution([(s - c).total_seconds() * 1000 for c, s, _ in jobs if s >= c]),
        processing=distribution(
            [(e - s).total_seconds() * 1000 for _, s, e in jobs if e and e >= s]
        ),
        audit=[dict(event=event, outcome=outcome, count=n) for event, outcome, n in audit],
    )
    await record_audit(
        session,
        request,
        "operations.read",
        "success",
        actor_user_id=member.user_id,
        hospital_id=hospital,
        commit=True,
    )
    return result
