"""Turns an indicator-enriched price history into model features for one bar.

`features_at(df, t)` only looks at rows up to and including t, so the same code builds
training rows from history and the live row for today's scan.
"""

import numpy as np
import pandas as pd

from markets import context, patterns

FEATURE_NAMES = [
    "ret_1", "ret_5", "ret_20",
    "close_sma20", "close_sma50", "close_sma200", "sma50_sma200", "ema20_ema50",
    "rsi", "rsi_momentum_zone", "macd_hist_atr", "macd_cross_recent", "golden_cross_recent",
    "bb_pct_b", "bb_width", "bb_squeeze",
    "vol_ratio", "obv_slope", "atr_pct",
    "dist_support_atr", "dist_resistance_atr", "support_touches", "resistance_touches", "breakout",
    "channel_slope", "channel_pos", "fib_dist_atr", "fib_trend",
    "pat_double_bottom", "pat_double_top", "pat_head_shoulders", "pat_asc_triangle", "pat_flag", "pat_cup_handle",
    "candle_signal", "candle_at_level", "pattern_score",
]
# Optional groups, each switched on per timeframe only where walk-forward testing showed it
# raises the strong-call win rate or the number of calls at the bar (config.FEATURE_GROUPS_ON).
FEATURE_GROUPS = {
    "context": ["ret_60", *context.CONTEXT_FEATURES],
    "vol_regime": [*context.GROUP_SOURCES["vix"], "atr_pctile", "rv_ratio"],
    "breadth": list(context.GROUP_SOURCES["breadth"]),
    "htf": list(context.GROUP_SOURCES["htf"]),
    "delivery": list(context.GROUP_SOURCES["delivery"]),
    "global": list(context.GROUP_SOURCES["global"]),
    "calendar": ["dow", "days_to_expiry", "month_end", "hour_ist"],
    "structure": ["gap_atr", "dist_hi_52w", "dist_lo_52w", "streak", "close_loc", "wick_ratio"],
}
# Everything features_at computes; a model uses a subset (see feature_names).
ALL_FEATURES = [*FEATURE_NAMES, *[f for names in FEATURE_GROUPS.values() for f in names]]
# NSE moved monthly F&O expiry from the last Thursday to the last Tuesday from September 2025.
EXPIRY_SWITCH = pd.Timestamp("2025-09-01", tz="UTC")


def feature_names(timeframe: str) -> list[str]:
    from markets.config import FEATURE_GROUPS_ON
    groups = FEATURE_GROUPS_ON.get(timeframe, ())
    names = [*FEATURE_NAMES, *[f for g in FEATURE_GROUPS if g in groups for f in FEATURE_GROUPS[g]]]
    # The hour of day only exists for hourly bars (an all-empty column breaks training).
    return names if timeframe == "hourly" else [n for n in names if n != "hour_ist"]


def _monthly_expiry(year: int, month: int, tz_ts: pd.Timestamp) -> pd.Timestamp:
    weekday = 3 if tz_ts < EXPIRY_SWITCH else 1          # Thursday, later Tuesday
    last = pd.Timestamp(year=year, month=month, day=1, tz="UTC") + pd.offsets.MonthEnd(0)
    return last - pd.Timedelta(days=(last.weekday() - weekday) % 7)


def calendar_features(ts: pd.Timestamp) -> dict:
    ist = ts + pd.Timedelta(hours=5, minutes=30)
    day = ts.normalize()
    expiry = _monthly_expiry(day.year, day.month, day)
    if day > expiry:
        nxt = day + pd.offsets.MonthBegin(1)
        expiry = _monthly_expiry(nxt.year, nxt.month, nxt)
    return {"dow": float(day.weekday()), "days_to_expiry": float(np.busday_count(day.date(), expiry.date())),
            "month_end": float(day.day >= 25), "hour_ist": float(ist.hour) if ts.hour or ts.minute else np.nan}


