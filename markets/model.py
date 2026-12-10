"""Tree-ensemble classifier that turns technical features into BUY / HOLD / SHORT probabilities.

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
from joblib import Parallel, delayed
from sklearn.tree import DecisionTreeClassifier

from markets import indicators
from markets.config import MODEL_DIR, TIMEFRAMES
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


def build_dataset(frames: dict[str, pd.DataFrame], timeframe: str, contexts: dict, workers: int = 4) -> pd.DataFrame:
    jobs = [(f, timeframe, contexts.get(t)) for t, f in frames.items()]
    rows = []
    with ProcessPoolExecutor(max_workers=workers) as pool:
        for chunk in pool.map(_samples_for, jobs, chunksize=4):
            rows.extend(chunk)
    data = pd.DataFrame(rows)
    return data.sort_values("_ts").reset_index(drop=True) if len(data) else data


class BaggedTrees:
    """Random-forest style ensemble of bootstrapped decision trees.

    sklearn.ensemble can't be used on this machine: Windows Application Control blocks one of
    its compiled modules, which breaks the whole package import. sklearn.tree loads fine, so the
    forest is assembled here. Trees handle missing feature values natively.
    """

    def __init__(self, n_estimators=80, max_depth=10, min_samples_leaf=40, max_samples=0.5, random_state=7):
        self.n_estimators, self.max_depth = n_estimators, max_depth
        self.min_samples_leaf, self.max_samples, self.random_state = min_samples_leaf, max_samples, random_state

    def _fit_one(self, X, y, seed):
        rng = np.random.default_rng(seed)
        idx = rng.choice(len(X), size=int(len(X) * self.max_samples), replace=True)
        tree = DecisionTreeClassifier(
            max_depth=self.max_depth, min_samples_leaf=self.min_samples_leaf,
            max_features="sqrt", class_weight="balanced", random_state=seed,
        )
        return tree.fit(X[idx], y[idx])

    def fit(self, X, y):
        X, y = np.asarray(X, dtype=float), np.asarray(y)
        self.classes_ = np.unique(y)
        seeds = np.random.default_rng(self.random_state).integers(0, 2**31 - 1, self.n_estimators)
        self.trees_ = Parallel(n_jobs=4, prefer="threads")(delayed(self._fit_one)(X, y, int(s)) for s in seeds)
        return self

    def predict_proba(self, X):
        X = np.asarray(X, dtype=float)
        out = np.zeros((len(X), len(self.classes_)))
        for tree in self.trees_:
            # A bootstrap sample can miss a class; map each tree's columns onto the full class list.
            cols = np.searchsorted(self.classes_, tree.classes_)
            out[:, cols] += tree.predict_proba(X)
        return out / len(self.trees_)


def _new_model():
    return BaggedTrees()


THRESHOLDS = tuple(float(round(t, 2)) for t in np.arange(0.35, 0.81, 0.05))
EDGE_MULTIPLE = 1.75      # a side is only offered if its calls beat the base rate by this factor
MIN_CALLS = 30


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
    """Lowest cut-off whose out-of-sample calls clearly beat chance; None if none does."""
    for row in table:
        if (row["signals"] >= MIN_CALLS and row["precision"] is not None
                and row["precision"] >= EDGE_MULTIPLE * base_rate
                and row["wrong_way_rate"] <= row["precision"] / 2
                and row["avg_move_atr"] > 0):
            return row["threshold"]
    return None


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
        proba = pd.DataFrame(model.predict_proba(test[features]), columns=model.classes_, index=test.index)
        oos_parts.append(pd.DataFrame({
            "p_buy": proba.get(1, 0.0), "p_short": proba.get(-1, 0.0),
            "_label": test["_label"], "_move": test["_move"],
        }))
    oos = pd.concat(oos_parts) if oos_parts else pd.DataFrame(columns=["p_buy", "p_short", "_label", "_move"])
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
    return metrics


def train(frames: dict[str, pd.DataFrame], timeframe: str, contexts: dict) -> dict:
    cfg = TIMEFRAMES[timeframe]
    data = build_dataset(frames, timeframe, contexts)
    if len(data) < 1000:
        raise RuntimeError(f"Not enough history to train the {timeframe} model ({len(data)} samples)")
    features = feature_names(timeframe)
    metrics = walk_forward(data, datetime.timedelta(days=cfg["label_gap_days"]), features)
    metrics["features"] = "base + market context" if len(features) > len(feature_names("")) else "base"
    model = _new_model().fit(data[features], data["_label"])
    MODEL_DIR.mkdir(parents=True, exist_ok=True)
    path = model_path(timeframe)
    joblib.dump({
        "model": model, "features": features, "trained_at": datetime.datetime.now(datetime.timezone.utc),
        "thresholds": {1: metrics["buy"]["threshold"], -1: metrics["short"]["threshold"]},
        "tables": {1: metrics["buy"]["table"], -1: metrics["short"]["table"]},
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


def backtest_stats(bundle: dict, cls: int, prob: float) -> dict | None:
    """Out-of-sample record of calls at this probability or higher: {"calls", "precision"}."""
    rows = [r for r in bundle["tables"][cls] if r["threshold"] <= prob and r["precision"] is not None]
    return {"calls": rows[-1]["signals"], "precision": rows[-1]["precision"]} if rows else None


def predict(bundle: dict, feats: dict) -> dict[int, float]:
    names = bundle["features"]
    row = pd.DataFrame([[feats[n] for n in names]], columns=names)
    proba = bundle["model"].predict_proba(row)[0]
    return {int(c): float(p) for c, p in zip(bundle["model"].classes_, proba)}


def rule_probabilities(analysis) -> dict[int, float]:
    """Fallback before a model exists: maps the net pattern/indicator vote to probabilities."""
    score = sum(p["direction"] for p in analysis.patterns)
    strength = 1 / (1 + np.exp(-0.35 * score))      # 0.5 when neutral
    return {1: float(strength), -1: float(1 - strength), 0: 0.0}
