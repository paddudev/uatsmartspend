"""Cody's language understanding: which kind of question is this (the intent)?

A small offline classifier: TF-IDF over words (1-2 grams) and characters (2-5 grams, which
copes with typos and word forms) feeding a logistic regression. It is trained from the example
phrasings in cody/intents/*.yaml plus questions a reviewer has labelled (see cody/train.py),
so Cody learns new phrasings and new kinds of question without any outside service.

The trained model is cached in models/cody_intents.joblib together with a fingerprint of the
examples it was trained on; when the examples change it is retrained automatically (it takes
well under a second).
"""

import datetime
import hashlib
import json
import logging
import os
import re
from dataclasses import dataclass, field
from pathlib import Path

import joblib
import numpy as np
import yaml
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import accuracy_score, f1_score
from sklearn.model_selection import StratifiedKFold, cross_val_predict
from sklearn.pipeline import FeatureUnion, Pipeline

log = logging.getLogger(__name__)
INTENT_DIR = Path(__file__).resolve().parent / "intents"
MODEL_PATH = Path(os.environ.get("CODY_MODEL_PATH", Path(__file__).resolve().parent.parent / "models" / "cody_intents.joblib"))
BUNDLE_VERSION = 2
# Below this probability Cody says it isn't sure instead of answering.
MIN_CONFIDENCE = 0.45


@dataclass
class Intent:
    name: str
    handler: str
    label: str                      # short button text, e.g. "Spending by category"
    sample: str                     # a question that shows what the intent answers
    examples: list[str] = field(default_factory=list)


