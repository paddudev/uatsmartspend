"""Cody's intent classifier and help search on phrasings it was not taught word for word."""
import pytest

from cody import engine, help_search, nlu


@pytest.fixture(autouse=True, scope="module")
def isolated_model(tmp_path_factory):
    original = nlu.MODEL_PATH
    nlu.MODEL_PATH = tmp_path_factory.mktemp("cody") / "cody_intents.joblib"
    nlu.reload()
    yield
    nlu.MODEL_PATH = original
    nlu.reload()


@pytest.mark.parametrize("question, intent", [
    ("hello!", "greeting"),
    ("hey cody, good morning", "greeting"),
    ("thanks a ton", "thanks"),
    ("bye for today", "goodbye"),
    ("what sort of things can you do", "capabilities"),
    ("i want to reset my profile what are the steps", "how_to"),
    ("How can I change my pasword?", "how_to"),
    ("where do i upload a receipt", "how_to"),
    ("how to see my expenses per category", "spending_by_category"),  # the data itself, with a report link
    ("which category was highest for year 2025", "spending_top_category"),
    ("which win stock could have give we higest profit", "best_past_signals"),
    ("what is the sensex today", "unsupported"),
    ("how much did i spend on groceries in may", "spending_total"),
    ("what is the price of gold today", "unsupported"),
])
def test_intents(question, intent):
    assert nlu.classify(question)[0][0] == intent


def test_every_intent_has_a_handler():
    for spec in nlu.intents().values():
        assert spec.handler in engine.HANDLERS, spec.name


def test_taught_example_is_answered_exactly():
    assert nlu.classify("Good night")[0] == ("goodbye", 1.0)


@pytest.mark.parametrize("question, article", [
    ("i want to reset my profile what are the steps", "profile"),
    ("how do I change my profile photo", "profile"),
    ("how can i change my password", "password"),
    ("I forgot my password", "forgot_password"),
    ("where do i upload a receipt", "bill_upload"),
    ("how do i add an expense", "transactions"),
    ("how do i see spending by category", "category_report"),
    ("what is a watchlist card", "market_signals"),
    ("why does a page say access restricted", "access"),
    ("how to turn on dark mode", "basics"),
    ("how do i add a new category", "masters"),
])
def test_help_search(question, article):
    found = help_search.index().search(question)
    assert found and found[0][0].slug == article and found[0][1] >= help_search.MIN_SCORE


def test_help_articles_all_load():
    for a in help_search.load_articles():
        assert a.title and a.body and (a.link is None or a.link["to"].startswith("/app/"))
