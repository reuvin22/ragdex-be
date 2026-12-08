"""The daily half of the trader's checklist. The items themselves live on the
profile, and per-trade ticks on each trade."""

from __future__ import annotations

from datetime import date, timedelta

from fastapi import APIRouter, Query

from app.controllers.deps import ReadUser, StandardRateLimit, WriteUser
from app.core.errors import AppError
from app.models.repositories import checklist as repo
from app.models.schemas.checklist import ChecklistDay, ChecklistDays, ChecklistDayUpdate
from app.models.schemas.common import ErrorResponse

router = APIRouter(
    prefix="/checklist",
    tags=["checklist"],
    dependencies=[StandardRateLimit],
    responses={
        401: {"model": ErrorResponse, "description": "Not signed in"},
        429: {"model": ErrorResponse, "description": "Rate limited"},
    },
)


@router.get("/days", response_model=ChecklistDays, summary="Daily checklist history")
async def list_days(
    user: ReadUser,
    since: date | None = Query(default=None),
    until: date | None = Query(default=None),
) -> ChecklistDays:
    """Oldest first. Defaults to the last year."""
    end = until or date.today() + timedelta(days=1)
    start = since or end - timedelta(days=repo.MAX_DAYS - 1)
    if start > end:
        raise AppError(
            "since must not be after until.", status_code=422, code="bad_range"
        )
    return ChecklistDays(items=repo.list_days(user.uid, start, end))


@router.put(
    "/days/{day}", response_model=ChecklistDay, summary="Tick one day's checklist"
)
async def set_day(
    user: WriteUser, day: date, payload: ChecklistDayUpdate
) -> ChecklistDay:
    return repo.set_day(user.uid, day, payload.checked)
