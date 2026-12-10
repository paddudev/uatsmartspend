"""Tree ensembles that turn technical features into trade calls.

Classifier: BUY / HOLD / SHORT probabilities; it decides direction and confidence.
Regressor:  the expected move over the horizon in ATRs; it ranks cards and sets or checks the
            target. It is kept for a timeframe only if adding it costs no back-test precision.

Labels: the move over the next `horizon` bars, measured in ATRs at entry.
  >= +label_atr  -> BUY (1)      <= -label_atr -> SHORT (-1)      otherwise HOLD (0)

Validation is walk-forward: the pooled samples are ordered by time and each test fold is
scored by a model trained only on earlier data, with a time gap so no training label overlaps
a test bar. The out-of-sample results also set each side's probability cut-off, so a card only
appears where the back-test showed a real edge over chance.
"""

import datetime
import logging
from concurrent.futures import ProcessPoolExecutor

import joblib
import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingClassifier, HistGradientBoostingRegressor

from markets import indicators
from markets.config import EXPECTED_MOVE_TIMEFRAMES, MODEL_DIR, STRONG_MIN_PRECISION, TIMEFRAMES
from markets.features import feature_names, features_at

log = logging.getLogger(__name__)
CLASSES = (-1, 0, 1)
WARMUP = 210   # bars needed before the 200-bar moving average is defined


def model_path(timeframe: str):
    return MODEL_DIR / f"market_{timeframe}.joblib"


def label_series(df: pd.DataFrame, horizon: int, label_atr: float) -> tuple[pd.Series, pd.Series]:
    """Forward move in ATRs; the last `horizon` bars have no label (NaN)."""
    move = (df["close"].shift(-horizon) - df["close"]) / df["atr"]
    labels = pd.Series(np.nan, index=df.index)
    labels[move >= label_atr] = 1
    labels[move <= -label_atr] = -1
    labels[(move > -label_atr) & (move < label_atr)] = 0
    return labels, move


def _samples_for(args):
    """Builds training rows for one instrument (runs in a worker process)."""
    frame, timeframe, ctx = args
    cfg = TIMEFRAMES[timeframe]
    if len(frame) < WARMUP + cfg["horizon"] + 10:
        return []
    df = indicators.add_indicators(frame)
    labels, move = label_series(df, cfg["horizon"], cfg["label_atr"])
    rows = []
    for t in range(WARMUP, len(df) - cfg["horizon"], cfg["train_stride"]):
        if np.isnan(labels.iloc[t]):
            continue
        feats, _ = features_at(df, t, cfg["window"], ctx)
        feats.update({"_ts": df.index[t], "_label": int(labels.iloc[t]), "_move": float(move.iloc[t])})
        rows.append(feats)
    return rows


def build_dataset(frames: dict[str, pd.DataFrame], timeframe: str, contexts: dict, workers: int = 2) -> pd.DataFrame:
    jobs = [(f, timeframe, contexts.get(t)) for t, f in frames.items()]
    rows = []
    with ProcessPoolExecutor(max_workers=workers) as pool:
        for chunk in pool.map(_samples_for, jobs, chunksize=4):
            rows.extend(chunk)
    data = pd.DataFrame(rows)
    return data.sort_values("_ts").reset_index(drop=True) if len(data) else data


# HistGradientBoosting beat a random forest (and the earlier hand-built forest) in a walk-forward
# comparison on identical data: daily BUY with the move check reached 30.7% on 424 calls vs 28.9%
# on 304. Both handle missing feature values natively.
def _new_model():
    return HistGradientBoostingClassifier(
        learning_rate=0.05, max_iter=300, max_leaf_nodes=31, min_samples_leaf=100,
        l2_regularization=1.0, class_weight="balanced", early_stopping=False, random_state=7)


def _new_regressor():
    return HistGradientBoostingRegressor(
        learning_rate=0.05, max_iter=300, max_leaf_nodes=31, min_samples_leaf=100,
        l2_regularization=1.0, early_stopping=False, random_state=11)


