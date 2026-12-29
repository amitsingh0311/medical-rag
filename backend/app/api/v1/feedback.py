"""Hospital-scoped feedback, review queue and reviewed cases."""

from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.chat import chat_access, library_access, private_response
from app.auth.dependencies import (
    get_database_session,
    require_database,
    require_permission,
    verify_csrf,
)
from app.auth.models import HospitalMembership
from app.rag.feedback import Review, Submission, validate

router = APIRouter(prefix="/feedback", tags=["feedback"], dependencies=[Depends(private_response)])
reviewer = require_permission("feedback.review")


@router.post("", status_code=204, dependencies=[Depends(verify_csrf), Depends(library_access)])
async def submit(
    body: Submission,
    request: Request,
    member: HospitalMembership = Depends(chat_access),
    db: AsyncSession | None = Depends(get_database_session),
) -> Response:
    session = require_database(db)
    receipt = validate(body.token, member, request.app.state.settings)
    values = receipt.model_dump(exclude={"expires"})
    values.update(user_id=member.user_id, category=body.category, comment=body.comment)
    result = await session.execute(
        text("""
        INSERT INTO answer_feedback(message_id,hospital_id,membership_id,user_id,
          category,comment,outcome,model,prompt_version,retrieval_version)
        VALUES (:message_id,:hospital_id,:membership_id,:user_id,:category,:comment,
          :outcome,:model,:prompt_version,:retrieval_version) ON CONFLICT DO NOTHING
    """),
        values,
    )
    if not result.rowcount:
        raise HTTPException(409, "Feedback already received for this response.")
    await session.commit()
    return Response(status_code=204, headers={"Cache-Control": "no-store"})


@router.get("")
async def dashboard(
    offset: int = Query(default=0, ge=0, le=10000000),
    member: HospitalMembership = Depends(reviewer),
    db: AsyncSession | None = Depends(get_database_session),
) -> dict[str, Any]:
    session = require_database(db)
    scope = {"hospital": member.hospital_id, "actor": member.user_id}
    rows = await session.execute(
        text("""
        SELECT message_id,created_at,category,comment,outcome,model,prompt_version,
          retrieval_version,state,resolution,reviewed_at,test_case,user_id<>:actor AS can_review
        FROM answer_feedback WHERE hospital_id=:hospital
        ORDER BY (state='open') DESC,created_at ASC,message_id LIMIT 100 OFFSET :offset
    """),
        {**scope, "offset": offset},
    )
    totals = await session.execute(
        text("""
        SELECT category, state, outcome, date_trunc('week',created_at AT TIME ZONE 'UTC') AS week,
               count(*) AS n
        FROM answer_feedback WHERE hospital_id=:hospital GROUP BY 1,2,3,4 ORDER BY 4 DESC
    """),
        scope,
    )
    return {
        "items": [dict(r) for r in rows.mappings()],
        "totals": [dict(r) for r in totals.mappings()],
    }


@router.patch("/{message_id}", status_code=204, dependencies=[Depends(verify_csrf)])
async def review(
    message_id: UUID,
    body: Review,
    member: HospitalMembership = Depends(reviewer),
    db: AsyncSession | None = Depends(get_database_session),
) -> Response:
    session = require_database(db)
    case = body.test_case
    if case and bool(case.expected_quote) != (case.expected_status == "answered"):
        raise HTTPException(422, "Provide a reference quote only for answerable cases.")
    result = await session.execute(
        text("""
        UPDATE answer_feedback SET reviewer_id=:reviewer,reviewed_at=now(),resolution=:resolution,
          state=:state,test_case=CAST(:case AS jsonb)
        WHERE message_id=:message AND hospital_id=:hospital AND state='open' AND user_id<>:actor
          AND (:state<>'approved' OR (comment<>:question AND comment<>:quote OR comment=''))
    """),
        dict(
            reviewer=member.id,
            actor=member.user_id,
            hospital=member.hospital_id,
            resolution=body.resolution,
            state="approved" if case else "resolved",
            case=case.model_dump_json() if case else None,
            message=message_id,
            question=case.question if case else "",
            quote=case.expected_quote if case else "",
        ),
    )
    if not result.rowcount:
        raise HTTPException(409, "Report unavailable or case duplicates the original comment.")
    await session.commit()
    return Response(status_code=204, headers={"Cache-Control": "no-store"})


@router.get("/cases")
async def reviewed_cases(
    member: HospitalMembership = Depends(reviewer),
    db: AsyncSession | None = Depends(get_database_session),
) -> list[dict[str, Any]]:
    rows = await require_database(db).scalars(
        text("""
        SELECT test_case FROM answer_feedback WHERE hospital_id=:hospital AND state='approved'
        ORDER BY reviewed_at,message_id
    """),
        {"hospital": member.hospital_id},
    )
    return list(rows)
