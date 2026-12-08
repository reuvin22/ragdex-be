"""The trader's checklist: items on the profile, ticks per trade and per day."""

from __future__ import annotations

from datetime import date

import pytest
from app.models.repositories import checklist as repo
from app.models.schemas.checklist import ChecklistDay, ChecklistDayUpdate
from app.models.schemas.profile import ProfileUpdate
from app.models.schemas.trade import TradeCreate, TradeUpdate
from pydantic import ValidationError


def test_items_are_listed_once_by_id() -> None:
    update = ProfileUpdate(
        checklist=[
            {"id": "fvg", "label": " FVG ", "scope": "trade"},
            {"id": "bias", "label": "Daily Bias", "scope": "day"},
            {"id": "fvg", "label": "FVG again", "scope": "trade"},
        ]
    )
    assert [(item.id, item.scope) for item in update.checklist or []] == [
        ("fvg", "trade"),
        ("bias", "day"),
    ]


@pytest.mark.parametrize(
    "bad",
    [
        {"id": "fvg", "label": "", "scope": "trade"},
        {"id": "has space", "label": "FVG", "scope": "trade"},
        {"id": "fvg", "label": "FVG", "scope": "week"},
    ],
)
def test_bad_items_are_refused(bad: dict) -> None:
    with pytest.raises(ValidationError):
        ProfileUpdate(checklist=[bad])


def test_a_trade_keeps_its_ticks_once_each() -> None:
    from app.models.repositories.trades import _SEALED, _to_document

    trade = TradeCreate(ticker="NQ", direction="Long", checklist=["fvg", "ifvg", "fvg"])
    assert _to_document(trade, partial=False)["checklist"] == ["fvg", "ifvg"]
    assert _to_document(TradeUpdate(checklist=[]), partial=True) == {"checklist": []}
    assert "checklist" in _SEALED


def test_a_day_update_drops_repeats() -> None:
    assert ChecklistDayUpdate(checked=["bias", "pm", "bias"]).checked == ["bias", "pm"]


def test_days_are_scoped_to_the_token_uid(client, monkeypatch, verified_user) -> None:
    seen: dict = {}

    def fake_set(uid, day, checked):
        seen.update(uid=uid, day=day, checked=checked)
        return ChecklistDay(day=day, checked=checked)

    def fake_list(uid, since, until):
        seen.update(list_uid=uid, since=since, until=until)
        return [ChecklistDay(day=date(2026, 12, 7), checked=["bias"])]

    monkeypatch.setattr(repo, "set_day", fake_set)
    monkeypatch.setattr(repo, "list_days", fake_list)

    put = client.put(
        "/api/v1/checklist/days/2026-12-08", json={"checked": ["pm", "bias"]}
    )
    assert put.status_code == 200
    assert seen["uid"] == verified_user.uid
    assert seen["day"] == date(2026, 12, 8)
    assert put.json() == {"day": "2026-12-08", "checked": ["pm", "bias"]}

    got = client.get(
        "/api/v1/checklist/days",
        params={"since": "2026-12-01", "until": "2026-12-08"},
    )
    assert got.status_code == 200
    assert got.json() == {"items": [{"day": "2026-12-07", "checked": ["bias"]}]}
    assert seen["list_uid"] == verified_user.uid


def test_a_backwards_range_is_refused(client, verified_user) -> None:
    response = client.get(
        "/api/v1/checklist/days", params={"since": "2026-12-08", "until": "2026-12-01"}
    )
    assert response.status_code == 422


def test_a_strategy_keeps_timeframes_highest_first() -> None:
    update = ProfileUpdate(
        timeframe_strategy={
            "timeframes": ["15m", "1D", "4H"],
            "options": {
                "4H": [" Bullish bias ", "bullish bias", "Bearish bias", ""],
                "1H": ["Uptrend", "Downtrend"],
                "15m": [],
            },
        }
    )
    strategy = update.timeframe_strategy
    assert strategy is not None
    assert strategy.timeframes == ["1D", "4H", "15m"]
    # Each timeframe keeps its own list; a cleared one stays cleared.
    assert strategy.options == {
        "4H": ["Bullish bias", "Bearish bias"],
        "1H": ["Uptrend", "Downtrend"],
        "15m": [],
    }


def test_a_shared_list_from_the_first_version_is_kept_per_timeframe() -> None:
    from app.models.repositories.profiles import _strategy_of

    stored = {
        "timeframeStrategy": {"timeframes": ["4H", "15m"], "options": ["Long", "Short"]}
    }
    strategy = _strategy_of(stored)
    assert strategy.options == {"4H": ["Long", "Short"], "15m": ["Long", "Short"]}
    # No shared list saved means no lists: the client's defaults apply.
    cleared = {"timeframeStrategy": {"timeframes": ["4H"], "options": []}}
    assert _strategy_of(cleared).options == {}


def test_a_timeframe_outside_the_list_is_refused() -> None:
    with pytest.raises(ValidationError):
        ProfileUpdate(timeframe_strategy={"timeframes": ["2H"], "options": {}})


def test_a_trade_keeps_one_read_per_timeframe() -> None:
    from app.models.repositories.trades import _SEALED, _reads_of, _to_document

    trade = TradeCreate(
        ticker="NQ",
        direction="Long",
        timeframe_reads=[
            {"timeframe": "15m", "picks": ["FVG", "fvg", "Long"]},
            {"timeframe": "4H", "picks": ["Bullish bias"]},
            {"timeframe": "1H", "picks": []},
        ],
    )
    stored = _to_document(trade, partial=False)["timeframeReads"]
    assert stored == [
        {"timeframe": "4H", "picks": ["Bullish bias"]},
        {"timeframe": "15m", "picks": ["FVG", "Long"]},
    ]
    assert "timeframeReads" in _SEALED
    # A stored row that no longer validates costs that row only.
    rows = _reads_of({"timeframeReads": [*stored, {"timeframe": "2H", "picks": ["x"]}]})
    assert [read.timeframe for read in rows] == ["4H", "15m"]


def test_five_minutes_sits_between_fifteen_and_one() -> None:
    update = ProfileUpdate(timeframe_strategy={"timeframes": ["1m", "5m", "15m"]})
    assert update.timeframe_strategy is not None
    assert update.timeframe_strategy.timeframes == ["15m", "5m", "1m"]
