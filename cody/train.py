"""Retrains Cody's intent classifier from the YAML examples plus reviewed user questions.

    python -m cody.train            # retrain; keep the new model only if it is not worse
    python -m cody.train --dry-run  # compare only, change nothing
    python -m cody.train --force    # keep the new model even if it scores lower

A reviewer labels real questions on the Cody Training page (cody_messages.review_status
'labelled' or 'unsupported'); each becomes a training example for the chosen intent.

"Not worse" is decided fairly: the live model and the candidate are scored on the *same*
questions (every YAML example and every reviewed question) by 5-fold cross-validation, each
model training only on what it would have trained on, never on the question being scored.
The candidate goes live if its accuracy is at least the live model's minus TOLERANCE.
Every run is logged in cody_model_runs.
"""

import argparse
import datetime as dt
import json

import numpy as np
from sklearn.metrics import accuracy_score, f1_score
from sklearn.model_selection import StratifiedKFold
from sqlalchemy.orm import Session

import database_models as dm
from cody import nlu

TOLERANCE = 0.005
FOLDS = 5


def reviewed_examples(db: Session, intents: dict) -> list[tuple[str, str]]:
    """(question, intent) for every reviewed question, newest review winning for repeated wording."""
    rows = (db.query(dm.cody_messages.text, dm.cody_messages.reviewed_intent)
            .filter(dm.cody_messages.review_status.in_(("labelled", "unsupported")),
                    dm.cody_messages.reviewed_intent.isnot(None))
            .order_by(dm.cody_messages.reviewed_at.asc().nullsfirst(), dm.cody_messages.id.asc()).all())
    latest: dict[str, tuple[str, str]] = {}
    for text, intent in rows:
        if intent in intents:
            latest[nlu.normalize(text)] = (text, intent)
    return sorted(latest.values())


def compare(intents: dict, live_extra: list[tuple[str, str]], new_extra: list[tuple[str, str]]) -> dict:
    """Scores the live model's training set and the candidate's on the same questions."""
    yaml_texts, yaml_labels = nlu.training_rows(intents)
    live_keys = {(nlu.normalize(t), i) for t, i in live_extra if i in intents}
    union = list(zip(yaml_texts, yaml_labels, ["yaml"] * len(yaml_texts)))
    seen = set()
    for text, intent in list(live_extra) + list(new_extra):
        key = (nlu.normalize(text), intent)
        if intent in intents and key not in seen:
            seen.add(key)
            in_new = any(key == (nlu.normalize(t), i) for t, i in new_extra)
            union.append((key[0], intent, "both" if key in live_keys and in_new else "new" if in_new else "live"))
    texts = np.array([u[0] for u in union], dtype=object)
    labels = np.array([u[1] for u in union], dtype=object)
    source = np.array([u[2] for u in union], dtype=object)
    candidate_rows = source != "live"
    live_rows = source != "new"
    scored = candidate_rows          # score on everything the candidate knows: YAML + current reviews

    pred_live = np.empty(len(union), dtype=object)
    pred_new = np.empty(len(union), dtype=object)
    folds = StratifiedKFold(FOLDS, shuffle=True, random_state=7)
    for train_idx, test_idx in folds.split(texts, labels):
        for rows_allowed, out in ((live_rows, pred_live), (candidate_rows, pred_new)):
            idx = [i for i in train_idx if rows_allowed[i]]
            model = nlu.new_pipeline().fit(list(texts[idx]), list(labels[idx]))
            out[test_idx] = model.predict(list(texts[test_idx]))

    def score(pred, mask):
        if not mask.any():
            return None
        return round(float(accuracy_score(labels[mask], pred[mask])), 4)

    reviewed = scored & (source != "yaml")
    names = sorted(intents)
    per_intent = f1_score(labels[scored], pred_new[scored], labels=names, average=None, zero_division=0)
    mistakes: dict[str, int] = {}
    for actual, guess in zip(labels[scored], pred_new[scored]):
        if actual != guess:
            mistakes[f"{actual} -> {guess}"] = mistakes.get(f"{actual} -> {guess}", 0) + 1
    return {
        "live_accuracy": score(pred_live, scored),
        "new_accuracy": score(pred_new, scored),
        "live_reviewed_accuracy": score(pred_live, reviewed),
        "new_reviewed_accuracy": score(pred_new, reviewed),
        "macro_f1": round(float(f1_score(labels[scored], pred_new[scored], average="macro", zero_division=0)), 4),
        "per_intent_f1": {n: round(float(v), 4) for n, v in zip(names, per_intent)},
        "mistakes": dict(sorted(mistakes.items(), key=lambda kv: -kv[1])[:20]),
        "examples": int(scored.sum()),
        "reviewed_examples": int(reviewed.sum()),
        "examples_per_intent": {n: int((labels[scored] == n).sum()) for n in names},
    }


