"""Keeps market_instruments in sync with the Nifty 500, the F&O list and the commodity stand-ins."""

import csv
import io
import logging

import requests
from sqlalchemy.orm import Session

import database_models
from markets.config import COMMODITIES, FNO_LOTS_CSV, HTTP_HEADERS, NIFTY500_CSV

log = logging.getLogger(__name__)


def _fetch_csv(url: str) -> list[dict]:
    resp = requests.get(url, headers=HTTP_HEADERS, timeout=30)
    resp.raise_for_status()
    text = resp.content.decode("utf-8-sig")
    return [{(k or "").strip(): (v or "").strip() for k, v in row.items()} for row in csv.DictReader(io.StringIO(text))]


def fetch_nifty500() -> list[dict]:
    rows = _fetch_csv(NIFTY500_CSV)
    return [
        {"symbol": r["Symbol"], "name": r["Company Name"], "sector": r.get("Industry") or None}
        for r in rows if r.get("Symbol") and r.get("Series", "EQ") == "EQ"
    ]


def fetch_fno_symbols() -> set[str]:
    try:
        rows = _fetch_csv(FNO_LOTS_CSV)
    except Exception as exc:  # the F&O list only refines short eligibility; keep going without it
        log.warning("F&O list unavailable (%s); daily/weekly shorts will be limited to commodities", exc)
        return set()
    key = next((k for k in (rows[0] if rows else {}) if k.upper() == "SYMBOL"), None)
    return {r[key] for r in rows if key and r.get(key) and r[key].upper() != "SYMBOL"}


def sync_universe(db: Session) -> dict:
    stocks = fetch_nifty500()
    fno = fetch_fno_symbols()
    existing = {i.symbol: i for i in db.query(database_models.market_instruments).all()}
    wanted = set()

    for s in stocks:
        wanted.add(s["symbol"])
        row = existing.get(s["symbol"]) or database_models.market_instruments(symbol=s["symbol"])
        row.name, row.sector = s["name"], s["sector"]
        row.exchange, row.asset_type = "NSE", "stock"
        row.yahoo_ticker = f"{s['symbol']}.NS"
        row.is_fno = int(s["symbol"] in fno)
        row.is_active = 1
        db.add(row)

    for c in COMMODITIES:
        wanted.add(c["symbol"])
        row = existing.get(c["symbol"]) or database_models.market_instruments(symbol=c["symbol"])
        row.name, row.sector = c["name"], "Commodity"
        row.exchange, row.asset_type = "MCX", "commodity"
        row.yahoo_ticker = c["yahoo_ticker"]
        row.is_fno, row.is_active = 1, 1
        db.add(row)

    # Stocks that left the index stay in the table (old signals reference them) but stop being scanned.
    for symbol, row in existing.items():
        if symbol not in wanted:
            row.is_active = 0
    db.commit()
    return {"stocks": len(stocks), "fno": len(fno), "commodities": len(COMMODITIES)}
