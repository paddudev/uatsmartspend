"""Rule-based price-structure detection on the most recent window of bars.

`analyze(df)` looks only at the rows it is given, and a swing point is only recognised once
`order` later bars confirm it, so calling it on history[:t] never uses data after t. That keeps
the ML training features free of look-ahead.

Each call returns numeric features (fed to the model), the named patterns found (shown as
reasons on the cards), and the price levels used for the chart overlays.
"""

from dataclasses import dataclass, field

import numpy as np
import pandas as pd
from scipy.signal import argrelextrema

SWING_ORDER = 3          # bars on each side that must be lower/higher to call a swing point
LEVEL_TOLERANCE = 0.6    # swing levels within this many ATRs are merged into one S/R level
FIB_RATIOS = (0.382, 0.5, 0.618)


@dataclass
class Analysis:
    features: dict = field(default_factory=dict)
    patterns: list = field(default_factory=list)   # [{"name": ..., "direction": +1/-1}]
    levels: dict = field(default_factory=dict)     # support/resistance/fib/channel for charts

    def add(self, name: str, direction: int):
        self.patterns.append({"name": name, "direction": direction})


def swing_points(df: pd.DataFrame, order: int = SWING_ORDER):
    highs = df["high"].to_numpy()
    lows = df["low"].to_numpy()
    hi_idx = argrelextrema(highs, np.greater_equal, order=order)[0]
    lo_idx = argrelextrema(lows, np.less_equal, order=order)[0]
    # argrelextrema cannot confirm the last `order` bars; drop anything it reports there.
    n = len(df)
    hi_idx = hi_idx[(hi_idx >= order) & (hi_idx < n - order)]
    lo_idx = lo_idx[(lo_idx >= order) & (lo_idx < n - order)]
    return hi_idx, lo_idx


def cluster_levels(prices: np.ndarray, tolerance: float) -> list[tuple[float, int]]:
    """Merges nearby prices into (level, touches), strongest first."""
    if len(prices) == 0 or tolerance <= 0:
        return []
    levels: list[list[float]] = []
    for p in np.sort(prices):
        if levels and p - levels[-1][-1] <= tolerance:
            levels[-1].append(p)
        else:
            levels.append([p])
    return sorted(((float(np.mean(g)), len(g)) for g in levels), key=lambda x: -x[1])


def analyze(df: pd.DataFrame) -> Analysis:
    """df: indicator-enriched OHLCV window (see indicators.add_indicators), oldest first."""
    a = Analysis()
    if len(df) < 30:
        return a
    last = df.iloc[-1]
    close = float(last["close"])
    atr = float(last["atr"]) if pd.notna(last.get("atr")) and last["atr"] > 0 else close * 0.02
    hi_idx, lo_idx = swing_points(df)
    highs, lows = df["high"].to_numpy(), df["low"].to_numpy()

    _support_resistance(a, df, hi_idx, lo_idx, close, atr)
    _channel(a, df, hi_idx, lo_idx, close)
    _fibonacci(a, df, close, atr)
    _chart_patterns(a, df, hi_idx, lo_idx, highs, lows, close, atr)
    _candlesticks(a, df, atr)
    _indicator_signals(a, df)
    return a


