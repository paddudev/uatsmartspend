import numpy as np
import pandas as pd

from markets import model, trades

LEVELS = {"support": [98.0], "resistance": [103.0, 106.0, 112.0], "fibonacci": {}}


def bars(rows):
    """rows: (open, high, low, close) per bar; bar 0 is the entry bar."""
    idx = pd.date_range("2026-01-01", periods=len(rows), freq="D", tz="UTC")
    return pd.DataFrame(rows, columns=["open", "high", "low", "close"], index=idx)


def test_target_is_nearest_level_clearing_risk_reward():
    # Stop just under support 98 (97.75): risk 2.25, so 103 (RR 1.33) fails and 106 (2.67) is first.
    entry, stop, target, rr = trades.trade_levels(1, 100.0, 1.0, LEVELS)
    assert (entry, stop, target) == (100.0, 97.75, 106.0)
    assert rr >= 1.5


def test_buy_wins_when_target_comes_before_stop():
    df = bars([(100, 100, 100, 100), (100, 103, 99, 102), (102, 107, 101, 106), (106, 106, 90, 91)])
    assert trades.trade_outcome(df, 0, 1, 100, 98, 106, hold=3) == (trades.WIN, 3.0)


def test_bar_touching_both_stop_and_target_counts_as_a_loss():
    df = bars([(100, 100, 100, 100), (100, 107, 97, 101), (101, 101, 101, 101)])
    assert trades.trade_outcome(df, 0, 1, 100, 98, 106, hold=2) == (trades.LOSS, -1.0)


def test_gap_through_the_stop_loses_more_than_one_r():
    df = bars([(100, 100, 100, 100), (95, 96, 94, 95), (95, 95, 95, 95)])
    outcome, r = trades.trade_outcome(df, 0, 1, 100, 98, 106, hold=2)
    assert outcome == trades.LOSS and r == -2.5


def test_short_and_timeout_scored_by_last_close():
    df = bars([(100, 100, 100, 100), (100, 101, 99, 99), (99, 100, 98.5, 99)])
    outcome, r = trades.trade_outcome(df, 0, -1, 100, 102, 94, hold=2)
    assert outcome == trades.TIMEOUT and r == 0.5


def test_no_outcome_without_enough_future_bars():
    df = bars([(100, 100, 100, 100), (100, 101, 99, 100)])
    assert trades.trade_outcome(df, 0, 1, 100, 98, 106, hold=5) is None


def test_strong_rule_needs_win_rate_bar_and_positive_expectancy():
    row = lambda t, n, w, r: {"threshold": t, "signals": n, "win_rate": w, "avg_r": r}
    table = [row(0.5, 900, 0.42, 0.05), row(0.6, 400, 0.47, -0.02), row(0.7, 200, 0.52, 0.30), row(0.8, 20, 0.70, 1.0)]
    assert model._choose(table)["threshold"] == 0.7     # 0.5 under 45%, 0.6 loses money, 0.8 too few calls
    assert model._choose(table[:2]) is None


def test_active_rule_follows_the_regressor_decision():
    rule = lambda n, m=None: {"threshold": 0.6, "min_r": m, "signals": n, "win_rate": 0.5, "loss_rate": 0.4,
                              "timeout_rate": 0.1, "avg_r": 0.3, "calls_per_month": 5.0}
    side = {"classifier_rule": rule(200), "combined_rule": rule(260, 0.25), "ranking": {}}
    model._apply_rule(side, use_regressor=True)
    assert (side["rule"], side["min_r"], side["signals"]) == ("combined", 0.25, 260)
    model._apply_rule(side, use_regressor=False)
    assert (side["rule"], side["min_r"], side["signals"]) == ("classifier", None, 200)


def test_regressor_learns_a_simple_relation():
    rng = np.random.default_rng(0)
    X = rng.normal(size=(2000, 3))
    reg = model._new_regressor().fit(X, 2 * X[:, 0])
    pred = reg.predict(np.array([[1.0, 0, 0], [-1.0, 0, 0]]))
    assert pred[0] > 1 and pred[1] < -1


def test_trade_stats_table():
    oos = pd.DataFrame({"p_win": [0.8, 0.6, 0.4], "pred_r": [1.0, 0.2, -0.5], "_win": [1, 0, 0],
                        "_outcome": [1, -1, 0], "_r": [2.0, -1.0, 0.3]})
    table = {r["threshold"]: r for r in model._threshold_table(oos, months=1.0)}
    assert table[0.6]["signals"] == 2 and table[0.6]["win_rate"] == 0.5 and table[0.6]["avg_r"] == 0.5
    combined = {(r["threshold"], r["min_r"]): r for r in model._combined_table(oos, months=1.0)}
    assert combined[(0.6, 0.5)]["signals"] == 1


def test_trade_exit_reports_the_bar_that_hit_the_target():
    df = bars([(100, 100, 100, 100), (100, 101, 99, 100), (100, 107, 99.5, 106), (106, 106, 106, 106)])
    assert trades.trade_exit(df, 0, 1, 100, 98, 106, hold=3) == (trades.WIN, 3.0, 2)


def test_trading_days_counts_weekdays_between_bars():
    assert trades.trading_days(pd.Timestamp("2026-12-11 10:15"), pd.Timestamp("2026-12-11 14:15")) == 0
    assert trades.trading_days(pd.Timestamp("2026-12-11"), pd.Timestamp("2026-12-14")) == 1   # Fri -> Mon
    assert trades.trading_days(pd.Timestamp("2026-12-07"), pd.Timestamp("2026-12-21")) == 10


def test_trade_stats_report_median_days_to_win():
    picked = pd.DataFrame({"_win": [1, 1, 1, 0], "_outcome": [trades.WIN] * 3 + [trades.LOSS],
                           "_r": [1.5, 1.5, 1.5, -1.0], "_days": [1.0, 3.0, 4.0, np.nan]})
    assert model._trade_stats(picked, 1.0)["days_to_win"] == 3.0
    assert model._trade_stats(picked.iloc[3:], 1.0)["days_to_win"] is None
