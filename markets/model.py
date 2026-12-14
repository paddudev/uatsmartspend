"""Tree ensembles that score trade setups.

Per side (BUY and SHORT) there are two models, trained on every bar where that card could exist
(a stop and a target clearing risk:reward 1.5, from markets.trades.trade_levels):

  classifier  P(win): the chance the target is hit before the stop within `hold` bars
  regressor   expected R: average profit of such a trade in units of risk (losses ~ -1)

Labels are the trade's actual outcome (markets.trades.trade_outcome), so the back-test measures
exactly what a card would have done.

Validation is walk-forward: samples are ordered by time and each test fold is scored by models
trained only on earlier data, with a time gap covering the longest hold so no training outcome
overlaps a test bar. The out-of-sample results set each side's strong cut-off: the lowest
probability (optionally with a minimum expected R) whose calls won at least STRONG_MIN_WIN_RATE
of the time with a positive average R. A side that never clears it gets no strong cards.
"""

import datetime
import logging
from concurrent.futures import ProcessPoolExecutor

import joblib
import numpy as np
import pandas as pd
from sklearn import metrics as skm
from sklearn.ensemble import HistGradientBoostingClassifier, HistGradientBoostingRegressor
from sklearn.inspection import permutation_importance

from markets import indicators, trades
from markets.config import (EXPECTED_MOVE_TIMEFRAMES, KEEP_SAVED_MODEL_DAYS, MODEL_DIR, STRONG_MIN_WIN_RATE,
                            TIMEFRAMES)
from markets.features import feature_names, features_at

log = logging.getLogger(__name__)
WARMUP = 210   # bars needed before the 200-bar moving average is defined
SIDES = ((1, "buy"), (-1, "short"))
BUNDLE_VERSION = 2


def model_path(timeframe: str):
    return MODEL_DIR / f"market_{timeframe}.joblib"


def _samples_for(args):
    """Builds training rows for one instrument (runs in a worker process)."""
    frame, timeframe, ctx = args
    cfg = TIMEFRAMES[timeframe]
    if len(frame) < WARMUP + cfg["hold"] + 10:
        return None
    df = indicators.add_indicators(frame)
    rows = []
    for t in range(WARMUP, len(df) - cfg["hold"], cfg["train_stride"]):
        feats, analysis = features_at(df, t, cfg["window"], ctx)
        close, atr = float(df["close"].iloc[t]), float(df["atr"].iloc[t])
        any_setup = False
        for action, name in SIDES:
            levels = trades.trade_levels(action, close, atr, analysis.levels)
            outcome = trades.trade_exit(df, t, action, *levels[:3], cfg["hold"]) if levels else None
            if outcome is None:
                feats[f"_setup_{name}"] = False
                continue
            any_setup = True
            feats[f"_setup_{name}"] = True
            feats[f"_outcome_{name}"] = outcome[0]
            feats[f"_r_{name}"] = float(outcome[1])
            feats[f"_rr_{name}"] = levels[3]
            # Trading days from entry to the target, for wins only (the card's "time to profit").
            feats[f"_days_{name}"] = (float(trades.trading_days(df.index[t], df.index[outcome[2]]))
                                      if outcome[0] == trades.WIN else np.nan)
        if any_setup:
            feats["_ts"] = df.index[t]
            rows.append(feats)
    if not rows:
        return None
    # A compact table per instrument instead of a list of dicts keeps memory low for hourly data.
    out = pd.DataFrame(rows)
    floats = [c for c in out.columns if out[c].dtype == "float64" and not c.startswith("_r")]
    out[floats] = out[floats].astype("float32")
    return out


def build_dataset(frames: dict[str, pd.DataFrame], timeframe: str, contexts: dict, workers: int = 2) -> pd.DataFrame:
    jobs = [(f, timeframe, contexts.get(t)) for t, f in frames.items()]
    parts = []
    with ProcessPoolExecutor(max_workers=workers) as pool:
        for part in pool.map(_samples_for, jobs, chunksize=4):
            if part is not None:
                parts.append(part)
    if not parts:
        return pd.DataFrame()
    data = pd.concat(parts, ignore_index=True)
    return data.sort_values("_ts").reset_index(drop=True)


# HistGradientBoosting beat a random forest in a walk-forward comparison on identical data and
# handles missing feature values natively.
MODEL_PARAMS = {"learning_rate": 0.05, "max_iter": 300, "max_leaf_nodes": 31, "min_samples_leaf": 100,
                "l2_regularization": 1.0}


