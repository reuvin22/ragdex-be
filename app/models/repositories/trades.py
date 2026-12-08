"""Journal storage.

Every function here takes ``uid`` as its first argument and reaches the data
through ``_owned(uid)``. There is no code path that builds a query
across accounts, which is what keeps one trader's journal out of another's
even though the Admin SDK ignores Firestore rules.
"""

from __future__ import annotations

import base64
import binascii
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any, cast, get_args

from google.cloud.firestore_v1 import (
    SERVER_TIMESTAMP,
    DocumentSnapshot,
    FieldFilter,
    Query,
)
from pydantic import ValidationError

from app.core.crypto import seal_fields, unseal_fields
from app.core.errors import AppError, NotFoundError
from app.db.firestore import get_client, journal_collection
from app.models.schemas.checklist import TimeframeRead
from app.models.schemas.trade import Trade, TradeCreate, TradeUpdate, TradingSession

MAX_PAGE_SIZE = 200

#: The session values a stored document is allowed to hold, taken from the
#: schema rather than restated, so the two cannot drift apart.
_KNOWN_SESSIONS: frozenset[str] = frozenset(get_args(TradingSession))


def _to_decimal(value: Any) -> Decimal | None:
    if value is None:
        return None
    if isinstance(value, Decimal):
        return value
    try:
        return Decimal(str(value))
    except (ValueError, ArithmeticError):
        return None


def _to_datetime(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=UTC)
    return None


# What gets encrypted, and — just as important — what does not.
#
# Everything a person wrote or that says what they traded is sealed. The four
# left out are the ones Firestore itself has to understand:
#
#   uid                  every query is filtered by it
#   createdAt/updatedAt  every list is ordered by it, and paging seeks on it
#
# Sealing those would hide little (a uid is not a secret; a timestamp is coarse)
# and would break listing and paging completely, because Firestore cannot order
# or range over ciphertext. That is the honest boundary of this approach: the
# fields you can query are the fields you cannot hide.
_SEALED = frozenset(
    {
        "ticker",
        "direction",
        "account",
        "size",
        "sizeUnit",
        "entryPrice",
        "exitPrice",
        "entryAt",
        "exitAt",
        "setup",
        "sessions",
        # Legacy. Trades written before a trade could span two sessions hold a
        # single sealed string under this key; it is still listed so those
        # documents decrypt. Nothing writes it any more — see _sessions_of().
        "session",
        "rationale",
        "stopLoss",
        "takeProfit",
        "screenshots",
        # Legacy, like "session" above: one sealed string per trade, from
        # before a trade could carry more than one chart. Listed so those
        # documents still decrypt — see _screenshots_of().
        "screenshot",
        "compliedEntry",
        "compliedExit",
        "compliedManagement",
        "checklist",
        "timeframeReads",
        "emotionBefore",
        "emotionDuring",
        "mistakes",
        "notes",
        "netPl",
        "riskReward",
    }
)


def _readable(snapshot: DocumentSnapshot) -> dict[str, Any]:
    """The document as the rest of this module expects it: decrypted."""
    return unseal_fields(snapshot.to_dict() or {}, _SEALED)


def _sessions_of(data: dict[str, Any]) -> list[TradingSession]:
    """The sessions a stored trade spans, whichever shape it was written in.

    A trade used to hold one session as a string, because the bands were
    treated as tiling the clock. They do not: Asia runs into London and London
    into New York, and a trade held across a handover belongs to both. Rather
    than rewrite every existing document, the old key is read and lifted into
    the list — so a trade written last year and one written today answer the
    same question the same way.

    Unrecognised values are dropped rather than passed through. They would
    otherwise fail validation on the way into ``Trade``, and one unreadable
    field in one document would take a whole page of the journal down with it.
    """
    stored = data.get("sessions")
    if isinstance(stored, list):
        candidates: list[Any] = stored
    else:
        legacy = data.get("session")
        candidates = [legacy]

    return [
        cast(TradingSession, entry)
        for entry in candidates
        if isinstance(entry, str) and entry in _KNOWN_SESSIONS
    ]


