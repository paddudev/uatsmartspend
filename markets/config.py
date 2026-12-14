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
#   horizon         : bars ahead used by the market-context features (5-bar style returns)
#   label_atr       : kept for reference; training labels are trade outcomes (markets/trades.py)
#   hold            : longest a trade is held: a target or stop not hit by then is a timeout
#   window          : bars handed to the pattern detector
#   train_stride    : sample every Nth bar when building training data (keeps training fast)
#   valid_hours     : how long a suggestion is shown before it counts as expired
#   label_gap_days  : time gap between training and test folds (covers the longest hold)
TIMEFRAMES = {
    "hourly": {"interval": "60m", "period": "730d", "horizon": 6, "label_atr": 1.0, "hold": 12, "window": 120, "train_stride": 4, "valid_hours": 2, "label_gap_days": 4},
    "daily": {"interval": "1d", "period": "5y", "horizon": 5, "label_atr": 1.5, "hold": 10, "window": 120, "train_stride": 2, "valid_hours": 26, "label_gap_days": 16},
    "weekly": {"interval": "1wk", "period": "10y", "horizon": 4, "label_atr": 1.5, "hold": 8, "window": 104, "train_stride": 1, "valid_hours": 24 * 7, "label_gap_days": 60},
}

# Cut-off for rule-based scoring, used only until a timeframe's ML model is trained
# (trained models carry their own per-side cut-offs chosen in walk-forward validation).
MIN_CONFIDENCE = float(os.environ.get("MARKET_MIN_CONFIDENCE", 0.6))
MIN_RISK_REWARD = 1.5
TECHNICAL_WEIGHT = 0.75   # daily/weekly blend; the rest is fundamentals

# Optional feature groups per timeframe (markets/features.py FEATURE_GROUPS). A group is
# switched on only where a walk-forward ablation showed it raises the strong-call win rate or
# the number of calls at the win-rate bar.
FEATURE_GROUPS_ON: dict[str, tuple[str, ...]] = {
    "hourly": ("calendar",),
    "daily": ("vol_regime",),
    "weekly": ("delivery", "calendar"),
}


# Model settings that differ from model.MODEL_PARAMS, chosen per timeframe by a walk-forward grid
# on the strong-call win rate (December 2026). Daily: 15 leaves won 52.9% over 898 calls vs 45.8%
# over 946 with 31 leaves. Weekly: the defaults won.
MODEL_PARAMS_BY_TIMEFRAME: dict[str, dict] = {
    "daily": {"max_leaf_nodes": 15},
}

def _ab(group, buy_calls, buy_win, buy_best, short_best, kept=False):
    return {"group": group, "buy_calls": buy_calls, "buy_win": buy_win, "buy_best": buy_best,
            "short_best": short_best, "kept": kept}


# Walk-forward ablation (classifier alone, December 2026 data). buy_calls / buy_win: the strong
# BUY rule (win rate >= STRONG_MIN_WIN_RATE, >= 30 calls); *_best: best win rate over 100+ calls.
# Shown on the Performance page.
FEATURE_ABLATION: dict[str, list[dict]] = {
    "daily": [
        _ab("base", None, None, 0.354, 0.337),
        _ab("+ context", None, None, 0.262, 0.228),
        _ab("+ vol_regime", 946, 0.458, 0.458, 0.311, kept=True),
        _ab("+ breadth", None, None, 0.263, 0.293),
        _ab("+ htf", None, None, 0.371, 0.424),
        _ab("+ delivery", None, None, 0.367, 0.339),
        _ab("+ global", None, None, 0.288, 0.261),
        _ab("+ calendar", 70, 0.486, 0.342, 0.300),
        _ab("+ structure", None, None, 0.321, 0.322),
        _ab("+ vol_regime + calendar", None, None, 0.309, 0.338),
        _ab("+ vol_regime + htf", None, None, 0.397, 0.330),
        _ab("+ vol_regime + delivery", 1052, 0.451, 0.451, 0.324),
    ],
    "hourly": [
        _ab("base", 94, 0.479, 0.395, 0.296),
        _ab("+ context", None, None, 0.299, 0.277),
        _ab("+ vol_regime", None, None, 0.373, 0.285),
        _ab("+ breadth", None, None, 0.335, 0.296),
        _ab("+ htf", 82, 0.500, 0.391, 0.300),
        _ab("+ global", None, None, 0.287, 0.254),
        _ab("+ calendar", 255, 0.525, 0.525, 0.287, kept=True),
        _ab("+ structure", None, None, 0.383, 0.385),
        _ab("+ calendar + structure", 176, 0.494, 0.494, 0.286),
        _ab("+ calendar + htf", 136, 0.463, 0.463, 0.290),
    ],
    "weekly": [
        _ab("base", 30, 0.600, 0.383, 0.300),
        _ab("+ context", None, None, 0.280, 0.263),
        _ab("+ vol_regime", None, None, 0.276, 0.202),
        _ab("+ breadth", None, None, 0.258, 0.225),
        _ab("+ delivery", None, None, 0.428, 0.335),
        _ab("+ calendar", 41, 0.683, 0.384, 0.324),
        _ab("+ structure", None, None, 0.328, 0.282),
        _ab("+ delivery + calendar", 39, 0.590, 0.406, 0.335, kept=True),
    ],
}

# A strong (trade-ready) cut-off must reach this out-of-sample win rate (target hit before
# stop) with a positive average R per trade. At risk:reward 1.5 break-even is 40%.
STRONG_MIN_WIN_RATE = 0.45

# A retrain whose model has a strong rule on fewer sides than the saved model is not saved
# (model.keep_saved_reason), unless the saved model is older than this: past it the fresher
# model wins so a lucky old model can't block retrains forever. --force always saves.
KEEP_SAVED_MODEL_DAYS = 28

# Timeframes whose cards may also use the expected-R regressor (predicted profit per trade in
# units of risk): it must expect a profit, and strong cards need a back-tested minimum. Training
# tests both rules against the same win-rate bar every run and keeps the regressor for a side only
# if it gives at least as many qualifying calls (model._side_keeps).
EXPECTED_MOVE_TIMEFRAMES: set[str] = {"hourly", "daily", "weekly"}
