"""Cody's learning loop: reviewed questions become training examples, and a worse model never goes live."""
import pytest

from cody import nlu, train


@pytest.fixture(autouse=True)
def isolated_model(tmp_path, monkeypatch):
    monkeypatch.setattr(nlu, "MODEL_PATH", tmp_path / "cody_intents.joblib")
    nlu.reload()
    yield
    nlu.reload()


class FakeDB:
    """Stands in for the session: run() only adds and commits its log row."""

    def __init__(self):
        self.added = []

    def add(self, row):
        self.added.append(row)

    def commit(self):
        for i, row in enumerate(self.added, start=1):
            row.id = i

    def refresh(self, row):
        pass


def use_reviews(monkeypatch, pairs):
    monkeypatch.setattr(train, "reviewed_examples", lambda db, intents: list(pairs))


GOOD = [("wat did i blow most cash on in 2025", "spending_top_category"),
        ("cash burnt per category last month", "spending_by_category"),
        ("hw much i spnt on stuff this yr", "spending_total")]


def test_good_reviews_are_kept_and_learned(monkeypatch):
    use_reviews(monkeypatch, GOOD)
    db = FakeDB()
    result = train.run(db, "manual", user_id=1)
    assert result["saved"] and result["reason"].startswith("Kept")
    assert result["metrics"]["added"] == 3
    assert db.added[0].trigger == "manual" and db.added[0].saved == 1
    # The live model now knows the reviewed wording.
    assert nlu.classify("wat did i blow most cash on in 2025")[0] == ("spending_top_category", 1.0)
    assert sorted(nlu.model()["extra"]) == sorted(GOOD)


def test_nothing_new_keeps_the_live_model(monkeypatch):
    use_reviews(monkeypatch, GOOD)
    train.run(FakeDB(), "manual")
    again = train.run(FakeDB(), "manual")
    assert not again["saved"] and again["reason"].startswith("No newly reviewed questions")


def test_a_worse_model_is_not_kept(monkeypatch):
    # Deliberately wrong labels: greetings filed as spending questions.
    wrong = [(text, "spending_total") for text in
             ["hello", "hi there", "hey", "good morning", "hello cody", "hi cody", "hey there", "hiya", "greetings",
              "namaste", "good evening", "hey cody", "good afternoon", "yo", "hello there"]]
    use_reviews(monkeypatch, wrong)
    before = nlu.model()["fingerprint"]
    result = train.run(FakeDB(), "manual")
    assert not result["saved"] and result["reason"].startswith("Not kept")
    assert result["metrics"]["new_accuracy"] < result["metrics"]["live_accuracy"]
    assert nlu.model()["fingerprint"] == before
    assert nlu.classify("hello")[0][0] == "greeting"


def test_force_keeps_it_anyway(monkeypatch):
    use_reviews(monkeypatch, [(t, "spending_total") for t in ["hello", "hi", "hey", "hello cody", "hi there"] * 3])
    result = train.run(FakeDB(), "manual", force=True)
    assert result["saved"]


def test_dry_run_changes_nothing(monkeypatch):
    use_reviews(monkeypatch, GOOD)
    db = FakeDB()
    result = train.run(db, "cli", dry_run=True)
    assert not result["saved"] and db.added == [] and nlu.model()["extra"] == []


def test_compare_scores_both_models_on_the_same_questions():
    intents = nlu.load_intents()
    result = train.compare(intents, [], GOOD)
    assert result["examples"] == len(nlu.training_rows(intents)[0]) + len(GOOD)
    assert result["reviewed_examples"] == 3
    # The live model never trained on the reviewed questions; the candidate (cross-validated) might.
    assert result["live_reviewed_accuracy"] is not None and result["new_reviewed_accuracy"] is not None