def _support_resistance(a, df, hi_idx, lo_idx, close, atr):
    # Levels from everything except the last 2 bars, so a fresh breakout is measured against
    # the level as it stood before the breakout.
    pivots = np.concatenate([df["high"].to_numpy()[hi_idx[hi_idx < len(df) - 2]],
                             df["low"].to_numpy()[lo_idx[lo_idx < len(df) - 2]]])
    levels = cluster_levels(pivots, LEVEL_TOLERANCE * atr)
    supports = sorted((lv for lv in levels if lv[0] < close), key=lambda x: -x[0])
    resistances = sorted((lv for lv in levels if lv[0] > close), key=lambda x: x[0])
    support = supports[0] if supports else (float(df["low"].min()), 1)
    resistance = resistances[0] if resistances else (float(df["high"].max()), 1)

    a.features["dist_support_atr"] = (close - support[0]) / atr
    a.features["dist_resistance_atr"] = (resistance[0] - close) / atr
    a.features["support_touches"] = support[1]
    a.features["resistance_touches"] = resistance[1]
    a.levels["support"] = [round(lv, 2) for lv, _ in supports[:3]]
    a.levels["resistance"] = [round(lv, 2) for lv, _ in resistances[:3]]

    prev_close = float(df["close"].iloc[-2])
    vol_ratio = float(df["vol_ratio"].iloc[-1]) if pd.notna(df["vol_ratio"].iloc[-1]) else 0.0
    a.features["vol_ratio"] = vol_ratio
    breakout = 0
    for level, touches in levels:
        if touches >= 2 and prev_close <= level < close and vol_ratio >= 1.5:
            breakout = 1
            a.add(f"Breakout above {level:,.2f} on {vol_ratio:.1f}x volume", +1)
            break
        if touches >= 2 and prev_close >= level > close and vol_ratio >= 1.5:
            breakout = -1
            a.add(f"Breakdown below {level:,.2f} on {vol_ratio:.1f}x volume", -1)
            break
    a.features["breakout"] = breakout


def _fit_line(idx: np.ndarray, values: np.ndarray):
    if len(idx) < 2:
        return None
    slope, intercept = np.polyfit(idx, values, 1)
    return float(slope), float(intercept)


def _channel(a, df, hi_idx, lo_idx, close):
    n = len(df)
    upper = _fit_line(hi_idx[-4:], df["high"].to_numpy()[hi_idx[-4:]])
    lower = _fit_line(lo_idx[-4:], df["low"].to_numpy()[lo_idx[-4:]])
    a.features["channel_slope"] = 0.0
    a.features["channel_pos"] = 0.5
    if not upper or not lower:
        return
    up_now = upper[0] * (n - 1) + upper[1]
    lo_now = lower[0] * (n - 1) + lower[1]
    # Slope as % of price per bar, averaged over both lines.
    slope_pct = (upper[0] + lower[0]) / 2 / close * 100
    a.features["channel_slope"] = slope_pct
    if up_now > lo_now:
        a.features["channel_pos"] = float(np.clip((close - lo_now) / (up_now - lo_now), -0.5, 1.5))
    a.levels["channel"] = {
        "upper": [round(upper[1], 2), round(up_now, 2)],
        "lower": [round(lower[1], 2), round(lo_now, 2)],
    }
    if upper[0] > 0 and lower[0] > 0:
        a.add("Rising channel (higher highs and higher lows)", +1)
        if a.features["channel_pos"] < 0.25:
            a.add("Price near the lower trend line of an uptrend", +1)
    elif upper[0] < 0 and lower[0] < 0:
        a.add("Falling channel (lower highs and lower lows)", -1)
        if a.features["channel_pos"] > 0.75:
            a.add("Price near the upper trend line of a downtrend", -1)


def _fibonacci(a, df, close, atr):
    hi_pos = int(df["high"].to_numpy().argmax())
    lo_pos = int(df["low"].to_numpy().argmin())
    high, low = float(df["high"].iloc[hi_pos]), float(df["low"].iloc[lo_pos])
    a.features["fib_dist_atr"] = 99.0
    a.features["fib_trend"] = 0
    if high <= low:
        return
    uptrend = lo_pos < hi_pos   # the move went low -> high, so pullbacks retrace down from the high
    span = high - low
    levels = {r: (high - r * span) if uptrend else (low + r * span) for r in FIB_RATIOS}
    nearest_ratio, nearest = min(levels.items(), key=lambda kv: abs(close - kv[1]))
    a.features["fib_dist_atr"] = abs(close - nearest) / atr
    a.features["fib_trend"] = 1 if uptrend else -1
    a.levels["fibonacci"] = {f"{r * 100:.1f}%": round(v, 2) for r, v in levels.items()}
    if a.features["fib_dist_atr"] <= 0.5:
        word = "pullback in an uptrend" if uptrend else "bounce in a downtrend"
        a.add(f"At the {nearest_ratio * 100:.1f}% Fibonacci level ({word})", 1 if uptrend else -1)


