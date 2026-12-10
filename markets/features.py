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
# Everything features_at computes; a model uses a subset (see feature_names).
ALL_FEATURES = [*FEATURE_NAMES, "ret_60", *context.CONTEXT_FEATURES]


def feature_names(timeframe: str) -> list[str]:
    """Market-context features are only used where walk-forward testing showed they help."""
    from markets.config import CONTEXT_TIMEFRAMES
    return ALL_FEATURES if timeframe in CONTEXT_TIMEFRAMES else FEATURE_NAMES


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
    for name in ALL_FEATURES:
        if name not in f:
            f[name] = analysis.features.get(name, np.nan)
    # Distances can be huge when no level is nearby; cap them so they don't dominate.
    for name in ("dist_support_atr", "dist_resistance_atr", "fib_dist_atr"):
        if pd.notna(f[name]):
            f[name] = float(min(f[name], 10.0))
    return {k: (float(v) if pd.notna(v) else np.nan) for k, v in f.items()}, analysis