def _new_model(params: dict | None = None):
    return HistGradientBoostingClassifier(**{**MODEL_PARAMS, **(params or {})}, class_weight="balanced",
                                          early_stopping=False, random_state=7)


def _new_regressor(params: dict | None = None):
    return HistGradientBoostingRegressor(**{**MODEL_PARAMS, **(params or {})}, early_stopping=False, random_state=11)


R_CLIP = (-3.0, 6.0)          # regressor target range: gaps can lose more than 1R, targets rarely exceed 6R
THRESHOLDS = tuple(float(round(t, 2)) for t in np.arange(0.30, 0.91, 0.05))
R_FLOORS = (0.0, 0.1, 0.25, 0.5)   # minimum expected R tried for the combined rule
MIN_CALLS = 30
RANK_TOP = 0.02               # ranking check: the top 2% of setups by each ordering
IMPORTANCE_ROWS = 20000       # rows of the last test fold used for permutation importance


def side_data(data: pd.DataFrame, name: str) -> pd.DataFrame:
    """Rows where this side's card could exist, with its outcome columns renamed generically."""
    sub = data[data[f"_setup_{name}"] == True]  # noqa: E712 (column holds True/False/NaN)
    return sub.assign(_win=(sub[f"_outcome_{name}"] == trades.WIN).astype(int),
                      _outcome=sub[f"_outcome_{name}"].astype(int),
                      _r=sub[f"_r_{name}"].astype(float), _rr=sub[f"_rr_{name}"].astype(float),
                      _days=sub[f"_days_{name}"].astype(float))


def _r_target(sub: pd.DataFrame) -> pd.Series:
    return sub["_r"].clip(*R_CLIP)


def _trade_stats(picked: pd.DataFrame, months: float) -> dict:
    n = len(picked)
    return {
        "signals": int(n),
        "win_rate": float(picked["_win"].mean()) if n else None,
        "loss_rate": float((picked["_outcome"] == trades.LOSS).mean()) if n else None,
        "timeout_rate": float((picked["_outcome"] == trades.TIMEOUT).mean()) if n else None,
        "avg_r": float(picked["_r"].mean()) if n else None,
        "calls_per_month": float(n / months) if n and months else None,
        "days_to_win": _median_days(picked),
    }


def _median_days(picked: pd.DataFrame) -> float | None:
    """Median trading days from entry to target over the winning trades (None without wins)."""
    days = picked.loc[picked["_win"] == 1, "_days"].dropna() if "_days" in picked else pd.Series(dtype=float)
    return float(days.median()) if len(days) else None


def _threshold_table(oos: pd.DataFrame, months: float) -> list[dict]:
    return [{"threshold": t, **_trade_stats(oos[oos["p_win"] >= t], months)} for t in THRESHOLDS]


def _combined_table(oos: pd.DataFrame, months: float) -> list[dict]:
    """Classifier cut-off AND the regressor expecting at least `min_r` profit per trade."""
    return [{"threshold": t, "min_r": m, **_trade_stats(oos[(oos["p_win"] >= t) & (oos["pred_r"] > m)], months)}
            for t in THRESHOLDS for m in R_FLOORS]


def _passes(row: dict) -> bool:
    return (row["signals"] >= MIN_CALLS and row["win_rate"] is not None
            and row["win_rate"] >= STRONG_MIN_WIN_RATE and row["avg_r"] > 0)


def _choose(table: list[dict]) -> dict | None:
    """The lowest cut-off (then the lowest expected-R floor) that passes; None if none does."""
    return next((row for row in table if _passes(row)), None)


def _ranking_check(oos: pd.DataFrame) -> dict:
    """Which ordering finds more profitable trades: probability of a win, or expected R?"""
    k = max(int(len(oos) * RANK_TOP), 1)
    if len(oos) < 10 * MIN_CALLS:
        return {"by_probability": None, "by_expected_r": None, "calls": int(k)}
    return {"by_probability": float(oos.nlargest(k, "p_win")["_r"].mean()),
            "by_expected_r": float(oos.nlargest(k, "pred_r")["_r"].mean()), "calls": int(k)}


def _round(value, digits=4):
    return None if value is None or not np.isfinite(value) else round(float(value), digits)


