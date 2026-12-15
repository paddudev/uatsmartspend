"""Cody's spending answers on a small hand-made ledger, so every expected number can be checked by eye."""
import datetime as dt

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import database_models as dm
from cody import engine, extract, nlu
from cody.handlers.spending import inr

TODAY = dt.date(2026, 12, 14)
ME, SOMEONE_ELSE = 1, 2


class User:
    def __init__(self, id):
        self.id, self.full_name, self.username = id, "Test User", "test"


@pytest.fixture(scope="module", autouse=True)
def isolated_model(tmp_path_factory):
    original = nlu.MODEL_PATH
    nlu.MODEL_PATH = tmp_path_factory.mktemp("cody") / "cody_intents.joblib"
    nlu.reload()
    yield
    nlu.MODEL_PATH = original
    nlu.reload()


@pytest.fixture()
def db():
    eng = create_engine("sqlite://")
    tables = [dm.commonmaster.__table__, dm.categorymaster.__table__, dm.productsandservices.__table__, dm.transactions.__table__]
    dm.Base.metadata.create_all(eng, tables=tables)
    s = sessionmaker(bind=eng)()
    s.add_all([dm.commonmaster(id=1, name="Expenses", userid_fk=1), dm.commonmaster(id=2, name="Gains", userid_fk=1)])
    cats = {"Groceries": 1, "Dine Out": 1, "Vacation": 1, "Salary": 2}
    for i, (name, kind) in enumerate(cats.items(), start=1):
        s.add(dm.categorymaster(id=i, name=name, commonmaster_fk=kind, userid_fk=1))
    s.add_all([dm.productsandservices(id=1, name="Milk", userid_fk=1), dm.productsandservices(id=2, name="Flight", userid_fk=1)])
    ledger = [  # (user, date, category id, product id, amount)
        (ME, "2025-03-10", 1, 1, 1000), (ME, "2025-07-02", 3, 2, 30000), (ME, "2025-12-31", 2, None, 500),
        (ME, "2025-06-01", 4, None, 100000),
        (ME, "2026-01-05", 1, 1, 2000), (ME, "2026-01-20", 2, None, 1500), (ME, "2026-02-14", 2, None, 2500),
        (ME, "2026-11-03", 1, 1, 800), (ME, "2026-11-25", 3, 2, 12000), (ME, "2026-12-01", 1, None, 700),
        (ME, "2026-01-31", 4, None, 120000), (ME, "2026-11-30", None, None, 300),
        (SOMEONE_ELSE, "2025-05-05", 2, None, 999999), (SOMEONE_ELSE, "2026-11-10", 1, None, 999999),
    ]
    for i, (user, date, cat, prod, amount) in enumerate(ledger, start=1):
        s.add(dm.transactions(id=i, userid_fk=user, transaction_date=date, categorymaster_fk=cat,
                              products_services_fk=prod, amount=amount))
    s.commit()
    yield s
    s.close()


def ask(db, text, previous=None, user=ME):
    return engine.respond(engine.Context(text=text, user=User(user), db=db, previous=previous, today=TODAY))


def test_inr_grouping():
    assert inr(124500) == "₹1,24,500"
    assert inr(99) == "₹99"
    assert inr(12.5) == "₹12.50"
    assert inr(10000000) == "₹1,00,00,000"


def test_highest_category_for_a_year(db):
    r = ask(db, "which category was highest for year 2025")
    assert r["intent"] == "spending_top_category"
    # 2025 spending: Vacation 30,000, Groceries 1,000, Dine Out 500 (other user's 9,99,999 must not count).
    assert r["answer"]["text"].startswith("**Vacation** was your highest spending category in **2025**: **₹30,000**, 95% of the ₹31,500")
    assert r["answer"]["table"]["rows"][0] == ["Vacation", "₹30,000", "95%"]


def test_follow_up_changes_only_the_period(db):
    first = ask(db, "which category was highest for year 2025")
    r = ask(db, "and 2026?", previous={"intent": first["intent"], "details": first["details"]})
    assert r["intent"] == "spending_top_category" and r["details"]["followup"]
    # 2026: Vacation 12,000; Dine Out 4,000; Groceries 3,500; Uncategorised 300.
    assert "**Vacation**" in r["answer"]["text"] and "₹12,000" in r["answer"]["text"] and "**2026**" in r["answer"]["text"]


def test_lowest_category(db):
    r = ask(db, "which category was the lowest in 2026")
    assert r["answer"]["text"].startswith("**Uncategorised** was your lowest")