MOVE_CLIP = 4.0           # regressor target is clipped to +-4 ATR so a few huge moves don't dominate


def _move_target(data: pd.DataFrame) -> pd.Series:
    return data["_move"].clip(-MOVE_CLIP, MOVE_CLIP)


THRESHOLDS = tuple(float(round(t, 2)) for t in np.arange(0.35, 0.81, 0.05))
EDGE_MULTIPLE = 1.75      # a side is only offered if its calls beat the base rate by this factor
MIN_CALLS = 30
# Minimum predicted move (ATRs, in the trade's direction) tried for the combined rule. A card's
# target is at least 0.75 ATR away (stop >= 0.5 ATR, risk:reward >= 1.5), hence these steps.
MOVE_FLOORS = (0.0, 0.5, 0.75, 1.0, 1.5)
RANK_TOP = 0.02           # ranking check: precision of the top 2% of leaning setups


def _threshold_table(oos: pd.DataFrame, cls: int) -> list[dict]:
    col = "p_buy" if cls == 1 else "p_short"
    rows = []
    for t in THRESHOLDS:
        picked = oos[oos[col] >= t]
        rows.append({
            "threshold": t, "signals": int(len(picked)),
            "precision": float((picked["_label"] == cls).mean()) if len(picked) else None,
            "wrong_way_rate": float((picked["_label"] == -cls).mean()) if len(picked) else None,
            "avg_move_atr": float(picked["_move"].mean() * cls) if len(picked) else None,
        })
    return rows


def _choose_threshold(table: list[dict], base_rate: float) -> float | None:
    """Lowest cut-off whose out-of-sample calls clearly beat chance and reach STRONG_MIN_PRECISION."""
    for row in table:
        if (row["signals"] >= MIN_CALLS and row["precision"] is not None
                and row["precision"] >= max(EDGE_MULTIPLE * base_rate, STRONG_MIN_PRECISION)
                and row["wrong_way_rate"] <= row["precision"] / 2
                and row["avg_move_atr"] > 0):
            return row["threshold"]
    return None


def _picked_stats(picked: pd.DataFrame, cls: int) -> dict:
    return {
        "signals": int(len(picked)),
        "precision": float((picked["_label"] == cls).mean()) if len(picked) else None,
        "wrong_way_rate": float((picked["_label"] == -cls).mean()) if len(picked) else None,
        "avg_move_atr": float(picked["_move"].mean() * cls) if len(picked) else None,
    }


def _combined_table(oos: pd.DataFrame, cls: int) -> list[dict]:
    """Classifier cut-off AND regressor agreeing on direction with at least `min_move` ATRs."""
    col = "p_buy" if cls == 1 else "p_short"
    rows = []
    for t in THRESHOLDS:
        for m in MOVE_FLOORS:
            picked = oos[(oos[col] >= t) & (oos["pred_move"] * cls > m)]
            rows.append({"threshold": t, "min_move": m, **_picked_stats(picked, cls)})
    return rows


def _ranking_check(oos: pd.DataFrame, cls: int) -> dict:
    """Among setups the classifier leans towards, how well does each ordering pick winners?"""
    own, other = ("p_buy", "p_short") if cls == 1 else ("p_short", "p_buy")
    leaning = oos[(oos[own] > oos[other]) & (oos["pred_move"] * cls > 0)]
    k = max(int(len(leaning) * RANK_TOP), 1)
    if len(leaning) < 10 * MIN_CALLS:
        return {"by_probability": None, "by_expected_move": None, "calls": int(k)}
    top_p = leaning.nlargest(k, own)
    top_m = leaning.assign(_em=leaning["pred_move"] * cls).nlargest(k, "_em")
    return {"by_probability": float((top_p["_label"] == cls).mean()),
            "by_expected_move": float((top_m["_label"] == cls).mean()), "calls": int(k)}