def _chart_patterns(a, df, hi_idx, lo_idx, highs, lows, close, atr):
    flags = {"double_bottom": 0, "double_top": 0, "head_shoulders": 0, "asc_triangle": 0, "flag": 0, "cup_handle": 0}

    # Double bottom / top: two similar swing lows (highs) with a swing between; confirmed on a
    # close through the neckline.
    if len(lo_idx) >= 2:
        l1, l2 = lo_idx[-2], lo_idx[-1]
        between = hi_idx[(hi_idx > l1) & (hi_idx < l2)]
        if len(between) and abs(lows[l1] - lows[l2]) <= 0.5 * atr:
            neckline = highs[between].max()
            if close > neckline:
                flags["double_bottom"] = 1
                a.add(f"Double bottom confirmed above neckline {neckline:,.2f}", +1)
    if len(hi_idx) >= 2:
        h1, h2 = hi_idx[-2], hi_idx[-1]
        between = lo_idx[(lo_idx > h1) & (lo_idx < h2)]
        if len(between) and abs(highs[h1] - highs[h2]) <= 0.5 * atr:
            neckline = lows[between].min()
            if close < neckline:
                flags["double_top"] = -1
                a.add(f"Double top confirmed below neckline {neckline:,.2f}", -1)

    # Head and shoulders (bearish) and inverse (bullish): middle extreme beyond two similar shoulders.
    if len(hi_idx) >= 3:
        s1, hd, s2 = hi_idx[-3:]
        if highs[hd] > max(highs[s1], highs[s2]) + 0.5 * atr and abs(highs[s1] - highs[s2]) <= atr:
            neck = lows[(lo_idx[(lo_idx > s1) & (lo_idx < s2)])]
            if len(neck) and close < neck.min():
                flags["head_shoulders"] = -1
                a.add("Head-and-shoulders top broke its neckline", -1)
    if len(lo_idx) >= 3 and flags["head_shoulders"] == 0:
        s1, hd, s2 = lo_idx[-3:]
        if lows[hd] < min(lows[s1], lows[s2]) - 0.5 * atr and abs(lows[s1] - lows[s2]) <= atr:
            neck = highs[(hi_idx[(hi_idx > s1) & (hi_idx < s2)])]
            if len(neck) and close > neck.max():
                flags["head_shoulders"] = 1
                a.add("Inverse head-and-shoulders broke its neckline", +1)

    # Ascending triangle: flat swing highs, rising swing lows.
    if len(hi_idx) >= 2 and len(lo_idx) >= 2:
        top = highs[hi_idx[-3:]]
        rising = np.all(np.diff(lows[lo_idx[-3:]]) > 0)
        if top.max() - top.min() <= 0.6 * atr and rising:
            flags["asc_triangle"] = 1
            a.add(f"Ascending triangle under {top.mean():,.2f}", +1)

    # Flag: a sharp pole over 10 bars, then a tight 8-bar consolidation against it.
    if len(df) >= 25:
        c = df["close"].to_numpy()
        pole = c[-9] - c[-19]
        consolidation_range = highs[-8:].max() - lows[-8:].min()
        drift = c[-1] - c[-9]
        if abs(pole) >= 4 * atr and consolidation_range <= 0.5 * abs(pole) and np.sign(drift) != np.sign(pole):
            flags["flag"] = int(np.sign(pole))
            a.add("Bull flag after a strong rally" if pole > 0 else "Bear flag after a sharp fall", int(np.sign(pole)))

    # Cup and handle: rounded 12-35% dip that recovers to the old high, then a shallow handle.
    if len(df) >= 60:
        w = df.iloc[-60:]
        left_high = float(w["high"].iloc[:15].max())
        cup_low = float(w["low"].iloc[10:50].min())
        right_high = float(w["high"].iloc[40:55].max())
        handle_low = float(w["low"].iloc[-8:].min())
        depth = (left_high - cup_low) / left_high if left_high else 0
        if 0.12 <= depth <= 0.35 and right_high >= left_high * 0.95:
            handle_depth = (right_high - handle_low) / (left_high - cup_low)
            if 0 < handle_depth <= 0.5 and close >= handle_low:
                flags["cup_handle"] = 1
                a.add("Cup-and-handle forming near the prior high", +1)

    a.features.update({f"pat_{k}": v for k, v in flags.items()})