def _importance(estimator, X, y, scoring, features):
    imp = permutation_importance(estimator, X, y, scoring=scoring, n_repeats=3, random_state=3, n_jobs=1)
    return sorted(({"feature": f, "mean": _round(m, 5), "std": _round(sd, 5)}
                   for f, m, sd in zip(features, imp.importances_mean, imp.importances_std)),
                  key=lambda d: d["mean"] or 0, reverse=True)


def evaluate(oos: pd.DataFrame, last, features: list[str]) -> dict:
    """Standard metrics on one side's walk-forward (out-of-sample) predictions.

    Classification (win vs not, predicted win = P(win) >= 0.5): accuracy, balanced accuracy,
    precision, recall, F1, ROC-AUC, log loss, Brier score and the confusion matrix (rows = actual).
    Regression (R per trade, clipped as trained): MAE, MSE, RMSE, R^2, next to always predicting
    the average outcome. Feature importance: permutation importance on a sample of the last test
    fold (how much the score drops when one feature's values are shuffled).
    """
    y = oos["_win"].to_numpy()
    p = oos["p_win"].to_numpy()
    pred = (p >= 0.5).astype(int)
    prec, rec, f1, _ = skm.precision_recall_fscore_support(y, pred, average="binary", zero_division=0)
    both = 0 < y.sum() < len(y)
    classification = {
        "accuracy": _round(skm.accuracy_score(y, pred)),
        "balanced_accuracy": _round(skm.balanced_accuracy_score(y, pred)),
        "precision": _round(prec), "recall": _round(rec), "f1": _round(f1),
        "roc_auc": _round(skm.roc_auc_score(y, p)) if both else None,
        "log_loss": _round(skm.log_loss(y, np.clip(p, 1e-9, 1 - 1e-9), labels=[0, 1])),
        "brier": _round(skm.brier_score_loss(y, p)),
        "majority_class_accuracy": _round(max(y.mean(), 1 - y.mean())),
        "confusion_matrix": {"labels": ["Not win", "Win"], "counts": skm.confusion_matrix(y, pred, labels=[0, 1]).tolist()},
    }
    target = oos["_r"].clip(*R_CLIP).to_numpy()
    guess = oos["pred_r"].to_numpy()
    mse = skm.mean_squared_error(target, guess)
    regression = {
        "mae": _round(skm.mean_absolute_error(target, guess)), "mse": _round(mse), "rmse": _round(np.sqrt(mse)),
        "r2": _round(skm.r2_score(target, guess)),
        "baseline_mae": _round(np.abs(target - target.mean()).mean()), "baseline_rmse": _round(target.std()),
        "unit": "R", "clip": list(R_CLIP),
    }
    importance = None
    if last is not None:
        model, regressor, test = last
        sample = test.sample(min(IMPORTANCE_ROWS, len(test)), random_state=3)
        X = sample[features]
        importance = {"rows": int(len(sample)),
                      "classifier": _importance(model, X, sample["_win"], "neg_log_loss", features),
                      "regressor": _importance(regressor, X, _r_target(sample), "r2", features)}
    return {"classification": classification, "regression": regression, "feature_importance": importance}


def walk_forward_side(sub: pd.DataFrame, gap: datetime.timedelta, features: list[str], folds: int = 4,
                      params: dict | None = None, with_evaluation: bool = True, with_regressor: bool = True) -> dict:
    """Back-test one side: out-of-sample win/R tables, the strong rule and standard metrics."""
    n = len(sub)
    edges = np.linspace(n * 0.4, n, folds + 1).astype(int)
    parts, last = [], None
    for k in range(folds):
        test = sub.iloc[edges[k]:edges[k + 1]]
        train = sub[sub["_ts"] < test["_ts"].iloc[0] - gap] if len(test) else sub.iloc[:0]
        if len(train) < 500 or len(test) < 50 or train["_win"].nunique() < 2:
            continue
        model = _new_model(params).fit(train[features], train["_win"])
        regressor = _new_regressor(params).fit(train[features], _r_target(train)) if with_regressor else None
        parts.append(test[["_ts", "_win", "_outcome", "_r", "_rr", "_days"]].assign(
            p_win=model.predict_proba(test[features])[:, 1],
            pred_r=regressor.predict(test[features]) if regressor is not None else 0.0))
        last = (model, regressor, test)
    if not parts:
        return {"setups": 0, "base_win_rate": None, "threshold": None, "rule": None}
    oos = pd.concat(parts)
    months = max((oos["_ts"].max() - oos["_ts"].min()).days / 30.44, 1e-9)
    table, combined = _threshold_table(oos, months), _combined_table(oos, months)
    clf_pick, comb_pick = _choose(table), _choose(combined)
    side = {
        "setups": int(len(oos)), "base_win_rate": float(oos["_win"].mean()), "base_avg_r": float(oos["_r"].mean()),
        "avg_rr": float(oos["_rr"].mean()), "break_even_win_rate": float(1 / (1 + oos["_rr"].mean())),
        "test_period": {"from": str(oos["_ts"].min()), "to": str(oos["_ts"].max())},
        "table": table, "classifier_rule": clf_pick,
        "combined_table": combined, "combined_rule": comb_pick,
        "ranking": _ranking_check(oos),
    }
    side["regressor_kept"] = comb_pick is not None and (clf_pick is None or comb_pick["signals"] >= clf_pick["signals"])
    if with_evaluation:
        side["evaluation"] = evaluate(oos, last, features)
    return side