def walk_forward(data: pd.DataFrame, gap: datetime.timedelta, features: list[str], folds: int = 4) -> dict:
    """Scores the model on data it never trained on and picks each side's probability cut-off.

    Returns per side: base rate, the precision/wrong-way/average-move table across cut-offs,
    and the chosen cut-off (None means the model showed no reliable edge on that side, so
    the scanner won't offer it).
    """
    n = len(data)
    edges = np.linspace(n * 0.4, n, folds + 1).astype(int)
    oos_parts = []
    for k in range(folds):
        test = data.iloc[edges[k]:edges[k + 1]]
        # Training labels look `horizon` bars ahead, so leave a time gap before the test fold.
        train = data[data["_ts"] < test["_ts"].iloc[0] - gap] if len(test) else data.iloc[:0]
        if len(train) < 500 or len(test) < 50:
            continue
        model = _new_model().fit(train[features], train["_label"])
        regressor = _new_regressor().fit(train[features], _move_target(train))
        proba = pd.DataFrame(model.predict_proba(test[features]), columns=model.classes_, index=test.index)
        oos_parts.append(pd.DataFrame({
            "p_buy": proba.get(1, 0.0), "p_short": proba.get(-1, 0.0),
            "pred_move": regressor.predict(test[features]),
            "_label": test["_label"], "_move": test["_move"],
        }))
    oos = pd.concat(oos_parts) if oos_parts else pd.DataFrame(columns=["p_buy", "p_short", "pred_move", "_label", "_move"])
    metrics = {"samples": int(n), "out_of_sample": int(len(oos))}
    for cls, name in ((1, "buy"), (-1, "short")):
        base = float((oos["_label"] == cls).mean()) if len(oos) else 0.0
        table = _threshold_table(oos, cls)
        chosen = _choose_threshold(table, base)
        at = next((r for r in table if r["threshold"] == chosen), None)
        metrics[name] = {
            "base_rate": base, "threshold": chosen, "table": table,
            "signals": at["signals"] if at else 0,
            "precision": at["precision"] if at else None,
            "wrong_way_rate": at["wrong_way_rate"] if at else None,
            "avg_move_atr": at["avg_move_atr"] if at else None,
        }
        combined = _combined_table(oos, cls)
        pick = next((row for row in combined if _choose_threshold([row], base) is not None), None)
        metrics[name]["combined"] = {
            "table": combined, "threshold": pick["threshold"] if pick else None,
            "min_move": pick["min_move"] if pick else None,
            **({k: pick[k] for k in ("signals", "precision", "wrong_way_rate", "avg_move_atr")} if pick
               else {"signals": 0, "precision": None, "wrong_way_rate": None, "avg_move_atr": None}),
        }
        metrics[name]["ranking"] = _ranking_check(oos, cls)
    metrics["regressor_kept"] = all(_side_keeps(metrics[name]) for name in ("buy", "short"))
    metrics["rank_by_expected_move"] = {
        name: metrics["regressor_kept"] and _ranking_ok(metrics[name]["ranking"]) for name in ("buy", "short")}
    return metrics


def _side_keeps(side: dict) -> bool:
    """Both rules must clear the same precision bar, so the regressor has to earn its place with
    at least as many qualifying calls; it must never lose an edge the classifier had."""
    if side["threshold"] is None:
        return True
    comb = side["combined"]
    return comb["threshold"] is not None and comb["signals"] >= side["signals"]


def _ranking_ok(rank: dict) -> bool:
    if rank["by_probability"] is None:
        return False
    return rank["by_expected_move"] >= rank["by_probability"]


