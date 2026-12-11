"""Market-context features: how the whole market and the stock's sector are doing.

A breakout in a rising market, or in a sector that is leading, follows through far more often
than the same pattern against the tide, so the model gets:
  - Nifty 50 trend and momentum (index vs its 50/200 averages, 5/20-bar returns, RSI)
  - relative strength: the stock's 20/60-bar return minus the index's
  - sector strength: the average 20-bar return of the stock's sector, and the stock vs that

Further groups (each tested on its own before use; see FEATURE_GROUPS in features.py):
  vix      India VIX level, 5-bar change and 1-year percentile
  breadth  share of the universe above its 50/200 averages, 5-bar advance-decline, 52-week
           highs minus lows
  global   previous US session (S&P 500, Nasdaq), USD/INR and Brent momentum
  htf      the stock's higher-timeframe trend (weekly for daily bars, daily for hourly bars)
  delivery NSE delivery % (markets/bhavcopy.py)

Every series is looked up "as of" the bar being scored (the latest value at or before it).
Series from another timeframe or market are indexed by when they become AVAILABLE (the end of
their period), not when their period starts, so no future data leaks into training.
Commodities get the sector features (their peer group) but not the Nifty or stock ones.
"""

import datetime
import logging

import numpy as np
import pandas as pd

from markets import bhavcopy, data, indicators
from markets.config import FEATURE_GROUPS_ON

log = logging.getLogger(__name__)
DELIVERY_START = datetime.date(2021, 1, 1)      # NSE delivery history kept from here

INDEX_TICKER = "^NSEI"
VIX_TICKER = "^INDIAVIX"
GLOBAL_TICKERS = {"^GSPC": "spx", "^IXIC": "ndx", "USDINR=X": "usdinr", "BZ=F": "brent"}
YEAR_BARS = {"hourly": 1750, "daily": 250, "weekly": 52}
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