def _apply_rule(side: dict, use_regressor: bool) -> None:
    """Fills the side's active strong rule: the combined rule if the regressor is used."""
    rule = side.get("combined_rule") if use_regressor else side.get("classifier_rule")
    side["regressor_enabled"] = bool(use_regressor)
    side["rule"] = "combined" if use_regressor and rule else "classifier" if rule else None
    side["threshold"] = rule["threshold"] if rule else None
    side["min_r"] = rule.get("min_r") if rule else None
    for key in ("signals", "win_rate", "loss_rate", "timeout_rate", "avg_r", "calls_per_month"):
        side[key] = rule[key] if rule else None
    rank = side.get("ranking") or {}
    side["rank_by_expected_r"] = bool(use_regressor and rank.get("by_probability") is not None
                                      and rank["by_expected_r"] >= rank["by_probability"])


def walk_forward(data: pd.DataFrame, gap: datetime.timedelta, features: list[str], timeframe: str | None = None,
                 folds: int = 4, params: dict | None = None, with_evaluation: bool = True) -> dict:
    metrics = {"samples": int(len(data)), "model": {"classifier": "HistGradientBoostingClassifier",
                                                    "regressor": "HistGradientBoostingRegressor"}}
    for _, name in SIDES:
        side = walk_forward_side(side_data(data, name), gap, features, folds, params, with_evaluation)
        _apply_rule(side, side.get("regressor_kept", False) and (timeframe is None or timeframe in EXPECTED_MOVE_TIMEFRAMES))
        metrics[name] = side
    return metrics


def keep_saved_reason(saved: dict | None, new_thresholds: dict[int, float | None],
                      now: datetime.datetime | None = None) -> str | None:
    """Why the saved model should stay in place of a new one, or None to replace it.

    The saved model stays only if it has a strong rule on more sides than the new one and is
    younger than KEEP_SAVED_MODEL_DAYS; otherwise the fresher model wins even if it is weaker."""
    if saved is None:
        return None
    trained = saved.get("trained_at")
    now = now or datetime.datetime.now(datetime.timezone.utc)
    if trained is None or now - trained > datetime.timedelta(days=KEEP_SAVED_MODEL_DAYS):
        return None
    old = {action for action, side in saved["sides"].items() if side.get("threshold") is not None}
    new = {action for action, threshold in new_thresholds.items() if threshold is not None}
    if len(new) >= len(old):
        return None
    lost = " or ".join(name for action, name in SIDES if action in old - new)
    return f"the new model has no strong {lost} rule; kept the model trained {trained:%d %b %Y}, which has one"