def _screenshots_of(data: dict[str, Any]) -> list[str]:
    """The charts on a stored trade, whichever shape it was written in.

    A trade used to hold one chart as a string. Rather than rewrite every
    existing document, the old key is read and lifted into the list, so a
    trade filed last year opens the same way as one filed today.

    Anything that is not a non-empty string is dropped rather than passed
    through: it would fail validation on the way into ``Trade``, and one
    unreadable field in one document would take a whole page down with it.
    """
    stored = data.get("screenshots")
    candidates: list[Any] = (
        stored if isinstance(stored, list) else [data.get("screenshot")]
    )

    return [entry for entry in candidates if isinstance(entry, str) and entry]


def _reads_of(data: dict[str, Any]) -> list[TimeframeRead]:
    """Stored timeframe reads, skipping any that no longer validate."""
    reads: list[TimeframeRead] = []
    for row in data.get("timeframeReads") or []:
        try:
            reads.append(TimeframeRead.model_validate(row))
        except ValidationError:
            continue
    return reads


def _to_trade(snapshot: DocumentSnapshot) -> Trade:
    data = _readable(snapshot)
    return Trade(
        id=snapshot.id,
        ticker=data.get("ticker", ""),
        direction=data.get("direction", "Long"),
        account=data.get("account", ""),
        size=_to_decimal(data.get("size")),
        size_unit=data.get("sizeUnit", "Shares"),
        entry_price=_to_decimal(data.get("entryPrice")),
        exit_price=_to_decimal(data.get("exitPrice")),
        entry_at=_to_datetime(data.get("entryAt")),
        exit_at=_to_datetime(data.get("exitAt")),
        setup=data.get("setup", ""),
        sessions=_sessions_of(data),
        rationale=data.get("rationale", ""),
        stop_loss=_to_decimal(data.get("stopLoss")),
        take_profit=_to_decimal(data.get("takeProfit")),
        screenshots=_screenshots_of(data),
        complied_entry=data.get("compliedEntry", ""),
        complied_exit=data.get("compliedExit", ""),
        complied_management=data.get("compliedManagement", ""),
        checklist=[str(item) for item in data.get("checklist", [])],
        timeframe_reads=_reads_of(data),
        emotion_before=data.get("emotionBefore", ""),
        emotion_during=data.get("emotionDuring", ""),
        mistakes=list(data.get("mistakes", [])),
        notes=data.get("notes", ""),
        net_pl=_to_decimal(data.get("netPl")),
        risk_reward=_to_decimal(data.get("riskReward")),
        created_at=_to_datetime(data.get("createdAt")),
        updated_at=_to_datetime(data.get("updatedAt")),
    )


def _to_document(payload: TradeCreate | TradeUpdate, *, partial: bool) -> dict[str, Any]:
    """Map snake_case fields onto the camelCase keys the client already reads.

    The web app talks to Firestore directly as well, so both writers have to
    agree on the document shape.
    """
    names = {
        "ticker": "ticker",
        "direction": "direction",
        "account": "account",
        "size": "size",
        "size_unit": "sizeUnit",
        "entry_price": "entryPrice",
        "exit_price": "exitPrice",
        "entry_at": "entryAt",
        "exit_at": "exitAt",
        "setup": "setup",
        "sessions": "sessions",
        "rationale": "rationale",
        "stop_loss": "stopLoss",
        "take_profit": "takeProfit",
        "net_pl": "netPl",
        "risk_reward": "riskReward",
        "screenshots": "screenshots",
        "complied_entry": "compliedEntry",
        "complied_exit": "compliedExit",
        "complied_management": "compliedManagement",
        "checklist": "checklist",
        "timeframe_reads": "timeframeReads",
        "emotion_before": "emotionBefore",
        "emotion_during": "emotionDuring",
        "mistakes": "mistakes",
        "notes": "notes",
    }

    dumped = payload.model_dump(exclude_unset=partial)
    document: dict[str, Any] = {}

    for field, key in names.items():
        if field not in dumped:
            continue
        value = dumped[field]
        document[key] = float(value) if isinstance(value, Decimal) else value

    return document


