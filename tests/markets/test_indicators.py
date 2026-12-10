import numpy as np
import pandas as pd
import pytest

from markets import indicators


def frame(close, volume=None, spread=1.0):
    close = np.asarray(close, dtype=float)
    idx = pd.date_range("2026-01-01", periods=len(close), freq="D", tz="UTC")
    return pd.DataFrame({
        "open": close, "high": close + spread, "low": close - spread, "close": close,
        "volume": np.full(len(close), 1000.0) if volume is None else np.asarray(volume, dtype=float),
    }, index=idx)


def test_sma_matches_hand_computed():
    s = pd.Series([1.0, 2, 3, 4, 5])
    assert indicators.sma(s, 3).tolist()[2:] == [2.0, 3.0, 4.0]


def test_rsi_extremes_and_wilder_value():
    assert indicators.rsi(pd.Series(np.arange(1, 40.0))).iloc[-1] == 100
    assert indicators.rsi(pd.Series(np.arange(40, 1, -1.0))).iloc[-1] == pytest.approx(0, abs=1e-9)
    # Alternating +1/-1 moves: average gain equals average loss once warmed up, so RSI is near 50.
    alt = pd.Series(100 + np.tile([0, 1], 100).astype(float))
    assert indicators.rsi(alt).iloc[-1] == pytest.approx(50, abs=3)


def test_macd_is_difference_of_emas():
    close = pd.Series(np.linspace(100, 150, 80))
    m = indicators.macd(close)
    expected = indicators.ema(close, 12) - indicators.ema(close, 26)
    assert m["macd"].iloc[-1] == pytest.approx(expected.iloc[-1])
    assert m["macd"].iloc[-1] > 0   # rising prices: fast EMA above slow EMA


def test_bollinger_bands_are_two_std_around_mean():
    close = pd.Series(np.r_[np.full(19, 10.0), 12.0])
    bb = indicators.bollinger(close)
    mean = close.mean()
    std = close.std(ddof=0)
    assert bb["bb_mid"].iloc[-1] == pytest.approx(mean)
    assert bb["bb_upper"].iloc[-1] == pytest.approx(mean + 2 * std)
    assert bb["bb_lower"].iloc[-1] == pytest.approx(mean - 2 * std)


def test_obv_adds_volume_on_up_days_and_subtracts_on_down_days():
    obv = indicators.obv(pd.Series([10.0, 11, 10, 10, 12]), pd.Series([100.0, 200, 300, 400, 500]))
    assert obv.tolist() == [0, 200, -100, -100, 400]


def test_golden_cross_flags_the_crossing_bar():
    close = np.r_[np.linspace(200, 100, 220), np.linspace(100, 260, 160)]
    df = indicators.add_indicators(frame(close))
    crosses = df.index[df["golden_cross"] == 1]
    assert len(crosses) == 1
    pos = df.index.get_loc(crosses[0])
    assert df["sma50"].iloc[pos] > df["sma200"].iloc[pos]
    assert df["sma50"].iloc[pos - 1] <= df["sma200"].iloc[pos - 1]
