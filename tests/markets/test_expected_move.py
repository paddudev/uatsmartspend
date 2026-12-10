import numpy as np
import pandas as pd

from markets import model
from markets.scanner import _trade_levels

LEVELS = {"support": [98.0], "resistance": [103.0, 106.0, 112.0], "fibonacci": {}}


def test_target_is_nearest_level_clearing_risk_reward():
    # Stop just under support 98 (97.75): risk 2.25, so 103 (RR 1.33) fails and 106 (2.67) is first.
    entry, stop, target, rr = _trade_levels(1, 100.0, 1.0, LEVELS)
    assert (entry, stop, target) == (100.0, 97.75, 106.0)
    assert rr >= 1.5


def test_regressor_kept_only_if_it_gives_as_many_calls_at_the_same_bar():
    side = {"threshold": 0.55, "signals": 380, "precision": 0.284,
            "combined": {"threshold": 0.55, "signals": 424, "precision": 0.307}}
    assert model._side_keeps(side)
    assert not model._side_keeps({**side, "combined": {"threshold": 0.6, "signals": 120, "precision": 0.33}})
    assert not model._side_keeps({**side, "combined": {"threshold": None, "signals": 0, "precision": None}})
    # A side with no classifier edge has nothing to lose.
    assert model._side_keeps({"threshold": None, "signals": 0, "precision": None, "combined": {"threshold": None}})


def test_strong_cutoff_must_reach_the_precision_bar():
    # 0.40 beats 1.75x chance (14.5% base) but is under the 28% bar; 0.45 clears both.
    table = [
        {"threshold": 0.40, "signals": 900, "precision": 0.26, "wrong_way_rate": 0.07, "avg_move_atr": 0.5},
        {"threshold": 0.45, "signals": 400, "precision": 0.29, "wrong_way_rate": 0.06, "avg_move_atr": 0.7},
    ]
    assert model._choose_threshold(table, base_rate=0.145) == 0.45


def test_regressor_learns_a_simple_relation():
    rng = np.random.default_rng(0)
    X = rng.normal(size=(2000, 3))
    y = 2 * X[:, 0]
    reg = model._new_regressor().fit(X, y)
    pred = reg.predict(np.array([[1.0, 0, 0], [-1.0, 0, 0]]))
    assert pred[0] > 1 and pred[1] < -1


def test_combined_table_requires_direction_and_move_floor():
    oos = pd.DataFrame({"p_buy": [0.6, 0.6, 0.6], "p_short": [0.1, 0.1, 0.1],
                        "pred_move": [2.0, 0.6, -1.0], "_label": [1, 0, -1], "_move": [2.0, 0.2, -1.5]})
    table = {(r["threshold"], r["min_move"]): r for r in model._combined_table(oos, 1)}
    assert table[(0.6, 0.0)]["signals"] == 2      # the row predicting a fall is excluded
    assert table[(0.6, 1.0)]["signals"] == 1
    assert table[(0.6, 1.0)]["precision"] == 1.0
