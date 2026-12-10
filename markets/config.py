"""Shared settings for the markets module."""

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CACHE_DIR = Path(os.environ.get("MARKET_CACHE_DIR", ROOT / "data" / "market_cache"))
MODEL_DIR = Path(os.environ.get("MARKET_MODEL_DIR", ROOT / "models"))

# Generic browser-like client name: NSE's archive host refuses requests without one.
HTTP_HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; SmartSpend market scanner)"}

NIFTY500_CSV = "https://nsearchives.nseindia.com/content/indices/ind_nifty500list.csv"
FNO_LOTS_CSV = "https://nsearchives.nseindia.com/content/fo/fo_mktlots.csv"
NSE_RESULTS_RSS = "https://nsearchives.nseindia.com/content/RSS/Financial_Results.xml"
NSE_ANNOUNCEMENTS_RSS = "https://nsearchives.nseindia.com/content/RSS/Online_announcements.xml"
GOOGLE_NEWS_RSS = "https://news.google.com/rss/search"

USDINR_TICKER = "USDINR=X"

# MCX stand-ins: global futures on Yahoo, converted to INR and to the unit MCX quotes in.
# Prices are indicative (no Indian import duty or MCX basis), trends track MCX closely.
TROY_OZ_G = 31.1035
COMMODITIES = [
    {"symbol": "GOLD", "name": "Gold (per 10 g)", "yahoo_ticker": "GC=F", "unit_factor": 10 / TROY_OZ_G},
    {"symbol": "SILVER", "name": "Silver (per kg)", "yahoo_ticker": "SI=F", "unit_factor": 1000 / TROY_OZ_G},
    {"symbol": "CRUDEOIL", "name": "Crude Oil (per barrel)", "yahoo_ticker": "CL=F", "unit_factor": 1.0},
    {"symbol": "NATURALGAS", "name": "Natural Gas (per mmBtu)", "yahoo_ticker": "NG=F", "unit_factor": 1.0},
    {"symbol": "COPPER", "name": "Copper (per kg)", "yahoo_ticker": "HG=F", "unit_factor": 2.20462},
]
COMMODITY_UNIT = {c["yahoo_ticker"]: c["unit_factor"] for c in COMMODITIES}

# Per-timeframe settings.
#   interval/period : Yahoo download parameters (Yahoo caps 60m history at ~730 days)
#   horizon         : bars ahead the model predicts
#   label_atr       : move (in ATRs) that counts as a BUY/SHORT outcome
#   window          : bars handed to the pattern detector
#   train_stride    : sample every Nth bar when building training data (keeps training fast)
#   valid_hours     : how long a suggestion is shown before it counts as expired
#   label_gap_days  : time gap between training and test folds (covers the label horizon)
TIMEFRAMES = {
    "hourly": {"interval": "60m", "period": "730d", "horizon": 6, "label_atr": 1.0, "window": 120, "train_stride": 4, "valid_hours": 2, "label_gap_days": 3},
    "daily": {"interval": "1d", "period": "5y", "horizon": 5, "label_atr": 1.5, "window": 120, "train_stride": 2, "valid_hours": 26, "label_gap_days": 10},
    "weekly": {"interval": "1wk", "period": "10y", "horizon": 4, "label_atr": 1.5, "window": 104, "train_stride": 1, "valid_hours": 24 * 7, "label_gap_days": 35},
}

# Cut-off for rule-based scoring, used only until a timeframe's ML model is trained
# (trained models carry their own per-side cut-offs chosen in walk-forward validation).
MIN_CONFIDENCE = float(os.environ.get("MARKET_MIN_CONFIDENCE", 0.6))
MIN_RISK_REWARD = 1.5
TECHNICAL_WEIGHT = 0.75   # daily/weekly blend; the rest is fundamentals

# Timeframes whose model also gets market-context features (Nifty trend, relative and sector
# strength); see markets/context.py. Chosen from walk-forward tests on 2022-2026 data:
#   hourly  BUY precision 36.8% -> 38.4% and 20x more qualifying calls: on
#   daily   BUY precision 28.4% (1.96x chance) -> 23.6% (1.62x): off
#   weekly  worse on both sides: off
CONTEXT_TIMEFRAMES: set[str] = {"hourly"}

# A strong (trade-ready) cut-off must reach this out-of-sample precision, as well as beating
# chance by EDGE_MULTIPLE (markets/model.py). Set from the daily BUY classifier's 28%.
STRONG_MIN_PRECISION = 0.28

# Timeframes whose cards may also use the expected-move regressor: the classifier and regressor
# must agree on direction, the target must lie within the predicted move, and strong cards need
# a minimum predicted move. Training back-tests both rules against the same precision bar every
# run and keeps the regressor only if it gives at least as many qualifying calls (see
# model._side_keeps); the result is recorded in market_model_runs ("regressor_enabled").
EXPECTED_MOVE_TIMEFRAMES: set[str] = {"hourly", "daily", "weekly"}