def current_extra() -> list[tuple[str, str]]:
    try:
        return [tuple(e) for e in nlu.model().get("extra", [])]
    except Exception:
        return []


def run(db: Session, trigger: str, user_id: int | None = None, dry_run: bool = False, force: bool = False) -> dict:
    """Retrains, decides whether to keep the result, logs the run. Returns the run as a dict."""
    intents = nlu.load_intents()
    live_extra = current_extra()
    new_extra = reviewed_examples(db, intents)
    result = compare(intents, live_extra, new_extra)
    added = len({(nlu.normalize(t), i) for t, i in new_extra} - {(nlu.normalize(t), i) for t, i in live_extra})
    removed = len({(nlu.normalize(t), i) for t, i in live_extra} - {(nlu.normalize(t), i) for t, i in new_extra})
    result |= {"added": added, "removed": removed}

    if dry_run:
        saved, reason = False, "Dry run: nothing changed."
    elif not added and not removed:
        saved, reason = False, "No newly reviewed questions since the last training, so the live model stays."
    elif force or result["new_accuracy"] >= result["live_accuracy"] - TOLERANCE:
        saved = True
        reason = (f"Kept: accuracy {result['live_accuracy']:.1%} → {result['new_accuracy']:.1%} "
                  f"with {added} new and {removed} removed reviewed question{'s' if added + removed != 1 else ''}.")
        if force and result["new_accuracy"] < result["live_accuracy"] - TOLERANCE:
            reason = "Forced: " + reason
    else:
        saved = False
        reason = (f"Not kept: accuracy would drop from {result['live_accuracy']:.1%} to {result['new_accuracy']:.1%}. "
                  "Check the newest labels for mistakes.")
    if saved:
        nlu.save(nlu.train(new_extra, with_metrics=False))
        nlu.reload()

    row = dm.cody_model_runs(trigger=trigger, requested_by=user_id, saved=int(saved), reason=reason,
                             examples=result["examples"], reviewed_examples=result["reviewed_examples"],
                             accuracy=result["new_accuracy"], macro_f1=result["macro_f1"], metrics=result)
    if not dry_run:
        db.add(row)
        db.commit()
        db.refresh(row)
    return serialize_run(row)


def serialize_run(row: dm.cody_model_runs) -> dict:
    return {"id": row.id, "trained_at": row.trained_at or dt.datetime.now(dt.timezone.utc), "trigger": row.trigger,
            "saved": bool(row.saved), "reason": row.reason, "examples": row.examples,
            "reviewed_examples": row.reviewed_examples, "accuracy": row.accuracy, "macro_f1": row.macro_f1,
            "metrics": row.metrics}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--dry-run", action="store_true", help="compare only; change nothing")
    parser.add_argument("--force", action="store_true", help="keep the new model even if it scores lower")
    args = parser.parse_args()
    from database import session

    db = session()
    try:
        out = run(db, "cli", dry_run=args.dry_run, force=args.force)
    finally:
        db.close()
    print(json.dumps(out, indent=2, default=str))


if __name__ == "__main__":
    main()
