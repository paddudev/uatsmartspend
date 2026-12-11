"""New feature groups must only use data available at the bar being scored."""
import numpy as np
import pandas as pd
import pytest

from markets import bhavcopy, context, indicators
from markets.features import ALL_FEATURES, calendar_features, features_at


def random_frame(n, seed, freq="D", start="2025-01-01"):
    rng = np.random.default_rng(seed)
    close = 100 * np.exp(np.cumsum(rng.normal(0, 0.01, n)))
    idx = pd.date_range(start, periods=n, freq=freq, tz="UTC")
    return pd.DataFrame({"open": close * (1 + rng.normal(0, 0.002, n)), "high": close * 1.01, "low": close * 0.99,
                         "close": close, "volume": rng.integers(1000, 5000, n).astype(float)}, index=idx)


class Inst:
    def __init__(self, ticker, symbol, sector, asset_type="stock"):
        self.yahoo_ticker, self.symbol, self.sector, self.asset_type = ticker, symbol, sector, asset_type


@pytest.fixture
def no_downloads(monkeypatch):
    monkeypatch.setattr(context.data, "history", lambda *a, **k: {})
    monkeypatch.setattr(context.bhavcopy, "load", lambda: None)


def test_context_features_identical_with_future_bars_removed(no_downloads):
    frames = {f"S{i}.NS": random_frame(400, i) for i in range(25)}
    insts = [Inst(t, t[:-3], "IT" if i % 2 else "Bank") for i, t in enumerate(frames)]
    t = 330
    full_ctx = context.build("daily", frames, insts, update=False)
    cut = {k: f.iloc[: t + 1] for k, f in frames.items()}
    cut_ctx = context.build("daily", cut, insts, update=False)
    ticker = "S3.NS"
    df_full = indicators.add_indicators(frames[ticker])
    df_cut = indicators.add_indicators(cut[ticker])
    a, _ = features_at(df_full, t, 120, full_ctx[ticker])
    b, _ = features_at(df_cut, t, 120, cut_ctx[ticker])
    for name in ALL_FEATURES:
        assert (np.isnan(a[name]) and np.isnan(b[name])) or a[name] == pytest.approx(b[name]), name
    assert not np.isnan(a["htf_close_sma20"]) and not np.isnan(a["breadth_50"])


def test_weekly_trend_waits_for_the_week_to_close():
    f = random_frame(400, 1)
    htf = context.htf_features(f, "daily")
    # A Wednesday must only see weeks that ended before it (labelled Monday, available 7 days on).
    wed = f.index[f.index.weekday == 2][-1]
    last_week_start = htf.index[htf.index.searchsorted(wed, side="right") - 1] - pd.Timedelta(days=7)
    assert last_week_start + pd.Timedelta(days=7) <= wed


def test_delivery_is_from_the_previous_day():
    days = pd.bdate_range("2026-01-01", periods=40)
    table = pd.DataFrame({"symbol": "ABC", "date": days, "volume": 1000.0, "deliv_qty": 500.0,
                          "deliv_per": np.arange(40, 80, dtype=float)})
    feats = bhavcopy.delivery_features(table, "ABC", "daily")
    day = pd.Timestamp(days[30], tz="UTC")
    row = context._asof(feats, day)
    assert row["deliv_pct"] == pytest.approx((40 + 29) / 100)    # day 29's figure, not day 30's


def test_global_moves_come_from_the_previous_session(monkeypatch):
    idx = pd.date_range("2026-03-02", periods=12, freq="B", tz="UTC")
    us = pd.DataFrame({"open": 1.0, "high": 1.0, "low": 1.0, "close": np.arange(100, 112, dtype=float), "volume": 1.0}, index=idx)
    monkeypatch.setattr(context.data, "history", lambda tf, tickers, update=True: {t: us for t in tickers})
    g = context.global_features("daily", update=False)
    row = context._asof(g, idx[5])                  # Indian bar on day 5
    assert row["spx_ret_1"] == pytest.approx(104 / 103 - 1)   # US close of day 4 vs day 3


def test_expiry_moves_from_thursday_to_tuesday():
    before = calendar_features(pd.Timestamp("2025-03-03", tz="UTC"))     # expiry Thu 27 Mar 2025
    after = calendar_features(pd.Timestamp("2026-03-02", tz="UTC"))      # expiry Tue 31 Mar 2026
    assert before["days_to_expiry"] == float(np.busday_count("2025-03-03", "2025-03-27"))
    assert after["days_to_expiry"] == float(np.busday_count("2026-03-02", "2026-03-31"))
