"""Technical indicators computed with pandas only (no TA-Lib dependency).

Every function takes an OHLCV DataFrame with columns open, high, low, close, volume
(indexed by timestamp, oldest first) and returns Series aligned to that index.
"""

import numpy as np
import pandas as pd


def sma(series: pd.Series, window: int) -> pd.Series:
    return series.rolling(window, min_periods=window).mean()


def ema(series: pd.Series, span: int) -> pd.Series:
    return series.ewm(span=span, adjust=False, min_periods=span).mean()


def rsi(close: pd.Series, period: int = 14) -> pd.Series:
    """Wilder's RSI (0-100)."""
    delta = close.diff()
    gain = delta.clip(lower=0)
    loss = -delta.clip(upper=0)
    avg_gain = gain.ewm(alpha=1 / period, adjust=False, min_periods=period).mean()
    avg_loss = loss.ewm(alpha=1 / period, adjust=False, min_periods=period).mean()
    rs = avg_gain / avg_loss.replace(0, np.nan)
    out = 100 - 100 / (1 + rs)
    # No losses at all in the window means maximum strength.
    return out.where(avg_loss != 0, 100.0).where(avg_gain.notna())


def macd(close: pd.Series, fast: int = 12, slow: int = 26, signal: int = 9) -> pd.DataFrame:
    line = ema(close, fast) - ema(close, slow)
    sig = line.ewm(span=signal, adjust=False, min_periods=signal).mean()
    return pd.DataFrame({"macd": line, "macd_signal": sig, "macd_hist": line - sig})


def bollinger(close: pd.Series, window: int = 20, num_std: float = 2.0) -> pd.DataFrame:
    mid = sma(close, window)
    std = close.rolling(window, min_periods=window).std(ddof=0)
    upper, lower = mid + num_std * std, mid - num_std * std
    width = (upper - lower) / mid
    return pd.DataFrame({
        "bb_mid": mid,
        "bb_upper": upper,
        "bb_lower": lower,
        "bb_pct_b": (close - lower) / (upper - lower),
        "bb_width": width,
    })


def obv(close: pd.Series, volume: pd.Series) -> pd.Series:
    direction = np.sign(close.diff()).fillna(0)
    return (direction * volume).cumsum()


def atr(df: pd.DataFrame, period: int = 14) -> pd.Series:
    prev_close = df["close"].shift()
    tr = pd.concat([
        df["high"] - df["low"],
        (df["high"] - prev_close).abs(),
        (df["low"] - prev_close).abs(),
    ], axis=1).max(axis=1)
    return tr.ewm(alpha=1 / period, adjust=False, min_periods=period).mean()


def slope(series: pd.Series, window: int) -> pd.Series:
    """Least-squares slope over a rolling window, per bar."""
    x = np.arange(window)
    x = x - x.mean()
    denom = (x ** 2).sum()
    return series.rolling(window, min_periods=window).apply(lambda y: float((x * (y - y.mean())).sum() / denom), raw=True)


def add_indicators(df: pd.DataFrame) -> pd.DataFrame:
    """Returns a copy of df with every indicator column the scanner and model use."""
    out = df.copy()
    c = out["close"]
    out["sma20"], out["sma50"], out["sma200"] = sma(c, 20), sma(c, 50), sma(c, 200)
    out["ema20"], out["ema50"] = ema(c, 20), ema(c, 50)
    out["rsi"] = rsi(c)
    out = out.join(macd(c)).join(bollinger(c))
    out["atr"] = atr(out)
    out["obv"] = obv(c, out["volume"])
    out["vol_avg20"] = sma(out["volume"], 20)
    out["vol_ratio"] = out["volume"] / out["vol_avg20"].replace(0, np.nan)

    # Crossovers: +1 on the bar a bullish cross happens, -1 on a bearish one.
    out["golden_cross"] = _cross(out["sma50"], out["sma200"])
    out["macd_cross"] = _cross(out["macd"], out["macd_signal"])
    # A squeeze is the narrowest band width of the last 120 bars (or fewer when history is short).
    out["bb_squeeze"] = (out["bb_width"] <= out["bb_width"].rolling(120, min_periods=40).quantile(0.1)).astype(int)
    out["obv_slope"] = slope(out["obv"], 10) / out["vol_avg20"].replace(0, np.nan)
    return out


def _cross(a: pd.Series, b: pd.Series) -> pd.Series:
    above = (a > b).astype(int)
    prev = above.shift()
    cross = pd.Series(0, index=a.index)
    cross[(above == 1) & (prev == 0)] = 1
    cross[(above == 0) & (prev == 1)] = -1
    return cross.where(a.notna() & b.notna(), 0)
