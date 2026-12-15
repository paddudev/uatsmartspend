"""Signal history (recorded, scored like the back-test) and Cody's market answers, on hand-made data."""
import datetime as dt

import numpy as np
import pandas as pd
import pytest
from sqlalchemy import create_engine
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import sessionmaker

import database_models as dm
from cody import engine, nlu
from cody.handlers import markets as cody_markets
from markets import history

TODAY = dt.date(2026, 12, 14)
NOW = dt.datetime(2026, 12, 14, 10, 0, tzinfo=dt.timezone.utc)


@compiles(JSONB, "sqlite")
def _jsonb_as_json(type_, compiler, **kw):
    return "JSON"


class User:
    id, full_name, username = 1, "Test User", "test"


@pytest.fixture(scope="module", autouse=True)
def isolated_model(tmp_path_factory):
    original = nlu.MODEL_PATH
    nlu.MODEL_PATH = tmp_path_factory.mktemp("cody") / "cody_intents.joblib"
    nlu.reload()
    yield
    nlu.MODEL_PATH = original
    nlu.reload()


@pytest.fixture(autouse=True)
def market_access(monkeypatch):
    monkeypatch.setattr(cody_markets, "user_capabilities", lambda uid, db: {"get_market_signals"})


def card(inst, timeframe, action, tier, entry, stop, target, bar_time, rank=0.5, win=0.55):
    return dm.market_signals(
        instrument_fk=inst, timeframe=timeframe, action=action, tier=tier, confidence=0.8, entry=entry, stop_loss=stop,
        target=target, risk_reward=abs(target - entry) / abs(entry - stop), reasons=["Rising channel", "Above 200 DMA"],
        technicals={"bar_time": bar_time, "hold_bars": 3, "rank": rank, "backtest_win_rate": win, "expected_r": 0.4},
        generated_at=NOW - dt.timedelta(hours=2), valid_until=NOW + dt.timedelta(hours=20), is_stale=0)


@pytest.fixture()
def db():
    eng = create_engine("sqlite://")
    tables = [dm.market_instruments.__table__, dm.market_signals.__table__, dm.market_model_runs.__table__,
              dm.market_signal_history.__table__]
    dm.Base.metadata.create_all(eng, tables=tables)
    s = sessionmaker(bind=eng)()
    s.add_all([
        dm.market_instruments(id=1, symbol="RELIANCE", name="Reliance Industries Ltd.", exchange="NSE", yahoo_ticker="RELIANCE.NS", asset_type="stock"),
        dm.market_instruments(id=2, symbol="INFY", name="Infosys Ltd.", exchange="NSE", yahoo_ticker="INFY.NS", asset_type="stock"),
        dm.market_instruments(id=3, symbol="GOLD", name="Gold (per 10 g)", exchange="MCX", yahoo_ticker="GC=F", asset_type="commodity"),
        dm.market_instruments(id=4, symbol="IDEA", name="Vodafone Idea Ltd.", exchange="NSE", yahoo_ticker="IDEA.NS", asset_type="stock"),
    ])
    s.add_all([
        card(1, "daily", "BUY", "strong", 1000, 950, 1100, "2026-12-11T00:00:00+00:00", rank=0.9, win=0.6),
        card(2, "daily", "BUY", "watchlist", 1500, 1470, 1560, "2026-12-11T00:00:00+00:00", rank=0.4),
        card(4, "daily", "SHORT", "watchlist", 10, 10.5, 9, "2026-12-11T00:00:00+00:00", rank=0.3),
    ])
    s.add(dm.market_model_runs(timeframe="daily", trained_at=NOW, metrics={
        "buy": {"threshold": 0.8, "win_rate": 0.529, "signals": 898, "calls_per_month": 31.9, "base_win_rate": 0.206,
                "break_even_win_rate": 0.295, "avg_r": 0.94},
        "short": {"threshold": None, "base_win_rate": 0.186}}))
    s.commit()
    yield s
    s.close()


def ask(db, text, previous=None):
    return engine.respond(engine.Context(text=text, user=User(), db=db, previous=previous, today=TODAY))


# ---------- scoring past signals exactly like the back-test ----------

def bars(rows):
    idx = pd.date_range("2026-12-01", periods=len(rows), freq="D", tz="UTC")
    return pd.DataFrame(rows, columns=["open", "high", "low", "close"], index=idx)


class Row:
    def __init__(self, action, entry, stop, target, hold=3, bar_time="2026-12-01T00:00:00+00:00"):
        self.action, self.entry, self.stop_loss, self.target, self.hold_bars, self.bar_time = action, entry, stop, target, hold, bar_time


def test_buy_that_hits_target_first_wins():
    frame = bars([(100, 101, 99, 100), (100, 103, 99, 102), (102, 111, 101, 110), (110, 111, 109, 110)])
    assert history.score(frame, Row("BUY", 100, 95, 110)) == ("win", 2.0)


def test_buy_that_hits_stop_first_loses():
    frame = bars([(100, 101, 99, 100), (100, 101, 94, 95), (95, 120, 95, 118), (118, 119, 117, 118)])
    assert history.score(frame, Row("BUY", 100, 95, 110)) == ("loss", -1.0)


def test_short_that_runs_out_of_time():
    frame = bars([(100, 101, 99, 100), (100, 102, 98, 99), (99, 101, 97, 98), (98, 99, 96, 97)])
    outcome, r = history.score(frame, Row("SHORT", 100, 105, 90))
    assert outcome == "timeout" and r == pytest.approx(0.6)