def session_for(entry_at: datetime | None) -> str:
    """Which trading session an entry time falls in.

    Bands in UTC, chosen so they tile the clock rather than overlap. The real
    sessions do overlap — London and New York share four hours, and that
    overlap is where much of the day's volume is — but a trade happens once and
    has to land in one bucket, so each hour is assigned to the session that
    dominates it.

    An approximation in one known way: the London and New York opens shift by
    an hour with daylight saving and these bounds do not. That moves a handful
    of trades near a boundary and is not worth a timezone database, but it is
    the reason a trader who cares should pick the session themselves rather
    than leave it to be worked out.
    """
    if entry_at is None:
        return ""

    hour = entry_at.astimezone(UTC).hour

    if 7 <= hour < 12:
        return "london"
    if 12 <= hour < 21:
        return "newyork"
    # 21:00 through 07:00 — Sydney opens at 21:00 and Tokyo at 00:00.
    return "asia"


def _derive(document: dict[str, Any]) -> dict[str, Any]:
    """Figures the server works out.

    P&L the trader entered is kept as given: it is what the broker paid out,
    with commission, swap and contract size already in it, and the calendar
    and every statistic are meant to agree with the trader's statement. Only
    a blank one is filled in from the prices, and that arithmetic is exact
    only where one point is worth one unit — shares, mostly.
    """
    entry = document.get("entryPrice")
    exit_price = document.get("exitPrice")
    size = document.get("size")
    stop = document.get("stopLoss")
    target = document.get("takeProfit")
    direction = document.get("direction", "Long")

    if document.get("netPl") is None:
        if entry is not None and exit_price is not None and size is not None:
            move = exit_price - entry if direction == "Long" else entry - exit_price
            document["netPl"] = round(move * size, 2)
        else:
            # Still open, or reopened: no result describes it yet.
            document["netPl"] = None

    # Same rule as P&L: the trader's ratio stands, a blank one is worked out.
    if document.get("riskReward") is None:
        if entry is not None and stop is not None and target is not None:
            risk = abs(entry - stop)
            reward = abs(target - entry)
            document["riskReward"] = round(reward / risk, 2) if risk else None
        else:
            document["riskReward"] = None

    # "No idea" plus an entry time is answerable, so answer it rather than
    # storing a blank the statistics then have to skip. Sessions the trader
    # chose themselves are never overwritten — _sessions_of reads the legacy
    # single-string key too, so editing an old trade does not look like an
    # empty answer and get one invented for it.
    #
    # Derivation still produces one session where a trader may pick two, and
    # that asymmetry is deliberate: it reads a single instant, the entry, and
    # an instant falls in exactly one band. That a trade was still open when
    # the next session took over is not in the entry time — only the trader
    # knows it.
    if not _sessions_of(document):
        derived = session_for(document.get("entryAt"))
        if derived:
            document["sessions"] = [derived]

    return document


# The uid field is written by this module and never accepted from a payload.
# Every schema is extra="forbid" and none of them declares it, so there is no
# request shape that could set it — but it is named here so the reason is on
# the page rather than inferred.
_OWNER = "uid"


def _owned(uid: str) -> Any:
    """The journal, narrowed to one trader.

    The single place the ownership filter is written. `journal` is a flat
    collection, so nothing about its shape stops a query spanning accounts —
    what stops it is that every read below starts here and nowhere else.
    """
    return journal_collection().where(filter=FieldFilter(_OWNER, "==", uid))


def _owned_doc(uid: str, trade_id: str) -> DocumentSnapshot:
    """One trade, if it belongs to this trader.

    A document id is guessable in a flat collection in a way it was not when
    the journal lived under the account, so ownership is checked on read rather
    than assumed from the path. A trade belonging to someone else reads as
    absent, not as forbidden: which of the two it is, is not a caller's
    business.
    """
    snapshot: DocumentSnapshot = journal_collection().document(trade_id).get()
    if not snapshot.exists or (snapshot.to_dict() or {}).get(_OWNER) != uid:
        raise NotFoundError("That trade is not in your journal.")
    return snapshot


def _cursor_of(snapshot: DocumentSnapshot) -> str:
    return base64.urlsafe_b64encode(snapshot.id.encode()).decode()


def _decode_cursor(cursor: str) -> str:
    try:
        return base64.urlsafe_b64decode(cursor.encode()).decode()
    except (binascii.Error, UnicodeDecodeError) as exc:
        raise AppError("That page cursor is not valid.", code="bad_cursor") from exc


