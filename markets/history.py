"""Keeps every signal card after the next scan replaces it, and scores it once its hold period ends.

A card is scored exactly as the back-test scores a setup (markets.trades.trade_outcome): entered at
the close of the bar it was made on, it *wins* if the target is hit before the stop within
`hold_bars`, *loses* if the stop is hit first (or the price gaps through it), and otherwise *times
out* at the last close. So live results and back-test figures are directly comparable.
"""

import datetime
import logging

import pandas as pd
from sqlalchemy.orm import Session

import database_models
from markets import data
from markets.trades import LOSS, TIMEOUT, WIN, trade_outcome

log = logging.getLogger(__name__)
OUTCOME_NAMES = {WIN: "win", LOSS: "loss", TIMEOUT: "timeout"}
# Give up on a card whose bars never turn up (delisted, renamed, feed gap) after this long.
GIVE_UP_AFTER = {"hourly": datetime.timedelta(days=14), "daily": datetime.timedelta(days=60),
                 "weekly": datetime.timedelta(days=200)}


def aware(moment: datetime.datetime) -> datetime.datetime:
    """Treats a timezone-less datetime (some databases drop the zone) as UTC."""
    return moment if moment.tzinfo else moment.replace(tzinfo=datetime.timezone.utc)


def record(db: Session, cards: list) -> int:
    """Adds new scan cards (market_signals rows, already committed) to the history; returns how many
    were new. A card for the same stock, timeframe, side and bar as one already kept is skipped."""
    H = database_models.market_signal_history
    added = 0
    for card in cards:
        tech = card.technicals or {}
        bar_time = tech.get("bar_time")
        if not bar_time:
            continue
        exists = (db.query(H.id).filter(H.instrument_fk == card.instrument_fk, H.timeframe == card.timeframe,
                                        H.action == card.action, H.bar_time == bar_time).first())
        if exists:
            continue
        db.add(H(instrument_fk=card.instrument_fk, timeframe=card.timeframe, action=card.action, tier=card.tier,
                 confidence=card.confidence, entry=card.entry, stop_loss=card.stop_loss, target=card.target,
                 risk_reward=card.risk_reward, expected_r=tech.get("expected_r"),
                 backtest_win_rate=tech.get("backtest_win_rate"), hold_bars=int(tech.get("hold_bars") or 0),
                 bar_time=bar_time, generated_at=card.generated_at))
        added += 1
    db.commit()
    return added


def score(frame: pd.DataFrame, row) -> tuple[str, float] | None:
    """(outcome, R multiple) for one history row on its price bars; None if its hold isn't over yet."""
    when = pd.Timestamp(row.bar_time)
    if frame.index.tz is not None and when.tzinfo is None:
        when = when.tz_localize("UTC")
    position = frame.index.get_indexer([when])[0]
    if position < 0:
        return None
    action = 1 if row.action == "BUY" else -1
    result = trade_outcome(frame, position, action, row.entry, row.stop_loss, row.target, row.hold_bars)
    if result is None:
        return None
    outcome, r = result
    return OUTCOME_NAMES[outcome], float(r)


def evaluate(db: Session, update: bool = False) -> dict:
    """Scores every pending card whose hold period has passed. Uses the cached bars the scans keep
    fresh (update=False) unless asked to download."""
    H = database_models.market_signal_history
    I = database_models.market_instruments
    now = datetime.datetime.now(datetime.timezone.utc)
    pending = db.query(H, I.yahoo_ticker).join(I, I.id == H.instrument_fk).filter(H.outcome.is_(None)).all()
    summary = {"pending": len(pending), "scored": 0, "unavailable": 0, "waiting": 0}
    by_timeframe: dict[str, list] = {}
    for row, ticker in pending:
        by_timeframe.setdefault(row.timeframe, []).append((row, ticker))
    for timeframe, rows in by_timeframe.items():
        frames = data.history(timeframe, sorted({t for _, t in rows}), update=update)
        for row, ticker in rows:
            frame = frames.get(ticker)
            result = score(frame, row) if frame is not None and not frame.empty else None
            if result is None:
                if now - aware(row.generated_at) > GIVE_UP_AFTER[timeframe]:
                    row.outcome, row.evaluated_at = "unavailable", now
                    summary["unavailable"] += 1
                else:
                    summary["waiting"] += 1
                continue
            outcome, r = result
            row.outcome, row.r_multiple = outcome, round(r, 4)
            row.return_pct = round(r * abs(row.entry - row.stop_loss) / row.entry, 6) if row.entry else None
            row.evaluated_at = now
            summary["scored"] += 1
    db.commit()
    return summary