def test_not_scored_before_the_hold_period_ends():
    frame = bars([(100, 101, 99, 100), (100, 103, 99, 102)])
    assert history.score(frame, Row("BUY", 100, 95, 110)) is None


def test_record_keeps_each_setup_once(db):
    cards = db.query(dm.market_signals).all()
    assert history.record(db, cards) == 3
    assert history.record(db, cards) == 0          # the next scan re-issued the same setups
    assert db.query(dm.market_signal_history).count() == 3


def test_evaluate_scores_finished_signals(db, monkeypatch):
    history.record(db, db.query(dm.market_signals).all())
    reliance = bars([(1000, 1000, 1000, 1000)] * 10)
    reliance.index = pd.date_range("2026-12-11", periods=10, freq="D", tz="UTC")
    reliance.iloc[2] = (1000, 1110, 990, 1100)     # target hit on the second bar after the signal
    monkeypatch.setattr(history.data, "history", lambda tf, tickers, update: {"RELIANCE.NS": reliance})
    summary = history.evaluate(db)
    assert summary == {"pending": 3, "scored": 1, "unavailable": 0, "waiting": 2}
    row = db.query(dm.market_signal_history).filter_by(instrument_fk=1).one()
    assert (row.outcome, row.r_multiple, row.return_pct) == ("win", 2.0, 0.1)


# ---------- Cody's answers ----------

def test_current_signals_lists_strong_first(db):
    r = ask(db, "any strong buy signals today")
    assert r["intent"] == "current_signals"
    assert r["answer"]["text"].startswith("**1 strong daily buy signal** right now.")
    assert r["answer"]["table"]["rows"][0][:3] == ["RELIANCE", "Buy", "Strong"]
    assert "not investment advice" in r["answer"]["text"]


def test_no_strong_signals_says_so(db):
    r = ask(db, "show me short signals")
    assert r["answer"]["text"].startswith("**No strong daily short signals right now**")
    assert r["answer"]["table"]["rows"][0][0] == "IDEA"


def test_one_stock_by_company_name(db):
    r = ask(db, "tell me about reliance")
    assert r["intent"] == "signal_detail"
    assert "**RELIANCE** (Reliance Industries Ltd.): strong buy on daily" in r["answer"]["text"]
    assert "Rising channel" in r["answer"]["text"]


def test_stock_named_in_a_list_question_goes_to_detail(db):
    r = ask(db, "any buy signal on infosys today")
    assert r["intent"] == "signal_detail" and r["details"]["symbols"] == ["INFY"]


def test_everyday_word_symbol_is_not_matched(db):
    assert [i.symbol for i in cody_markets.find_instruments(engine.Context(text="any good idea for today", user=User(), db=db))] == []


def test_follow_up_switches_stock(db):
    first = ask(db, "any strong buy signals today")
    r = ask(db, "what about gold", previous={"intent": first["intent"], "details": first["details"]})
    assert r["intent"] == "signal_detail" and "**GOLD** (Gold): no signal on any timeframe right now." in r["answer"]["text"]


def test_win_rate_uses_the_back_test(db):
    r = ask(db, "what is the win rate of the daily model")
    assert r["intent"] == "model_win_rate"
    assert "**Daily buy**: strong calls won **52.9%** of 898 back-tested calls" in r["answer"]["text"]
    assert ["Daily short", "no strong rule", "–", "–", "18.6%"] in r["answer"]["table"]["rows"]
    assert "no live win rate yet" in r["answer"]["text"]


def test_best_past_signal_before_any_results(db):
    history.record(db, db.query(dm.market_signals).all())
    r = ask(db, "which win stock could have give we higest profit")
    assert r["intent"] == "best_past_signals"
    assert "No tracked signal from **the last 3 months** has finished yet" in r["answer"]["text"]
    assert r["answer"]["table"]["rows"][0][:2] == ["Daily buy", "52.9%"]


def test_best_past_signal_after_scoring(db):
    history.record(db, db.query(dm.market_signals).all())
    for row, outcome, r, ret in zip(db.query(dm.market_signal_history).order_by(dm.market_signal_history.id).all(),
                                    ["win", "loss", "timeout"], [2.0, -1.0, 0.3], [0.10, -0.02, 0.015]):
        row.outcome, row.r_multiple, row.return_pct = outcome, r, ret
    db.commit()
    r = ask(db, "which stock could have given the highest profit this month")
    text = r["answer"]["text"]
    assert "the most profitable was **RELIANCE**" in text and "**+10.0%** (+2.0R)" in text
    assert "strong: 1 of 1 won" in text
    worst = ask(db, "which signal lost the most this month")
    assert worst["intent"] == "best_past_signals" and "the worst was **INFY**" in worst["answer"]["text"]


def test_no_market_access(db, monkeypatch):
    monkeypatch.setattr(cody_markets, "user_capabilities", lambda uid, db: set())
    r = ask(db, "any strong buy signals today")
    assert "can't open **Market Signals**" in r["answer"]["text"] and r["answer"]["table"] is None


@pytest.mark.parametrize("question, symbols", [
    ("what about relaince", ["RELIANCE"]),
    ("any signal on infosis", ["INFY"]),
    ("any signals today", []),
    ("show me todays strong signals", []),
])
def test_misspelt_stock_names(db, question, symbols):
    found = cody_markets.find_instruments(engine.Context(text=question, user=User(), db=db))
    assert [i.symbol for i in found] == symbols