def normalize(text: str) -> str:
    text = text.lower().replace("’", "'")
    text = re.sub(r"[^\w'₹%.\- ]+", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def load_intents(directory: Path = INTENT_DIR) -> dict[str, Intent]:
    intents: dict[str, Intent] = {}
    for path in sorted(directory.glob("*.yaml")):
        for raw in (yaml.safe_load(path.read_text(encoding="utf-8")) or {}).get("intents", []):
            intent = Intent(name=raw["name"], handler=raw.get("handler", raw["name"]), label=raw["label"],
                            sample=raw["sample"], examples=[str(e) for e in raw.get("examples", [])])
            if intent.name in intents:
                raise ValueError(f"Intent {intent.name} is defined twice ({path.name})")
            intents[intent.name] = intent
    return intents


def training_rows(intents: dict[str, Intent], extra: list[tuple[str, str]] = ()) -> tuple[list[str], list[str]]:
    texts, labels = [], []
    for intent in intents.values():
        for example in [intent.sample, *intent.examples]:
            texts.append(normalize(example))
            labels.append(intent.name)
    for text, label in extra:
        if label in intents:
            texts.append(normalize(text))
            labels.append(label)
    return texts, labels


def fingerprint(intents: dict[str, Intent], extra: list[tuple[str, str]] = ()) -> str:
    payload = json.dumps([[i.name, i.sample, i.examples] for i in intents.values()] + [list(e) for e in extra], sort_keys=True)
    return hashlib.sha256(payload.encode()).hexdigest()[:16]


def new_pipeline() -> Pipeline:
    features = FeatureUnion([
        ("words", TfidfVectorizer(ngram_range=(1, 2), sublinear_tf=True, min_df=1)),
        ("chars", TfidfVectorizer(analyzer="char_wb", ngram_range=(2, 5), sublinear_tf=True, min_df=1)),
    ])
    return Pipeline([("features", features),
                     ("model", LogisticRegression(C=10.0, max_iter=3000, class_weight="balanced"))])


def evaluate(texts: list[str], labels: list[str]) -> dict:
    """Cross-validated accuracy and per-intent F1 (each fold trained without the examples it scores)."""
    counts = {label: labels.count(label) for label in set(labels)}
    folds = min(5, min(counts.values()))
    if folds < 2:
        return {"examples": len(texts), "intents": len(counts), "folds": 0}
    predicted = cross_val_predict(new_pipeline(), texts, labels, cv=StratifiedKFold(folds, shuffle=True, random_state=7))
    names = sorted(counts)
    per_intent = f1_score(labels, predicted, labels=names, average=None, zero_division=0)
    confusion = {}
    for actual, guess in zip(labels, predicted):
        if actual != guess:
            confusion[f"{actual} -> {guess}"] = confusion.get(f"{actual} -> {guess}", 0) + 1
    return {
        "examples": len(texts), "intents": len(names), "folds": folds,
        "accuracy": round(float(accuracy_score(labels, predicted)), 4),
        "macro_f1": round(float(f1_score(labels, predicted, average="macro", zero_division=0)), 4),
        "per_intent_f1": {n: round(float(v), 4) for n, v in zip(names, per_intent)},
        "examples_per_intent": counts,
        "mistakes": dict(sorted(confusion.items(), key=lambda kv: -kv[1])[:20]),
    }


def train(extra: list[tuple[str, str]] = (), with_metrics: bool = True) -> dict:
    """Trains on the YAML examples plus `extra` (text, intent) pairs; returns the bundle."""
    intents = load_intents()
    texts, labels = training_rows(intents, extra)
    pipeline = new_pipeline().fit(texts, labels)
    exact: dict[str, set] = {}
    for text, label in zip(texts, labels):
        exact.setdefault(text, set()).add(label)
    return {
        "version": BUNDLE_VERSION,
        "pipeline": pipeline,
        # A question worded exactly like a taught example gets that example's intent.
        "exact": {t: next(iter(ls)) for t, ls in exact.items() if len(ls) == 1},
        "fingerprint": fingerprint(intents, extra),
        "extra": list(extra),
        "trained_at": datetime.datetime.now(datetime.timezone.utc),
        "metrics": evaluate(texts, labels) if with_metrics else None,
    }


def save(bundle: dict, path: Path | None = None) -> None:
    path = path or MODEL_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    joblib.dump(bundle, tmp)
    tmp.replace(path)       # atomic, so a reader never sees half a file
    _cache.clear()


_cache: dict = {}


def model() -> dict:
    """The current bundle: loaded from disk, retrained if the YAML examples changed since.

    Reloads when the file changes, so a model retrained by another process (the CLI or the
    worker) is picked up by the API on the next question."""
    intents = load_intents()
    stamp = MODEL_PATH.stat().st_mtime_ns if MODEL_PATH.exists() else None
    bundle = _cache.get("bundle") if _cache.get("stamp") == stamp else None
    if bundle is None and MODEL_PATH.exists():
        try:
            bundle = joblib.load(MODEL_PATH)
        except Exception:  # unreadable or from another library version: retrain below
            log.warning("Could not load %s; retraining Cody's model", MODEL_PATH, exc_info=True)
            bundle = None
    if bundle is None or bundle.get("version") != BUNDLE_VERSION or bundle["fingerprint"] != fingerprint(intents, bundle.get("extra", [])):
        extra = bundle.get("extra", []) if bundle else []
        bundle = train(extra, with_metrics=False)
        save(bundle)
    _cache["bundle"] = bundle
    _cache["intents"] = intents
    _cache["stamp"] = MODEL_PATH.stat().st_mtime_ns if MODEL_PATH.exists() else None
    return bundle


def intents() -> dict[str, Intent]:
    if "intents" not in _cache:
        model()
    return _cache["intents"]


def reload() -> None:
    _cache.clear()


def classify(text: str) -> list[tuple[str, float]]:
    """Every intent with its probability, most likely first."""
    bundle = model()
    pipeline, text = bundle["pipeline"], normalize(text)
    probs = pipeline.predict_proba([text])[0]
    order = np.argsort(probs)[::-1]
    ranked = [(str(pipeline.classes_[i]), float(probs[i])) for i in order]
    known = bundle["exact"].get(text)
    if known:
        ranked = [(known, 1.0)] + [(name, p) for name, p in ranked if name != known]
    return ranked
