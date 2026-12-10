"""Price history from Yahoo Finance, cached as Parquet so each refresh only fetches new bars.

Columns are always: open, high, low, close, volume, indexed by a UTC timestamp, oldest first.
Commodity stand-ins are converted from USD per exchange unit to INR per MCX unit here, so
everything downstream sees INR prices.
"""

import logging
import time

import pandas as pd
import yfinance as yf

from markets.config import CACHE_DIR, COMMODITY_UNIT, TIMEFRAMES, USDINR_TICKER

log = logging.getLogger(__name__)
COLUMNS = ["open", "high", "low", "close", "volume"]
CHUNK = 50


def _cache_path(timeframe: str, ticker: str):
    safe = ticker.replace("=", "_").replace("^", "_").replace("/", "_")
    return CACHE_DIR / timeframe / f"{safe}.parquet"


def load_cached(timeframe: str, ticker: str) -> pd.DataFrame | None:
    path = _cache_path(timeframe, ticker)
    return pd.read_parquet(path) if path.exists() else None


def _normalize(frame: pd.DataFrame) -> pd.DataFrame:
    frame = frame.rename(columns=str.lower)[COLUMNS].dropna(subset=["open", "high", "low", "close"])
    idx = pd.DatetimeIndex(frame.index)
    frame.index = idx.tz_localize("UTC") if idx.tz is None else idx.tz_convert("UTC")
    frame["volume"] = frame["volume"].fillna(0)
    return frame[~frame.index.duplicated(keep="last")].sort_index()


def _download(tickers: list[str], timeframe: str, period: str) -> dict[str, pd.DataFrame]:
    cfg = TIMEFRAMES[timeframe]
    for attempt in range(3):
        try:
            raw = yf.download(
                tickers, period=period, interval=cfg["interval"], group_by="ticker",
                auto_adjust=True, progress=False, threads=True,
            )
            break
        except Exception as exc:
            log.warning("Yahoo download failed (attempt %d): %s", attempt + 1, exc)
            time.sleep(5 * (attempt + 1))
    else:
        return {}
    out = {}
    for t in tickers:
        try:
            frame = raw[t] if isinstance(raw.columns, pd.MultiIndex) else raw
            frame = _normalize(frame)
        except (KeyError, ValueError):
            continue
        if len(frame):
            out[t] = frame
    return out


def _incremental_period(timeframe: str, cached: pd.DataFrame | None) -> str:
    if cached is None or cached.empty:
        return TIMEFRAMES[timeframe]["period"]
    age_days = (pd.Timestamp.now(tz="UTC") - cached.index[-1]).days
    if timeframe == "weekly":
        return "3mo" if age_days < 60 else TIMEFRAMES[timeframe]["period"]
    if age_days < 5:
        return "5d"
    if age_days < 25:
        return "1mo"
    return TIMEFRAMES[timeframe]["period"]


def refresh(timeframe: str, tickers: list[str]) -> dict[str, pd.DataFrame]:
    """Updates the cache for these tickers and returns the full cached history for each."""
    (CACHE_DIR / timeframe).mkdir(parents=True, exist_ok=True)
    cached = {t: load_cached(timeframe, t) for t in tickers}
    # Group tickers by how much history they still need, so fresh caches only pull a few days.
    by_period: dict[str, list[str]] = {}
    for t in tickers:
        by_period.setdefault(_incremental_period(timeframe, cached[t]), []).append(t)

    result = {}
    for period, group in by_period.items():
        for i in range(0, len(group), CHUNK):
            chunk = group[i:i + CHUNK]
            fresh = _download(chunk, timeframe, period)
            for t in chunk:
                old, new = cached.get(t), fresh.get(t)
                if new is None:
                    if old is not None:
                        result[t] = old
                    continue
                merged = new if old is None else pd.concat([old, new])
                merged = merged[~merged.index.duplicated(keep="last")].sort_index()
                merged.to_parquet(_cache_path(timeframe, t))
                result[t] = merged
    return result


def to_inr(frames: dict[str, pd.DataFrame], update: bool = True) -> dict[str, pd.DataFrame]:
    """Converts commodity stand-ins (USD per oz/lb/bbl) to INR per MCX unit."""
    commodity = [t for t in frames if t in COMMODITY_UNIT]
    if not commodity:
        return frames
    fx = refresh("daily", [USDINR_TICKER]).get(USDINR_TICKER) if update else load_cached("daily", USDINR_TICKER)
    if fx is None or fx.empty:
        log.warning("USD/INR unavailable; commodity prices skipped")
        return {t: f for t, f in frames.items() if t not in COMMODITY_UNIT}
    out = dict(frames)
    for t in commodity:
        frame = frames[t].copy()
        # Latest USD/INR close at or before each bar (earliest rate for bars before the FX history).
        rate = fx["close"].reindex(frame.index.union(fx.index)).ffill().bfill().reindex(frame.index)
        factor = rate.to_numpy() * COMMODITY_UNIT[t]
        for col in ("open", "high", "low", "close"):
            frame[col] = frame[col].to_numpy() * factor
        out[t] = frame
    return out


def history(timeframe: str, tickers: list[str], update: bool = True) -> dict[str, pd.DataFrame]:
    frames = refresh(timeframe, tickers) if update else {
        t: f for t in tickers if (f := load_cached(timeframe, t)) is not None
    }
    return to_inr(frames, update)
