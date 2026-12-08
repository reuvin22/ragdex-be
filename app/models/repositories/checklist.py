"""Daily checklist ticks: one document per trader per date.

Per-trade ticks live on the trade itself; these are the ones done once a day —
pre-market analysis, daily bias — which belong to the date, not to any trade.
"""

from __future__ import annotations

from datetime import date

from google.cloud.firestore_v1 import SERVER_TIMESTAMP, FieldFilter

from app.db.firestore import checklist_days_collection
from app.models.schemas.checklist import ChecklistDay

#: A long enough history for a year of stats, small enough to read in one go.
MAX_DAYS = 400


def list_days(uid: str, since: date, until: date) -> list[ChecklistDay]:
    query = (
        checklist_days_collection(uid)
        .where(filter=FieldFilter("day", ">=", since.isoformat()))
        .where(filter=FieldFilter("day", "<=", until.isoformat()))
        .order_by("day")
        .limit(MAX_DAYS)
    )
    days: list[ChecklistDay] = []
    for snapshot in query.stream():
        data = snapshot.to_dict() or {}
        try:
            days.append(
                ChecklistDay(
                    day=date.fromisoformat(str(data.get("day"))),
                    checked=[str(item) for item in data.get("checked", [])],
                )
            )
        except ValueError:
            continue
    return days


def set_day(uid: str, day: date, checked: list[str]) -> ChecklistDay:
    """Replace one date's ticks. Unticking everything removes the record, so an
    empty day and a day never opened read the same."""
    reference = checklist_days_collection(uid).document(day.isoformat())
    if checked:
        reference.set(
            {"day": day.isoformat(), "checked": checked, "updatedAt": SERVER_TIMESTAMP}
        )
    else:
        reference.delete()
    return ChecklistDay(day=day, checked=checked)