def test_total_spent_in_a_month(db):
    r = ask(db, "how much did i spend in november 2026")
    assert r["intent"] == "spending_total"
    assert "You spent **₹13,100** in **November 2026** across 3 transactions" in r["answer"]["text"]
    assert r["answer"]["link"]["to"].endswith("?from=2026-11-01&to=2026-11-30")


def test_spent_on_a_category_word(db):
    r = ask(db, "how much did i spend on food in 2026")
    # "food" covers Groceries (2,000 + 800 + 700) and Dine Out (1,500 + 2,500).
    assert "**₹7,500**" in r["answer"]["text"]
    assert r["details"]["categories"] == ["Groceries", "Dine Out"]  # "Dine In" isn't in this ledger


def test_spent_on_a_product(db):
    r = ask(db, "how much did i spend on milk in 2026")
    assert "**₹2,800** on **Milk**" in r["answer"]["text"]


def test_unknown_thing_asks_instead_of_guessing(db):
    r = ask(db, "how much did i spend on pizza")
    assert "couldn't find a category or product called “pizza”" in r["answer"]["text"]


def test_savings(db):
    r = ask(db, "how much did i save in 2026")
    # income 1,20,000; spending 2,000+1,500+2,500+800+12,000+700+300 = 19,800
    assert "earned **₹1,20,000** and spent **₹19,800**" in r["answer"]["text"]
    assert "saved **₹1,00,200**" in r["answer"]["text"]


def test_income_question_uses_income(db):
    r = ask(db, "what was my top income source in 2025")
    assert r["answer"]["text"].startswith("**Salary** was your highest income category in **2025**: **₹1,00,000**")


def test_monthly_trend(db):
    r = ask(db, "which month did i spend the most in 2026")
    assert r["intent"] == "spending_trend"
    assert "**November 2026** at **₹13,100**" in r["answer"]["text"]
    months = [row[0] for row in r["answer"]["table"]["rows"]]
    assert months[0] == "Jan 2026" and months[-1] == "Dec 2026" and len(months) == 12


def test_biggest_purchases(db):
    r = ask(db, "top 2 biggest purchases in 2026")
    assert r["intent"] == "top_transactions"
    assert [row[3] for row in r["answer"]["table"]["rows"]] == ["₹12,000", "₹2,500"]
    assert r["answer"]["table"]["rows"][0][2] == "Flight"


def test_compare_years(db):
    r = ask(db, "compare my spending 2026 vs 2025")
    assert r["intent"] == "compare_periods"
    # 2026: 19,800 ; 2025: 31,500  ->  37% less
    assert "**₹19,800**, **37% less** than **2025** (₹31,500)" in r["answer"]["text"]
    assert "biggest change was **Vacation** (−₹18,000)" in r["answer"]["text"]


def test_no_data_says_so_with_the_real_range(db):
    r = ask(db, "how much did i spend in 2024")
    assert "I found no spending in **2024**" in r["answer"]["text"]
    assert "from **10 Mar 2025** to **01 Dec 2026**" in r["answer"]["text"]


def test_only_the_signed_in_users_data(db):
    r = ask(db, "how much did i spend in 2025", user=SOMEONE_ELSE)
    assert "**₹9,99,999**" in r["answer"]["text"] and "1 transaction" in r["answer"]["text"]


@pytest.mark.parametrize("question, label, start, end", [
    ("spending in 2025", "2025", "2025-01-01", "2025-12-31"),
    ("last month", "November 2026", "2026-11-01", "2026-11-30"),
    ("this year", "2026 so far", "2026-01-01", "2026-12-14"),
    ("in march", "March 2026", "2026-03-01", "2026-03-31"),
    ("in december", "December 2026", "2026-12-01", "2026-12-31"),
    ("q1 2025", "Q1 2025", "2025-01-01", "2025-03-31"),
    ("fy 2024-25", "FY 2024-25", "2024-04-01", "2025-03-31"),
    ("from jan to mar 2025", "Jan 2025 to Mar 2025", "2025-01-01", "2025-03-31"),
    ("last 3 months", "the last 3 months", "2026-09-15", "2026-12-14"),
])
def test_periods(question, label, start, end):
    p = extract.periods(question, TODAY)[0]
    assert (p.label, p.start.isoformat(), p.end.isoformat()) == (label, start, end)


def test_may_the_verb_is_not_a_month():
    assert extract.periods("may i know my spending", TODAY) == []
    assert extract.periods("spent in may", TODAY)[0].label == "May 2026"
