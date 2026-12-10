"""Fundamental score (0 = weak, 1 = strong) per instrument, refreshed once a day.

Sources, all free:
  - Yahoo Finance (yfinance): quarterly revenue and profit, ROE, debt-to-equity, P/E
  - NSE official RSS: financial results and corporate announcements from the last 7 days
  - Google News RSS: the last 7 days of headlines, scored with markets.sentiment

Each available component is scaled to 0..1 and averaged; a missing component is skipped rather
than counted as bad, and `metrics` records which ones were used.
"""

import datetime
import logging
import re
import time
from concurrent.futures import ThreadPoolExecutor
from email.utils import parsedate_to_datetime

import feedparser
import numpy as np
import requests
import yfinance as yf
from sqlalchemy.orm import Session

import database_models
from markets import sentiment
from markets.config import GOOGLE_NEWS_RSS, HTTP_HEADERS, NSE_ANNOUNCEMENTS_RSS, NSE_RESULTS_RSS

log = logging.getLogger(__name__)
NEWS_DAYS = 7
NEWS_KEEP = 8
COMMODITY_QUERIES = {
    "GOLD": "gold price", "SILVER": "silver price", "CRUDEOIL": "crude oil price",
    "NATURALGAS": "natural gas price", "COPPER": "copper price",
}


def _clip01(x):
    return float(np.clip(x, 0, 1))


def _norm_name(name: str) -> str:
    name = re.sub(r"\b(limited|ltd|india|the|co|company|corporation|corp)\b\.?", " ", name.lower())
    return re.sub(r"[^a-z0-9]+", " ", name).strip()


def _published(entry) -> datetime.datetime | None:
    for key in ("published", "updated"):
        raw = entry.get(key)
        if not raw:
            continue
        for parse in (parsedate_to_datetime, lambda s: datetime.datetime.strptime(s, "%d-%b-%Y %H:%M:%S")):
            try:
                dt = parse(raw)
                return dt if dt.tzinfo else dt.replace(tzinfo=datetime.timezone(datetime.timedelta(hours=5, minutes=30)))
            except (TypeError, ValueError):
                continue
    return None


def _feed(url, params=None):
    resp = requests.get(url, params=params, headers=HTTP_HEADERS, timeout=30)
    resp.raise_for_status()
    return feedparser.parse(resp.content).entries


def nse_events() -> dict[str, list[dict]]:
    """NSE results + announcements from the last week, keyed by normalised company name."""
    cutoff = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=NEWS_DAYS)
    events: dict[str, list[dict]] = {}
    for url, kind in ((NSE_RESULTS_RSS, "results"), (NSE_ANNOUNCEMENTS_RSS, "announcement")):
        try:
            entries = _feed(url)
        except Exception as exc:
            log.warning("NSE %s feed unavailable: %s", kind, exc)
            continue
        for e in entries:
            when = _published(e)
            if when and when < cutoff:
                continue
            title = " ".join(e.get("title", "").split())
            events.setdefault(_norm_name(title), []).append({
                "kind": kind, "title": title, "summary": " ".join((e.get("summary") or e.get("description") or "").split())[:300],
                "published": when.isoformat() if when else None, "link": e.get("link"),
            })
    return events


def headlines(query: str) -> list[dict] | None:
    """Last week's headlines with sentiment; None if the feed couldn't be read (keep the old ones)."""
    params = {"q": f"{query} when:{NEWS_DAYS}d", "hl": "en-IN", "gl": "IN", "ceid": "IN:en"}
    for attempt in range(4):
        try:
            entries = _feed(GOOGLE_NEWS_RSS, params)
            break
        except requests.HTTPError as exc:
            if exc.response is not None and exc.response.status_code == 429 and attempt < 3:
                time.sleep(10 * (attempt + 1))   # Google News rate limit: back off and retry
                continue
            log.warning("News feed failed for %s: %s", query, exc)
            return None
        except Exception as exc:
            log.warning("News feed failed for %s: %s", query, exc)
            return None
    out = []
    for e in entries[:30]:
        when = _published(e)
        title = " ".join(e.get("title", "").split())
        out.append({
            "title": title, "link": e.get("link"), "source": (e.get("source") or {}).get("title"),
            "published": when.isoformat() if when else None, "sentiment": round(sentiment.score(title), 3),
        })
    return out


