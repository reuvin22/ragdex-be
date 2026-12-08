"""The trader's own pre-trade checklist."""

from __future__ import annotations

from datetime import date
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

#: What one tick covers. A setup condition — a fair value gap, an inverse FVG —
#: is checked for each trade; preparation — pre-market analysis, daily bias,
#: power of three — is done once and covers every trade that day.
ChecklistScope = Literal["trade", "day"]

#: Past this the list is a manual, not a checklist.
MAX_CHECKLIST_ITEMS = 40

ItemId = Annotated[str, Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")]


def unique_ids(ids: list[str] | None) -> list[str] | None:
    """Order kept, repeats dropped: ticking twice is still one tick."""
    return None if ids is None else list(dict.fromkeys(ids))


class ChecklistItem(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    id: ItemId
    label: str = Field(min_length=1, max_length=80)
    scope: ChecklistScope = "trade"


class ChecklistDayUpdate(BaseModel):
    """The day-scope items ticked on one date — the whole set, replaced."""

    model_config = ConfigDict(extra="forbid")

    checked: list[ItemId] = Field(default_factory=list, max_length=MAX_CHECKLIST_ITEMS)

    @field_validator("checked")
    @classmethod
    def _unique(cls, ids: list[str]) -> list[str]:
        return unique_ids(ids) or []


class ChecklistDay(BaseModel):
    day: date
    checked: list[str] = Field(default_factory=list)


class ChecklistDays(BaseModel):
    items: list[ChecklistDay]