def _candlesticks(a, df, atr):
    o, h, l, c = (df[col].to_numpy()[-3:] for col in ("open", "high", "low", "close"))
    body = np.abs(c - o)
    rng = np.maximum(h - l, 1e-9)
    upper_wick = h - np.maximum(o, c)
    lower_wick = np.minimum(o, c) - l
    near_support = a.features.get("dist_support_atr", 99) <= 1.0
    near_resistance = a.features.get("dist_resistance_atr", 99) <= 1.0
    candle = 0

    if body[-1] <= 0.1 * rng[-1]:
        a.add("Doji (indecision)" + (" at support" if near_support else " at resistance" if near_resistance else ""), 0)
    if lower_wick[-1] >= 2 * body[-1] and upper_wick[-1] <= 0.3 * rng[-1] and body[-1] > 0:
        if near_support:
            candle = 1
            a.add("Hammer at support", +1)
    if c[-2] < o[-2] and c[-1] > o[-1] and c[-1] >= o[-2] and o[-1] <= c[-2]:
        candle = 1
        a.add("Bullish engulfing candle" + (" at support" if near_support else ""), +1)
    if c[-2] > o[-2] and c[-1] < o[-1] and c[-1] <= o[-2] and o[-1] >= c[-2]:
        candle = -1
        a.add("Bearish engulfing candle" + (" at resistance" if near_resistance else ""), -1)
    # Morning / evening star: big candle, small-bodied middle, strong reversal candle.
    if body[0] >= 0.6 * rng[0] and body[1] <= 0.3 * rng[1]:
        mid0 = (o[0] + c[0]) / 2
        if c[0] < o[0] and c[2] > o[2] and c[2] > mid0:
            candle = 1
            a.add("Morning star reversal", +1)
        elif c[0] > o[0] and c[2] < o[2] and c[2] < mid0:
            candle = -1
            a.add("Evening star reversal", -1)
    a.features["candle_signal"] = candle
    a.features["candle_at_level"] = int(candle != 0 and (near_support or near_resistance))


def _indicator_signals(a, df):
    """Human-readable reasons for the moving-average, RSI, MACD, Bollinger and OBV readings."""
    last = df.iloc[-1]
    close = last["close"]
    if pd.notna(last.get("sma200")):
        if close > last["sma50"] > last["sma200"]:
            a.add("Price above the 50 and 200 DMA (uptrend)", +1)
        elif close < last["sma50"] < last["sma200"]:
            a.add("Price below the 50 and 200 DMA (downtrend)", -1)
    recent_cross = df["golden_cross"].iloc[-5:]
    if (recent_cross == 1).any():
        a.add("Golden cross: 50 DMA crossed above 200 DMA", +1)
    elif (recent_cross == -1).any():
        a.add("Death cross: 50 DMA crossed below 200 DMA", -1)

    r = last.get("rsi")
    if pd.notna(r):
        if r > 70:
            a.add(f"RSI {r:.0f}: overbought", -1)
        elif r >= 55:
            a.add(f"RSI {r:.0f}: in the 55-70 momentum zone", +1)
        elif r < 30:
            a.add(f"RSI {r:.0f}: oversold", +1)
    macd_cross = df["macd_cross"].iloc[-3:]
    if (macd_cross == 1).any():
        a.add("MACD crossed above its signal line", +1)
    elif (macd_cross == -1).any():
        a.add("MACD crossed below its signal line", -1)

    if df["bb_squeeze"].iloc[-6:-1].any() and pd.notna(last.get("bb_upper")):
        if close > last["bb_upper"]:
            a.add("Bollinger squeeze released upward", +1)
        elif close < last["bb_lower"]:
            a.add("Bollinger squeeze released downward", -1)
    elif pd.notna(last.get("bb_upper")) and close > last["bb_upper"]:
        a.add("Close above the upper Bollinger band (strength)", +1)

    obv_slope = last.get("obv_slope")
    if pd.notna(obv_slope):
        if obv_slope > 0.05:
            a.add("OBV rising: buying volume building up", +1)
        elif obv_slope < -0.05:
            a.add("OBV falling: selling volume building up", -1)
