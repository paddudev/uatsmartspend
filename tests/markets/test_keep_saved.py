import datetime

from markets import model
from markets.config import KEEP_SAVED_MODEL_DAYS

NOW = datetime.datetime(2026, 12, 14, tzinfo=datetime.timezone.utc)


def saved(buy, short, days_old=7):
    return {"trained_at": NOW - datetime.timedelta(days=days_old),
            "sides": {1: {"threshold": buy}, -1: {"threshold": short}}}


def test_no_saved_model_means_save():
    assert model.keep_saved_reason(None, {1: None, -1: None}, NOW) is None


def test_keeps_saved_model_that_has_a_rule_the_new_one_lost():
    reason = model.keep_saved_reason(saved(0.8, None), {1: None, -1: None}, NOW)
    assert reason is not None and "buy" in reason and "07 Dec 2026" in reason


def test_new_model_with_as_many_rules_replaces_saved():
    assert model.keep_saved_reason(saved(0.8, None), {1: 0.75, -1: None}, NOW) is None


def test_trading_one_rule_for_another_replaces_saved():
    assert model.keep_saved_reason(saved(0.8, None), {1: None, -1: 0.7}, NOW) is None


def test_new_model_with_more_rules_replaces_saved():
    assert model.keep_saved_reason(saved(None, None), {1: 0.8, -1: None}, NOW) is None


def test_old_saved_model_is_replaced_even_if_better():
    old = saved(0.8, 0.8, days_old=KEEP_SAVED_MODEL_DAYS + 1)
    assert model.keep_saved_reason(old, {1: None, -1: None}, NOW) is None


def test_names_every_lost_side():
    reason = model.keep_saved_reason(saved(0.8, 0.7), {1: None, -1: None}, NOW)
    assert "buy or short" in reason