def structure_features(upto: pd.DataFrame, atr: float, year_bars: int) -> dict:
    row, prev = upto.iloc[-1], upto.iloc[-2] if len(upto) > 1 else None
    close, high, low = row["close"], row["high"], row["low"]
    span = high - low
    year = upto.iloc[-year_bars:]
    closes = upto["close"].iloc[-30:].to_numpy()
    moves = np.sign(np.diff(closes))
    streak = 0.0
    if len(moves):
        last = moves[-1]
        for m in moves[::-1]:
            if m != last or m == 0:
                break
            streak += last
    rets = upto["close"].pct_change()
    rv60 = rets.iloc[-60:].std()
    atr_series = upto["atr"] / upto["close"]
    return {
        "gap_atr": (row["open"] - prev["close"]) / atr if prev is not None and pd.notna(atr) else np.nan,
        "dist_hi_52w": close / year["high"].max() - 1 if len(year) >= 20 else np.nan,
        "dist_lo_52w": close / year["low"].min() - 1 if len(year) >= 20 else np.nan,
        "streak": streak,
        "close_loc": (close - low) / span if span > 0 else 0.5,
        "wick_ratio": ((high - max(close, row["open"])) - (min(close, row["open"]) - low)) / span if span > 0 else 0.0,
        "atr_pctile": float((atr_series.iloc[-year_bars:] <= atr_series.iloc[-1]).mean()) if len(upto) >= 60 else np.nan,
        "rv_ratio": rets.iloc[-10:].std() / rv60 if rv60 and pd.notna(rv60) else np.nan,
    }


def _ratio(a, b):
    return float(a / b - 1) if pd.notna(a) and pd.notna(b) and b else np.nan


def features_at(df: pd.DataFrame, t: int, window: int, ctx: dict | None = None) -> tuple[dict, patterns.Analysis]:
    """df must already have indicators.add_indicators applied. t is a positional index.
    ctx is this instrument's market context from context.build (optional)."""
    upto = df.iloc[: t + 1]
    row = upto.iloc[-1]
    close = row["close"]
    atr = row["atr"] if pd.notna(row["atr"]) and row["atr"] > 0 else np.nan
    analysis = patterns.analyze(upto.iloc[-window:])

    f = {
        "ret_1": _ratio(close, upto["close"].iloc[-2]) if len(upto) > 1 else np.nan,
        "ret_5": _ratio(close, upto["close"].iloc[-6]) if len(upto) > 5 else np.nan,
        "ret_20": _ratio(close, upto["close"].iloc[-21]) if len(upto) > 20 else np.nan,
        "ret_60": _ratio(close, upto["close"].iloc[-61]) if len(upto) > 60 else np.nan,
        "close_sma20": _ratio(close, row["sma20"]),
        "close_sma50": _ratio(close, row["sma50"]),
        "close_sma200": _ratio(close, row["sma200"]),
        "sma50_sma200": _ratio(row["sma50"], row["sma200"]),
        "ema20_ema50": _ratio(row["ema20"], row["ema50"]),
        "rsi": row["rsi"],
        "rsi_momentum_zone": float(55 <= row["rsi"] <= 70) if pd.notna(row["rsi"]) else np.nan,
        "macd_hist_atr": row["macd_hist"] / atr if pd.notna(atr) else np.nan,
        "macd_cross_recent": float(upto["macd_cross"].iloc[-3:].sum()),
        "golden_cross_recent": float(upto["golden_cross"].iloc[-5:].sum()),
        "bb_pct_b": row["bb_pct_b"],
        "bb_width": row["bb_width"],
        "bb_squeeze": float(row["bb_squeeze"]),
        "vol_ratio": row["vol_ratio"],
        "obv_slope": row["obv_slope"],
        "atr_pct": atr / close if pd.notna(atr) else np.nan,
        "pattern_score": float(sum(p["direction"] for p in analysis.patterns)),
    }
    f.update(context.features(ctx, upto.index[-1], f["ret_20"], f["ret_60"]))
    f.update(calendar_features(upto.index[-1]))
    f.update(structure_features(upto, atr, (ctx or {}).get("year_bars", 250)))
    for name in ALL_FEATURES:
        if name not in f:
            f[name] = analysis.features.get(name, np.nan)
    # Distances can be huge when no level is nearby; cap them so they don't dominate.
    for name in ("dist_support_atr", "dist_resistance_atr", "fib_dist_atr"):
        if pd.notna(f[name]):
            f[name] = float(min(f[name], 10.0))
    return {k: (float(v) if pd.notna(v) else np.nan) for k, v in f.items()}, analysis
