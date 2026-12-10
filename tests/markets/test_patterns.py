import numpy as np
import pytest
import pandas as pd

from markets import indicators, patterns
from markets.model import label_series
from tests.markets.test_indicators import frame


def names(analysis):
    return [p["name"] for p in analysis.patterns]


def test_double_bottom_detected_after_neckline_break():
    rng = np.random.default_rng(1)
    path = np.r_[
        np.linspace(130, 100, 30), np.linspace(100, 115, 12), np.linspace(115, 100.3, 12),
        np.linspace(100.3, 122, 14),
    ] + rng.normal(0, 0.05, 68)
    df = indicators.add_indicators(frame(np.r_[np.full(40, 130.0), path], spread=0.4))
    a = patterns.analyze(df.iloc[-90:])
    assert a.features["pat_double_bottom"] == 1, names(a)


def test_bullish_engulfing_candle():
    close = np.r_[np.linspace(120, 100, 40)]
    df = frame(close, spread=0.5)
    # Previous bar: red candle 101 -> 100. Last bar: green candle 99.8 -> 101.5 engulfs it.
    df.iloc[-2, df.columns.get_loc("open")] = 101.0
    df.iloc[-2, df.columns.get_loc("close")] = 100.0
    df.iloc[-1, df.columns.get_loc("open")] = 99.8
    df.iloc[-1, df.columns.get_loc("close")] = 101.5
    df.iloc[-1, df.columns.get_loc("high")] = 101.7
    df.iloc[-1, df.columns.get_loc("low")] = 99.6
    a = patterns.analyze(indicators.add_indicators(df))
    assert any("Bullish engulfing" in n for n in names(a))
    assert a.features["candle_signal"] == 1


def test_rising_channel_and_fibonacci_levels():
    t = np.arange(120)
    close = 100 + 0.5 * t + 3 * np.sin(t / 3)
    a = patterns.analyze(indicators.add_indicators(frame(close, spread=0.5)))
    assert a.features["channel_slope"] > 0
    assert "Rising channel (higher highs and higher lows)" in names(a)
    fib = a.levels["fibonacci"]
    assert set(fib) == {"38.2%", "50.0%", "61.8%"}
    assert fib["38.2%"] > fib["50.0%"] > fib["61.8%"]   # uptrend: retracements step down from the high


def test_analysis_does_not_use_future_bars():
    rng = np.random.default_rng(3)
    close = 100 + np.cumsum(rng.normal(0, 1, 300))
    df = indicators.add_indicators(frame(close))
    t = 200
    before = patterns.analyze(df.iloc[t - 119:t + 1])
    # Rewrite everything after t; the analysis of bars up to t must not change.
    altered = df.copy()
    altered.iloc[t + 1:, :] = altered.iloc[t + 1:, :] * 3
    after = patterns.analyze(altered.iloc[t - 119:t + 1])
    assert before.features == after.features
    assert before.patterns == after.patterns


def test_labels_look_exactly_horizon_bars_ahead():
    close = np.r_[np.full(30, 100.0), np.full(10, 110.0)]
    df = indicators.add_indicators(frame(close))
    labels, move = label_series(df, horizon=5, label_atr=1.5)
    assert labels.iloc[-5:].isna().all()              # no future -> no label
    jump = 30 - 5                                      # bar whose 5-bar-ahead close is the jump
    assert labels.iloc[jump] == 1 and labels.iloc[jump - 1] == 0


def test_threshold_is_lowest_cutoff_with_a_proven_edge():
    from markets.model import _choose_threshold
    table = [
        {"threshold": 0.35, "signals": 900, "precision": 0.20, "wrong_way_rate": 0.08, "avg_move_atr": 0.2},
        {"threshold": 0.40, "signals": 200, "precision": 0.30, "wrong_way_rate": 0.05, "avg_move_atr": 0.6},
        {"threshold": 0.45, "signals": 20, "precision": 0.50, "wrong_way_rate": 0.0, "avg_move_atr": 1.0},
    ]
    assert _choose_threshold(table, base_rate=0.15) == 0.40          # 0.35 is only 1.3x chance
    assert _choose_threshold(table, base_rate=0.25) is None          # nothing reaches 1.75x with enough calls


def test_context_features_use_only_past_values():
    from markets import context
    idx = pd.date_range("2026-01-01", periods=100, freq="D", tz="UTC")
    index_frame = pd.DataFrame({"close": np.linspace(100, 200, 100)}, index=idx)
    ctx = {"index": context.index_features(index_frame), "sector": pd.Series(np.arange(100.0), index=idx)}
    ts = idx[70] + pd.Timedelta(hours=5)   # between bars: must use bar 70, never bar 71
    f = context.features(ctx, ts, stock_ret_20=0.5, stock_ret_60=0.5)
    assert f["sector_ret_20"] == 70.0
    assert f["mkt_ret_20"] == pytest.approx(index_frame["close"].iloc[70] / index_frame["close"].iloc[50] - 1)
    assert np.isnan(context.features(ctx, idx[0] - pd.Timedelta(days=1), 0, 0)["sector_ret_20"])
