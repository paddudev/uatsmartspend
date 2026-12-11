"""NSE daily delivery data (security-wise bhavcopy), cached as one compact Parquet file.

NSE publishes `sec_bhavdata_full_DDMMYYYY.csv` each evening with every EQ stock's traded and
delivered quantity. Delivery % (the share of traded shares actually taken into demat, rather
than squared off intraday) is a common read on genuine buying or selling.

The file for day D appears in the evening, after the 16:15 daily scan, so features use it from
day D+1 onwards (see `delivery_features`), identically in training and in live scans.
"""

import datetime
import io
import logging
import time

import pandas as pd
import requests

from markets.config import CACHE_DIR, HTTP_HEADERS

log = logging.getLogger(__name__)
URL = "https://nsearchives.nseindia.com/products/content/sec_bhavdata_full_{:%d%m%Y}.csv"
CACHE = CACHE_DIR / "bhavcopy_delivery.parquet"
MISSING = CACHE_DIR / "bhavcopy_missing.txt"      # dates NSE has no file for (holidays)
PAUSE = 0.3


def _fetch(day: datetime.date, session: requests.Session) -> pd.DataFrame | None:
    """One day's EQ delivery rows, or None if NSE has no file (holiday) or the fetch failed."""
    for attempt in range(3):
        try:
            r = session.get(URL.format(day), headers=HTTP_HEADERS, timeout=30)
        except requests.RequestException:
            time.sleep(2 * (attempt + 1))
            continue
        if r.status_code == 404:
            return pd.DataFrame()
        if not r.ok:
            time.sleep(2 * (attempt + 1))
            continue
        if not r.text.lstrip().startswith("SYMBOL"):
            return None        # an error page served with status 200: retry on the next refresh
        try:
            df = pd.read_csv(io.StringIO(r.text))
            df.columns = [c.strip() for c in df.columns]
            df = df[df["SERIES"].astype(str).str.strip() == "EQ"]
        except (pd.errors.ParserError, KeyError):
            return None
        out = pd.DataFrame({
            "symbol": df["SYMBOL"].astype(str).str.strip(),
            "date": pd.Timestamp(day),
            "volume": pd.to_numeric(df["TTL_TRD_QNTY"], errors="coerce"),
            "deliv_qty": pd.to_numeric(df["DELIV_QTY"].astype(str).str.strip(), errors="coerce"),
            "deliv_per": pd.to_numeric(df["DELIV_PER"].astype(str).str.strip(), errors="coerce"),
        })
        return out.dropna(subset=["volume"])
    return None


def refresh(start: datetime.date, end: datetime.date | None = None) -> pd.DataFrame:
    """Downloads any weekday between start and end that isn't cached yet; returns the full cache."""
    end = end or datetime.date.today()
    cached = pd.read_parquet(CACHE) if CACHE.exists() else pd.DataFrame(columns=["symbol", "date", "volume", "deliv_qty", "deliv_per"])
    have = set(pd.to_datetime(cached["date"]).dt.date) if len(cached) else set()
    missing = set(MISSING.read_text().split()) if MISSING.exists() else set()
    todo = [d.date() for d in pd.bdate_range(start, end) if d.date() not in have and d.strftime("%Y-%m-%d") not in missing]
    if not todo:
        return cached
    log.info("Downloading %d NSE bhavcopy files", len(todo))
    session, parts, holidays = requests.Session(), [], []
    for i, day in enumerate(todo):
        df = _fetch(day, session)
        if df is None:
            log.warning("bhavcopy %s failed; will retry next refresh", day)
        elif df.empty:
            if day < datetime.date.today() - datetime.timedelta(days=3):
                holidays.append(day.isoformat())      # recent days may just not be published yet
        else:
            parts.append(df)
        if parts and (i % 100 == 99 or i == len(todo) - 1):
            cached = pd.concat([cached, *parts], ignore_index=True).drop_duplicates(["symbol", "date"], keep="last")
            CACHE.parent.mkdir(parents=True, exist_ok=True)
            cached.to_parquet(CACHE)
            parts = []
        time.sleep(PAUSE)
    if holidays:
        with MISSING.open("a") as fh:
            fh.write("\n".join(holidays) + "\n")
    return cached


def load() -> pd.DataFrame | None:
    return pd.read_parquet(CACHE) if CACHE.exists() else None


def delivery_features(table: pd.DataFrame | None, symbol: str, timeframe: str) -> pd.DataFrame | None:
    """Delivery features for one stock, indexed by when they become available (UTC).

    daily: the previous trading day's figures (day D's file is usable from D+1).
    weekly: averages over the previous completed week (usable from the next Monday).
    """
    if table is None or timeframe not in ("daily", "weekly"):
        return None
    rows = table[table["symbol"] == symbol].sort_values("date")
    if len(rows) < 25:
        return None
    s = rows.set_index(pd.to_datetime(rows["date"]).dt.tz_localize("UTC"))
    if timeframe == "weekly":
        s = s.resample("W-MON", label="left", closed="left").agg(
            {"volume": "sum", "deliv_qty": "sum", "deliv_per": "mean"}).dropna()
        avail = s.index + pd.Timedelta(days=7)
        avg_window = 8
    else:
        avail = s.index + pd.Timedelta(days=1)
        avg_window = 20
    per = s["deliv_per"]
    out = pd.DataFrame({
        "deliv_pct": per / 100,
        "deliv_ratio_20": per / per.rolling(avg_window, min_periods=5).mean(),
        "deliv_vol_surge": s["deliv_qty"] / s["deliv_qty"].rolling(avg_window, min_periods=5).mean(),
    })
    out.index = avail
    return out
