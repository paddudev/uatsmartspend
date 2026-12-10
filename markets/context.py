"""Market-context features: how the whole market and the stock's sector are doing.

A breakout in a rising market, or in a sector that is leading, follows through far more often
than the same pattern against the tide, so the model gets:
  - Nifty 50 trend and momentum (index vs its 50/200 averages, 5/20-bar returns, RSI)
  - relative strength: the stock's 20/60-bar return minus the index's
  - sector strength: the average 20-bar return of the stock's sector, and the stock vs that

Every series is looked up "as of" the bar being scored (the latest value at or before it),
so no future data leaks into training. Commodities get the sector features (their peer group)
but not the Nifty ones.
"""

import numpy as np
import pandas as pd

from markets import data, indicators

INDEX_TICKER = "^NSEI"
CONTEXT_FEATURES = ["mkt_trend50", "mkt_trend200", "mkt_ret_5", "mkt_ret_20", "mkt_rsi",
                    "rs_20", "rs_60", "sector_ret_20", "rs_sector_20"]


def index_features(frame: pd.DataFrame | None) -> pd.DataFrame | None:
    if frame is None or len(frame) < 60:
        return None
    c = frame["close"]
    return pd.DataFrame({
        "mkt_trend50": c / indicators.sma(c, 50) - 1,
        "mkt_trend200": c / indicators.sma(c, 200) - 1,
        "mkt_ret_5": c.pct_change(5),
        "mkt_ret_20": c.pct_change(20),
        "mkt_ret_60": c.pct_change(60),
        "mkt_rsi": indicators.rsi(c),
    })


def sector_returns(frames: dict[str, pd.DataFrame], sectors: dict[str, str]) -> dict[str, pd.Series]:
    """Average 20-bar return per sector at every timestamp any member traded."""
    by_sector: dict[str, list[pd.Series]] = {}
    for ticker, frame in frames.items():
        sector = sectors.get(ticker)
        if sector and len(frame) > 20:
            by_sector.setdefault(sector, []).append(frame["close"].pct_change(20).rename(ticker))
    out = {}
    for sector, series in by_sector.items():
        if len(series) >= 2:
            out[sector] = pd.concat(series, axis=1, sort=True).sort_index().ffill(limit=3).mean(axis=1, skipna=True)
    return out


def build(timeframe: str, frames: dict[str, pd.DataFrame], instruments, update: bool = True) -> dict[str, dict]:
    """Per-ticker context: {"index": DataFrame | None, "sector": Series | None}."""
    index_frame = data.history(timeframe, [INDEX_TICKER], update=update).get(INDEX_TICKER)
    idx = index_features(index_frame)
    sectors = {i.yahoo_ticker: i.sector for i in instruments}
    sector_series = sector_returns(frames, sectors)
    return {
        i.yahoo_ticker: {
            "index": idx if i.asset_type == "stock" else None,
            "sector": sector_series.get(i.sector),
        }
        for i in instruments
    }


def _asof(obj, ts):
    """Latest row/value at or before ts. (DataFrame.asof would skip rows with any NaN.)"""
    if obj is None or len(obj) == 0:
        return None
    pos = obj.index.searchsorted(ts, side="right") - 1
    return obj.iloc[pos] if pos >= 0 else None


def features(ctx: dict | None, ts, stock_ret_20: float, stock_ret_60: float) -> dict:
    out = {name: np.nan for name in CONTEXT_FEATURES}
    if not ctx:
        return out
    row = _asof(ctx.get("index"), ts)
    if row is not None:
        for name in ("mkt_trend50", "mkt_trend200", "mkt_ret_5", "mkt_ret_20", "mkt_rsi"):
            out[name] = row[name]
        out["rs_20"] = stock_ret_20 - row["mkt_ret_20"]
        out["rs_60"] = stock_ret_60 - row["mkt_ret_60"]
    sector_ret = _asof(ctx.get("sector"), ts)
    if sector_ret is not None:
        out["sector_ret_20"] = sector_ret
        out["rs_sector_20"] = stock_ret_20 - sector_ret
    return {k: (float(v) if v is not None and pd.notna(v) else np.nan) for k, v in out.items()}