def list_trades(
    uid: str, *, limit: int = 50, cursor: str | None = None
) -> tuple[list[Trade], str | None]:
    limit = max(1, min(limit, MAX_PAGE_SIZE))

    # Needs the composite index in firestore.indexes.json: a filter on one
    # field ordered by another is not served by Firestore's automatic
    # single-field indexes.
    query = (
        _owned(uid)
        .order_by("createdAt", direction=Query.DESCENDING)
        .limit(limit + 1)
    )

    if cursor:
        # Through _owned_doc, so a cursor lifted from another account's page is
        # refused rather than used as a starting point in this one.
        anchor = _owned_doc(uid, _decode_cursor(cursor))
        query = query.start_after(anchor)

    snapshots = list(query.stream())
    has_more = len(snapshots) > limit
    page = snapshots[:limit]

    return [_to_trade(item) for item in page], _cursor_of(page[-1]) if has_more else None


def get_trade(uid: str, trade_id: str) -> Trade:
    return _to_trade(_owned_doc(uid, trade_id))


def create_trade(uid: str, payload: TradeCreate) -> Trade:
    document = _derive(_to_document(payload, partial=False))
    document["createdAt"] = SERVER_TIMESTAMP
    document["updatedAt"] = SERVER_TIMESTAMP

    # Stamped here, never taken from the payload. It is what every read filters
    # on, so a trade written without it belongs to nobody and is invisible.
    document[_OWNER] = uid

    reference = journal_collection().document()
    reference.set(seal_fields(document, _SEALED))
    return _to_trade(reference.get())


def update_trade(uid: str, trade_id: str, payload: TradeUpdate) -> Trade:
    existing = _owned_doc(uid, trade_id)
    reference = existing.reference

    changes = _to_document(payload, partial=True)
    if not changes:
        return _to_trade(existing)

    # Derive from the merged view: a partial edit still has to produce a
    # correct P&L, and the fields it needs may not all be in the patch. The
    # existing half is decrypted first, or the arithmetic would run on
    # ciphertext. A figure in the patch is the trader's and survives; a stored
    # one may have been derived from prices this edit changes, so it does not.
    merged = {**_readable(existing), **changes}
    for key in ("netPl", "riskReward"):
        if key not in changes:
            merged.pop(key, None)
    derived = _derive(merged)

    changes["netPl"] = derived.get("netPl")
    changes["riskReward"] = derived.get("riskReward")
    changes["updatedAt"] = SERVER_TIMESTAMP

    reference.update(seal_fields(changes, _SEALED))
    # cast because the Firestore stubs type DocumentReference.get() as possibly
    # awaitable; this client is the synchronous one and never returns a future.
    return _to_trade(cast(DocumentSnapshot, reference.get()))


def delete_trade(uid: str, trade_id: str) -> None:
    _owned_doc(uid, trade_id).reference.delete()


#: Firestore's ceiling on writes in one batch.
_BATCH_LIMIT = 500


def rename_account(uid: str, old: str, new: str) -> int:
    """Move every trade filed under one journal to another; returns how many.

    A scan rather than a query: the account name is sealed, and Firestore
    cannot filter on ciphertext. Batched so a long journal is a handful of
    writes rather than one round trip per trade.
    """
    matching = [
        snapshot.reference
        for snapshot in _owned(uid).stream()
        if _readable(snapshot).get("account", "") == old
    ]
    for start in range(0, len(matching), _BATCH_LIMIT):
        batch = get_client().batch()
        for reference in matching[start : start + _BATCH_LIMIT]:
            batch.update(
                reference,
                {**seal_fields({"account": new}, _SEALED), "updatedAt": SERVER_TIMESTAMP},
            )
        batch.commit()
    return len(matching)


def all_trades(uid: str, *, limit: int = 300) -> list[Trade]:
    """The window the coach and the analytics read. Bounded so one very long
    journal cannot turn a request into a scan of everything."""
    query = (
        _owned(uid)
        .order_by("createdAt", direction=Query.DESCENDING)
        .limit(min(limit, 1_000))
    )
    return [_to_trade(snapshot) for snapshot in query.stream()]
