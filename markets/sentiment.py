"""Headline sentiment from -1 (negative) to +1 (positive).

Uses VADER, a lexicon model that is pure Python. FinBERT was the first choice, but PyTorch is
blocked by Windows Application Control on this machine. VADER's general-purpose lexicon is
extended with market vocabulary, so headlines like "misses estimates" or "target upgraded" score
the way a trader would read them.
"""

from functools import lru_cache

from vaderSentiment.vaderSentiment import SentimentIntensityAnalyzer

FINANCE_LEXICON = {
    "surge": 2.0, "surges": 2.0, "soar": 2.2, "soars": 2.2, "rally": 1.8, "rallies": 1.8, "jumps": 1.6,
    "gains": 1.2, "climbs": 1.2, "beats": 1.6, "outperform": 1.8, "outperforms": 1.8, "upgrade": 1.8,
    "upgraded": 1.8, "upgrades": 1.8, "bullish": 2.0, "record": 1.0, "profit": 0.8, "growth": 1.0,
    "dividend": 0.8, "buyback": 1.2, "order": 0.6, "orders": 0.6, "wins": 1.4, "expansion": 1.0,
    "plunge": -2.5, "plunges": -2.5, "slump": -2.0, "slumps": -2.0, "crash": -2.8, "tumbles": -2.0,
    "falls": -1.2, "drops": -1.2, "declines": -1.2, "misses": -1.6, "miss": -1.4, "loss": -1.6,
    "losses": -1.6, "downgrade": -1.8, "downgraded": -1.8, "downgrades": -1.8, "bearish": -2.0,
    "underperform": -1.8, "selloff": -2.0, "probe": -1.6, "fraud": -3.0, "penalty": -1.6,
    "default": -2.4, "resigns": -1.2, "pledge": -1.0, "raid": -2.0, "lawsuit": -1.6, "weak": -1.4,
}


@lru_cache(maxsize=1)
def _analyzer() -> SentimentIntensityAnalyzer:
    analyzer = SentimentIntensityAnalyzer()
    analyzer.lexicon.update(FINANCE_LEXICON)
    return analyzer


def score(text: str) -> float:
    return float(_analyzer().polarity_scores(text or "")["compound"])
