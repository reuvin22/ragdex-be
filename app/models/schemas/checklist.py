"""The trader's own pre-trade checklist."""

from __future__ import annotations

from datetime import date
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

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


#: The charts a trader reads top-down, highest first.
Timeframe = Literal["1D", "4H", "1H", "30m", "15m", "5m", "1m"]
TIMEFRAMES: tuple[Timeframe, ...] = ("1D", "4H", "1H", "30m", "15m", "5m", "1m")

#: What a timeframe can be read as, or a checklist item seen on it.
Pick = Annotated[str, Field(min_length=1, max_length=80)]
MAX_TIMEFRAME_OPTIONS = 30
MAX_PICKS = 20


def _unique_text(values: Any) -> Any:
    """Trimmed, blanks dropped, one of each whatever its casing. Runs before
    validation, so a blank entry is dropped rather than refused."""
    if not isinstance(values, list):
        return values
    kept: dict[str, str] = {}
    for value in values:
        if not isinstance(value, str):
            return values
        cleaned = value.strip()
        if cleaned and cleaned.lower() not in kept:
            kept[cleaned.lower()] = cleaned
    return list(kept.values())


Options = Annotated[list[Pick], Field(max_length=MAX_TIMEFRAME_OPTIONS)]


class TimeframeStrategy(BaseModel):
    """Which timeframes the trader reads, and what each one can be read as.

    Per timeframe, because each answers a different question: 4H the bias,
    1H the trend, 15m the entry. A timeframe with no list of its own gets the
    client's defaults; an empty list means the trader cleared it.
    """

    model_config = ConfigDict(extra="forbid")

    timeframes: list[Timeframe] = Field(default_factory=list, max_length=len(TIMEFRAMES))
    options: dict[Timeframe, Options] = Field(default_factory=dict)

    @model_validator(mode="before")
    @classmethod
    def _shared_list_to_each(cls, data: Any) -> Any:
        """The first version kept one list for every timeframe. Read as that
        list on each chosen timeframe, so a saved setup is not lost."""
        if isinstance(data, dict) and isinstance(data.get("options"), list):
            shared = data["options"]
            chosen = data.get("timeframes") or []
            per_timeframe = {tf: list(shared) for tf in chosen} if shared else {}
            data = {**data, "options": per_timeframe}
        return data

    @field_validator("timeframes")
    @classmethod
    def _ordered(cls, values: list[str]) -> list[str]:
        # Highest first, whatever order they were picked in.
        return [tf for tf in TIMEFRAMES if tf in values]

    @field_validator("options", mode="before")
    @classmethod
    def _unique_options(cls, values: Any) -> Any:
        if not isinstance(values, dict):
            return values
        return {tf: _unique_text(options) for tf, options in values.items()}


class TimeframeRead(BaseModel):
    """What one timeframe showed for one trade: options and checklist items."""

    model_config = ConfigDict(extra="forbid")

    timeframe: Timeframe
    picks: list[Pick] = Field(default_factory=list, max_length=MAX_PICKS)

    @field_validator("picks", mode="before")
    @classmethod
    def _unique_picks(cls, values: Any) -> Any:
        return _unique_text(values)


def unique_reads(reads: list[TimeframeRead] | None) -> list[TimeframeRead] | None:
    """One read per timeframe, highest first; a timeframe with nothing picked
    is dropped rather than stored empty."""
    if reads is None:
        return None
    latest = {read.timeframe: read for read in reads if read.picks}
    return [latest[tf] for tf in TIMEFRAMES if tf in latest]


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