def _quarterly(ticker: yf.Ticker) -> dict:
    out = {}
    try:
        inc = ticker.quarterly_income_stmt
    except Exception:
        inc = None
    if inc is not None and not inc.empty:
        for label, key in (("Total Revenue", "revenue"), ("Net Income", "profit")):
            if label not in inc.index:
                continue
            series = inc.loc[label].dropna()
            if len(series) >= 5 and series.iloc[4]:
                out[f"{key}_growth_yoy"] = float(series.iloc[0] / abs(series.iloc[4]) - 1)
            if len(series) >= 2 and series.iloc[1]:
                out[f"{key}_growth_qoq"] = float(series.iloc[0] / abs(series.iloc[1]) - 1)
            if len(series):
                out[f"latest_{key}"] = float(series.iloc[0])
                out["latest_quarter"] = str(series.index[0].date())
    try:
        info = ticker.info or {}
    except Exception:
        info = {}
    # Yahoo's own YoY growth fields are preferred: Indian statements on Yahoo often lack a
    # quarterly revenue row and mix consolidated/standalone figures across quarters.
    for src, key in (("trailingPE", "pe"), ("returnOnEquity", "roe"), ("debtToEquity", "debt_to_equity"),
                     ("marketCap", "market_cap"), ("bookValue", "book_value"),
                     ("revenueGrowth", "revenue_growth_yoy"), ("earningsQuarterlyGrowth", "profit_growth_yoy")):
        val = info.get(src)
        if isinstance(val, (int, float)) and np.isfinite(val):
            out[key] = float(val)
    if "debt_to_equity" in out:
        out["debt_to_equity"] /= 100   # Yahoo reports D/E as a percentage
    return out


def _component_scores(m: dict, sector_pe: float | None) -> dict:
    s = {}
    if "revenue_growth_yoy" in m:
        s["revenue_growth"] = _clip01((m["revenue_growth_yoy"] + 0.10) / 0.40)   # -10% -> 0, +30% -> 1
    if "profit_growth_yoy" in m:
        s["profit_growth"] = _clip01((m["profit_growth_yoy"] + 0.10) / 0.50)
    if "roe" in m:
        s["roe"] = _clip01(m["roe"] / 0.25)                                        # 25% ROE scores full marks
    if "debt_to_equity" in m:
        s["low_debt"] = _clip01(1 - m["debt_to_equity"] / 2)                       # D/E of 2 or more scores 0
    if "pe" in m and sector_pe:
        s["valuation"] = 0.0 if m["pe"] <= 0 else _clip01(1.5 - m["pe"] / sector_pe)
    return s


def refresh(db: Session, workers: int = 2) -> dict:
    instruments = db.query(database_models.market_instruments).filter(database_models.market_instruments.is_active == 1).all()
    events = nse_events()

    def collect(inst):
        if inst.asset_type == "commodity":
            return inst, {}, headlines(COMMODITY_QUERIES.get(inst.symbol, inst.name))
        time.sleep(0.5)   # be gentle with Yahoo and Google
        return inst, _quarterly(yf.Ticker(inst.yahoo_ticker)), headlines(f'"{_short_name(inst.name)}" share')

    with ThreadPoolExecutor(max_workers=workers) as pool:
        results = list(pool.map(collect, instruments))

    # Sector-median P/E, from the stocks that reported one.
    pes: dict[str, list[float]] = {}
    for inst, m, _ in results:
        if m.get("pe", 0) > 0:
            pes.setdefault(inst.sector or "", []).append(m["pe"])
    sector_pe = {k: float(np.median(v)) for k, v in pes.items() if len(v) >= 3}

    existing = {f.instrument_fk: f for f in db.query(database_models.market_fundamentals).all()}
    updated = 0
    news_failed = 0
    for inst, m, news in results:
        row = existing.get(inst.id) or database_models.market_fundamentals(instrument_fk=inst.id)
        failed = news is None
        if failed:                # feed failed this time: keep the last good headlines and sentiment
            news_failed += 1
            news = row.news or []
        components = _component_scores(m, sector_pe.get(inst.sector or ""))
        senti = row.sentiment if failed else (float(np.mean([n["sentiment"] for n in news])) if news else None)
        if senti is not None:
            components["news_sentiment"] = (senti + 1) / 2
        inst_events = events.get(_norm_name(inst.name), [])
        metrics = {**m, "components": components, "sector_pe": sector_pe.get(inst.sector or ""),
                   "events": inst_events[:5],
                   "headline_count": (row.metrics or {}).get("headline_count", len(news)) if failed else len(news)}
        row.score = float(np.mean(list(components.values()))) if components else None
        row.sentiment = senti
        row.metrics = _json_safe(metrics)
        row.news = sorted(news, key=lambda n: n["published"] or "", reverse=True)[:NEWS_KEEP]
        row.updated_at = datetime.datetime.now(datetime.timezone.utc)
        db.add(row)
        updated += 1
    db.commit()
    return {"updated": updated, "nse_events": sum(len(v) for v in events.values()), "news_failed": news_failed}


def _short_name(name: str) -> str:
    return re.sub(r"\s+(Ltd\.?|Limited)$", "", name).strip()


def _json_safe(obj):
    if isinstance(obj, dict):
        return {k: _json_safe(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_json_safe(v) for v in obj]
    if isinstance(obj, float) and not np.isfinite(obj):
        return None
    return obj
