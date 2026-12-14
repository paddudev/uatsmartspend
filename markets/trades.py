"""Trade levels and trade outcomes, shared by training (labels) and scanning (cards).

Training labels each bar with what the card made at that bar would have done, so the model
learns the actual trade: entry at the close, stop and target from trade_levels(), then the
next `hold` bars decide it:

  win      the target was reached before the stop                    R = reward / risk
  loss     the stop was reached first (a bar touching both counts    R = -1, or worse if the
           as a loss, since the intrabar order is unknown)               bar opened beyond the stop
  timeout  neither within `hold` bars                                R = move to the last close / risk
"""

import numpy as np
import pandas as pd

from markets.config import MIN_RISK_REWARD

WIN, LOSS, TIMEOUT = 1, -1, 0


def trade_levels(action: int, close: float, atr: float, levels: dict):
    """Entry, stop and target from S/R and Fibonacci levels; None if no target clears MIN_RISK_REWARD."""
    if not (np.isfinite(close) and np.isfinite(atr) and atr > 0):
        return None
    supports = sorted(levels.get("support", []), reverse=True)
    resistances = sorted(levels.get("resistance", []))
    fibs = list(levels.get("fibonacci", {}).values())

    if action == 1:
        near = [s for s in supports if close - s <= 2.5 * atr]
        stop = (near[0] - 0.25 * atr) if near else close - 1.5 * atr
        stop = min(stop, close - 0.5 * atr)
        candidates = sorted({*resistances, *[f for f in fibs if f > close]})
        candidates = [c for c in candidates if c > close] + [close + 3 * atr]
    else:
        near = [r for r in resistances if r - close <= 2.5 * atr]
        stop = (near[0] + 0.25 * atr) if near else close + 1.5 * atr
        stop = max(stop, close + 0.5 * atr)
        candidates = sorted({*supports, *[f for f in fibs if f < close]}, reverse=True)
        candidates = [c for c in candidates if c < close] + [close - 3 * atr]

    risk = abs(close - stop)
    if not risk:
        return None
    ok = [t for t in candidates if abs(t - close) / risk >= MIN_RISK_REWARD]
    if not ok:
        return None
    target = ok[0]
    return round(close, 2), round(stop, 2), round(target, 2), round(abs(target - close) / risk, 2)


def trade_outcome(df: pd.DataFrame, t: int, action: int, entry: float, stop: float, target: float,
                  hold: int) -> tuple[int, float] | None:
    """(outcome, R multiple) of a trade entered at bar t's close; None without `hold` future bars."""
    result = trade_exit(df, t, action, entry, stop, target, hold)
    return result[:2] if result else None


def trade_exit(df: pd.DataFrame, t: int, action: int, entry: float, stop: float, target: float,
               hold: int) -> tuple[int, float, int] | None:
    """(outcome, R multiple, position of the exit bar) of a trade entered at bar t's close."""
    if t + hold >= len(df):
        return None
    risk = abs(entry - stop)
    reward = abs(target - entry)
    future = df.iloc[t + 1: t + 1 + hold]
    for i, (o, h, low) in enumerate(zip(future["open"].to_numpy(), future["high"].to_numpy(), future["low"].to_numpy())):
        exit_at = t + 1 + i
        if action == 1:
            if o <= stop:                         # gapped through the stop
                return LOSS, (o - entry) / risk, exit_at
            if low <= stop:
                return LOSS, -1.0, exit_at
            if h >= target:
                return WIN, reward / risk, exit_at
        else:
            if o >= stop:
                return LOSS, (entry - o) / risk, exit_at
            if h >= stop:
                return LOSS, -1.0, exit_at
            if low <= target:
                return WIN, reward / risk, exit_at
    last = float(future["close"].iloc[-1])
    return TIMEOUT, action * (last - entry) / risk, t + hold


def trading_days(start, end) -> int:
    """Weekdays from one bar's date to a later bar's date (0 when both fall on the same day)."""
    return int(np.busday_count(pd.Timestamp(start).date(), pd.Timestamp(end).date()))