def train(frames: dict[str, pd.DataFrame], timeframe: str, contexts: dict) -> dict:
    cfg = TIMEFRAMES[timeframe]
    data = build_dataset(frames, timeframe, contexts)
    if len(data) < 1000:
        raise RuntimeError(f"Not enough history to train the {timeframe} model ({len(data)} samples)")
    features = feature_names(timeframe)
    metrics = walk_forward(data, datetime.timedelta(days=cfg["label_gap_days"]), features)
    metrics["features"] = "base + market context" if len(features) > len(feature_names("")) else "base"
    model = _new_model().fit(data[features], data["_label"])
    kept = metrics["regressor_kept"] and timeframe in EXPECTED_MOVE_TIMEFRAMES
    metrics["regressor_enabled"] = kept
    regressor = _new_regressor().fit(data[features], _move_target(data)) if kept else None

    def strong_rule(name):
        # The strong gate: the combined cut-off when the regressor is kept, else the classifier's.
        side = metrics[name]
        if kept and side["combined"]["threshold"] is not None:
            return side["combined"]["threshold"], side["combined"]["min_move"]
        return side["threshold"], None

    rules = {1: strong_rule("buy"), -1: strong_rule("short")}
    MODEL_DIR.mkdir(parents=True, exist_ok=True)
    path = model_path(timeframe)
    joblib.dump({
        "model": model, "regressor": regressor, "features": features,
        "rank_by_expected_move": {1: kept and metrics["rank_by_expected_move"]["buy"],
                                  -1: kept and metrics["rank_by_expected_move"]["short"]},
        "min_moves": {c: rules[c][1] for c in rules},
        "trained_at": datetime.datetime.now(datetime.timezone.utc),
        "thresholds": {c: rules[c][0] for c in rules},
        "tables": {1: metrics["buy"]["table"], -1: metrics["short"]["table"]},
        "combined_tables": {1: metrics["buy"]["combined"]["table"], -1: metrics["short"]["combined"]["table"]},
        "base_rates": {1: metrics["buy"]["base_rate"], -1: metrics["short"]["base_rate"]},
    }, path)
    metrics["trained_on"] = {"from": str(data["_ts"].iloc[0]), "to": str(data["_ts"].iloc[-1]), "instruments": len(frames)}
    return {"metrics": metrics, "path": str(path)}


def load(timeframe: str) -> dict | None:
    """The saved bundle (model, per-side thresholds and back-test tables), or None if absent/outdated."""
    path = model_path(timeframe)
    if not path.exists():
        return None
    bundle = joblib.load(path)
    return bundle if bundle.get("features") == feature_names(timeframe) and "thresholds" in bundle else None


def backtest_stats(bundle: dict, cls: int, prob: float, move: float | None = None) -> dict | None:
    """Out-of-sample record of calls like this one: {"calls", "precision"}.

    With a kept regressor, "like this one" also means a predicted move at least as large (the
    highest move floor this call clears)."""
    if move is not None and bundle.get("regressor") is not None:
        floor = max((m for m in MOVE_FLOORS if move * cls > m), default=None)
        rows = [r for r in bundle["combined_tables"][cls]
                if r["threshold"] <= prob and r["min_move"] == floor and r["precision"] is not None]
    else:
        rows = [r for r in bundle["tables"][cls] if r["threshold"] <= prob and r["precision"] is not None]
    return {"calls": rows[-1]["signals"], "precision": rows[-1]["precision"]} if rows else None


def predict(bundle: dict, feats: dict) -> dict[int, float]:
    names = bundle["features"]
    row = pd.DataFrame([[feats[n] for n in names]], columns=names)
    proba = bundle["model"].predict_proba(row)[0]
    return {int(c): float(p) for c, p in zip(bundle["model"].classes_, proba)}


def expected_move(bundle: dict | None, feats: dict) -> float | None:
    """Predicted move over the horizon in ATRs (signed), or None without a kept regressor."""
    if not bundle or bundle.get("regressor") is None:
        return None
    names = bundle["features"]
    row = pd.DataFrame([[feats[n] for n in names]], columns=names)
    return float(bundle["regressor"].predict(row)[0])


def rule_probabilities(analysis) -> dict[int, float]:
    """Fallback before a model exists: maps the net pattern/indicator vote to probabilities."""
    score = sum(p["direction"] for p in analysis.patterns)
    strength = 1 / (1 + np.exp(-0.35 * score))      # 0.5 when neutral
    return {1: float(strength), -1: float(1 - strength), 0: 0.0}