def vix_features(frame: pd.DataFrame | None, year_bars: int) -> pd.DataFrame | None:
    """Same interval as the stocks, so a bar's VIX is final when the stock bar is."""
    if frame is None or len(frame) < 30:
        return None
    c = frame["close"]
    return pd.DataFrame({"vix": c, "vix_chg_5": c.pct_change(5),
                         "vix_pctile": c.rolling(year_bars, min_periods=min(60, year_bars // 2)).rank(pct=True)})


def breadth_features(frames: dict[str, pd.DataFrame], stocks: set[str], year_bars: int) -> pd.DataFrame | None:
    closes = {t: f["close"] for t, f in frames.items() if t in stocks and len(f) > 60}
    if len(closes) < 20:
        return None
    wide = pd.concat(closes, axis=1, sort=True).sort_index().ffill(limit=3)
    valid = wide.notna()
    n = valid.sum(axis=1).replace(0, np.nan)
    sma50, sma200 = wide.rolling(50, min_periods=50).mean(), wide.rolling(200, min_periods=200).mean()
    ret5 = wide.pct_change(5, fill_method=None)
    warm = min(60, year_bars // 2)
    hi, lo = wide.rolling(year_bars, min_periods=warm).max(), wide.rolling(year_bars, min_periods=warm).min()
    return pd.DataFrame({
        "breadth_50": (wide > sma50).sum(axis=1) / sma50.notna().sum(axis=1).replace(0, np.nan),
        "breadth_200": (wide > sma200).sum(axis=1) / sma200.notna().sum(axis=1).replace(0, np.nan),
        "adv_dec_5": ((ret5 > 0).sum(axis=1) - (ret5 < 0).sum(axis=1)) / n,
        "hi_lo_52w": ((wide >= hi).sum(axis=1) - (wide <= lo).sum(axis=1)) / n,
    })


def global_features(timeframe: str, update: bool) -> pd.DataFrame | None:
    """Previous-session overseas moves. A daily bar dated D is usable from D+1 00:00 UTC: the US
    session of D closes after the Indian session of D, so Indian bars of D never see it."""
    if timeframe not in ("daily", "hourly"):
        return None
    got = data.history("daily", list(GLOBAL_TICKERS), update=update)
    cols = {}
    for ticker, name in GLOBAL_TICKERS.items():
        f = got.get(ticker)
        if f is None or len(f) < 10:
            continue
        c = f["close"]
        c.index = c.index.normalize() + pd.Timedelta(days=1)
        c = c[~c.index.duplicated(keep="last")]
        if name in ("spx", "ndx"):
            cols[f"{name}_ret_1"] = c.pct_change()
        else:
            cols[f"{name}_ret_5"] = c.pct_change(5)
    return pd.DataFrame(cols).sort_index().ffill(limit=5) if cols else None


def htf_features(frame: pd.DataFrame, timeframe: str) -> pd.DataFrame | None:
    """The stock's own higher-timeframe trend, available only once each higher bar has closed."""
    if timeframe == "daily":
        rule, period = "W-MON", pd.Timedelta(days=7)
    elif timeframe == "hourly":
        rule, period = "1D", pd.Timedelta(days=1)
    else:
        return None
    h = frame["close"].resample(rule, label="left", closed="left").last().dropna()
    if len(h) < 30:
        return None
    out = pd.DataFrame({
        "htf_close_sma20": h / indicators.sma(h, 20) - 1,
        "htf_sma20_sma50": indicators.sma(h, 20) / indicators.sma(h, 50) - 1,
        "htf_rsi": indicators.rsi(h),
        "htf_ret_4": h.pct_change(4),
    })
    out.index = out.index + period
    return out


def build(timeframe: str, frames: dict[str, pd.DataFrame], instruments, update: bool = True) -> dict[str, dict]:
    """Per-ticker context dict: index, sector, vix, breadth, global, htf, delivery, year_bars."""
    year_bars = YEAR_BARS[timeframe]
    index_frame = data.history(timeframe, [INDEX_TICKER], update=update).get(INDEX_TICKER)
    idx = index_features(index_frame)
    vix = vix_features(data.history(timeframe, [VIX_TICKER], update=update).get(VIX_TICKER), year_bars)
    stocks = {i.yahoo_ticker for i in instruments if i.asset_type == "stock"}
    breadth = breadth_features(frames, stocks, year_bars)
    glob = global_features(timeframe, update)
    deliveries = None
    if timeframe in ("daily", "weekly") and "delivery" in FEATURE_GROUPS_ON.get(timeframe, ()):
        if update:
            try:
                bhavcopy.refresh(DELIVERY_START)
            except Exception:  # keep scanning on the cached history if NSE is unreachable
                log.warning("NSE delivery refresh failed", exc_info=True)
        deliveries = bhavcopy.load()
    sectors = {i.yahoo_ticker: i.sector for i in instruments}
    sector_series = sector_returns(frames, sectors)
    out = {}
    for i in instruments:
        stock = i.asset_type == "stock"
        frame = frames.get(i.yahoo_ticker)
        out[i.yahoo_ticker] = {
            "index": idx if stock else None,
            "sector": sector_series.get(i.sector),
            "vix": vix if stock else None,
            "breadth": breadth if stock else None,
            "global": glob,
            "htf": htf_features(frame, timeframe) if frame is not None else None,
            "delivery": bhavcopy.delivery_features(deliveries, i.symbol, timeframe) if stock else None,
            "year_bars": year_bars,
        }
    return out


def _asof(obj, ts):
    """Latest row/value at or before ts. (DataFrame.asof would skip rows with any NaN.)"""
    if obj is None or len(obj) == 0:
        return None
    pos = obj.index.searchsorted(ts, side="right") - 1
    return obj.iloc[pos] if pos >= 0 else None


GROUP_SOURCES = {"vix": ("vix", "vix_chg_5", "vix_pctile"),
                 "breadth": ("breadth_50", "breadth_200", "adv_dec_5", "hi_lo_52w"),
                 "global": ("spx_ret_1", "ndx_ret_1", "usdinr_ret_5", "brent_ret_5"),
                 "htf": ("htf_close_sma20", "htf_sma20_sma50", "htf_rsi", "htf_ret_4"),
                 "delivery": ("deliv_pct", "deliv_ratio_20", "deliv_vol_surge")}
GROUP_FEATURES = [name for names in GROUP_SOURCES.values() for name in names]


def features(ctx: dict | None, ts, stock_ret_20: float, stock_ret_60: float) -> dict:
    out = {name: np.nan for name in (*CONTEXT_FEATURES, *GROUP_FEATURES)}
    if not ctx:
        return out
    for source, names in GROUP_SOURCES.items():
        row = _asof(ctx.get(source), ts)
        if row is not None:
            for name in names:
                if name in row.index:
                    out[name] = row[name]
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