def train(frames: dict[str, pd.DataFrame], timeframe: str, contexts: dict, force: bool = False) -> dict:
    """Trains and back-tests a model; saves it unless the saved one is better (see keep_saved_reason).

    metrics["deployed"] says whether the new model was saved; force=True always saves it."""
    cfg = TIMEFRAMES[timeframe]
    data = build_dataset(frames, timeframe, contexts)
    if len(data) < 1000:
        raise RuntimeError(f"Not enough history to train the {timeframe} model ({len(data)} samples)")
    features = feature_names(timeframe)
    from markets.config import MODEL_PARAMS_BY_TIMEFRAME
    params = {**MODEL_PARAMS, **MODEL_PARAMS_BY_TIMEFRAME.get(timeframe, {})}
    metrics = walk_forward(data, datetime.timedelta(days=cfg["label_gap_days"]), features, timeframe, params=params)
    metrics["params"] = params
    from markets.config import FEATURE_ABLATION, FEATURE_GROUPS_ON
    metrics["features"] = "base" + "".join(f" + {g}" for g in FEATURE_GROUPS_ON.get(timeframe, ()))
    metrics["ablation"] = FEATURE_ABLATION.get(timeframe, [])
    metrics["hold_bars"] = cfg["hold"]
    metrics["trained_on"] = {"from": str(data["_ts"].iloc[0]), "to": str(data["_ts"].iloc[-1]), "instruments": len(frames)}
    path = model_path(timeframe)
    reason = None if force else keep_saved_reason(load(timeframe), {a: metrics[n]["threshold"] for a, n in SIDES})
    metrics["deployed"] = reason is None
    if reason:
        metrics["kept_reason"] = reason
        log.warning("%s model not saved: %s", timeframe, reason)
        return {"metrics": metrics, "path": str(path)}
    sides = {}
    for action, name in SIDES:
        sub, m = side_data(data, name), metrics[name]
        sides[action] = {
            "model": _new_model(params).fit(sub[features], sub["_win"]),
            "regressor": _new_regressor(params).fit(sub[features], _r_target(sub)) if m["regressor_enabled"] else None,
            "threshold": m["threshold"], "min_r": m["min_r"], "rank_by_expected_r": m["rank_by_expected_r"],
            "table": m.get("table", []), "combined_table": m.get("combined_table", []),
            "base_win_rate": m.get("base_win_rate"),
        }
    MODEL_DIR.mkdir(parents=True, exist_ok=True)
    joblib.dump({"version": BUNDLE_VERSION, "features": features, "sides": sides,
                 "trained_at": datetime.datetime.now(datetime.timezone.utc)}, path)
    return {"metrics": metrics, "path": str(path)}


def load(timeframe: str) -> dict | None:
    """The saved bundle, or None if absent or built by an older version / feature set."""
    path = model_path(timeframe)
    if not path.exists():
        return None
    try:
        bundle = joblib.load(path)
    except Exception:        # a model saved by older code that no longer unpickles
        log.warning("Could not load %s; retrain the %s model", path, timeframe)
        return None
    ok = bundle.get("version") == BUNDLE_VERSION and bundle.get("features") == feature_names(timeframe)
    return bundle if ok else None


def _row(bundle: dict, feats: dict) -> pd.DataFrame:
    names = bundle["features"]
    return pd.DataFrame([[feats[n] for n in names]], columns=names)


def win_probability(bundle: dict, action: int, feats: dict) -> float:
    return float(bundle["sides"][action]["model"].predict_proba(_row(bundle, feats))[0, 1])


def expected_r(bundle: dict | None, action: int, feats: dict) -> float | None:
    """Predicted profit per trade in units of risk, or None without a kept regressor."""
    side = (bundle or {}).get("sides", {}).get(action) or {}
    if side.get("regressor") is None:
        return None
    return float(side["regressor"].predict(_row(bundle, feats))[0])


def backtest_stats(bundle: dict, action: int, prob: float, exp_r: float | None = None) -> dict | None:
    """Out-of-sample record of calls like this one: {"calls", "win_rate", "avg_r", "days_to_win"}.

    With a kept regressor, "like this one" also means at least the expected-R floor it clears."""
    side = bundle["sides"][action]
    if exp_r is not None and side.get("regressor") is not None:
        floor = max((m for m in R_FLOORS if exp_r > m), default=None)
        rows = [r for r in side["combined_table"] if r["threshold"] <= prob and r["min_r"] == floor and r["signals"]]
    else:
        rows = [r for r in side["table"] if r["threshold"] <= prob and r["signals"]]
    if not rows:
        return None
    return {"calls": rows[-1]["signals"], "win_rate": rows[-1]["win_rate"], "avg_r": rows[-1]["avg_r"],
            "days_to_win": rows[-1].get("days_to_win")}


def rule_probabilities(analysis) -> dict[int, float]:
    """Fallback before a model exists: maps the net pattern/indicator vote to probabilities."""
    score = sum(p["direction"] for p in analysis.patterns)
    strength = 1 / (1 + np.exp(-0.35 * score))      # 0.5 when neutral
    return {1: float(strength), -1: float(1 - strength), 0: 0.0}
