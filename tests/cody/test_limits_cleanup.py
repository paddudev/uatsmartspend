"""Cody's per-user rate limit and 90-day chat-log retention."""
import datetime as dt

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import sessionmaker

import database_models as dm
from cody import cleanup, limits

NOW = dt.datetime(2026, 12, 14, 12, 0, tzinfo=dt.timezone.utc)


@compiles(JSONB, "sqlite")
def _jsonb_as_json(type_, compiler, **kw):
    return "JSON"


@pytest.fixture()
def db():
    eng = create_engine("sqlite://")
    dm.Base.metadata.create_all(eng, tables=[dm.cody_conversations.__table__, dm.cody_messages.__table__])
    s = sessionmaker(bind=eng)()
    yield s
    s.close()


def add_messages(db, user, conv, ages, status=None):
    for age in ages:
        db.add(dm.cody_messages(conversation_fk=conv, user_fk=user, text="q", answer={"text": "a"},
                                created_at=NOW - age, review_status=status))
    db.commit()


def conversation(db, id, user, last_used, active=0):
    db.add(dm.cody_conversations(id=id, user_fk=user, is_active=active, started_at=last_used, last_used_at=last_used))
    db.commit()


def test_under_the_limit_is_fine(db):
    conversation(db, 1, 1, NOW)
    add_messages(db, 1, 1, [dt.timedelta(seconds=s) for s in range(14)])
    limits.check(1, db, NOW)


def test_too_many_in_a_minute(db):
    conversation(db, 1, 1, NOW)
    add_messages(db, 1, 1, [dt.timedelta(seconds=s) for s in range(15)])
    with pytest.raises(HTTPException) as err:
        limits.check(1, db, NOW)
    assert err.value.status_code == 429 and "15 questions a minute" in err.value.detail
    assert 1 <= int(err.value.headers["Retry-After"]) <= 61
    limits.check(2, db, NOW)                    # other users aren't affected
    limits.check(1, db, NOW + dt.timedelta(minutes=1))


def test_daily_limit(db):
    conversation(db, 1, 1, NOW)
    add_messages(db, 1, 1, [dt.timedelta(minutes=2 + i) for i in range(400)])
    with pytest.raises(HTTPException) as err:
        limits.check(1, db, NOW)
    assert "400 questions a day" in err.value.detail


def test_cleanup_keeps_recent_and_reviewed(db):
    old, recent = NOW - dt.timedelta(days=120), NOW - dt.timedelta(days=5)
    conversation(db, 1, 1, old)                 # only old, unreviewed questions: goes entirely
    conversation(db, 2, 1, old)                 # old, but holds a labelled question: kept
    conversation(db, 3, 1, recent, active=1)    # recent: untouched
    add_messages(db, 1, 1, [dt.timedelta(days=120), dt.timedelta(days=100)])
    add_messages(db, 1, 1, [dt.timedelta(days=95)], status="ignored")
    add_messages(db, 1, 2, [dt.timedelta(days=130)], status="labelled")
    add_messages(db, 1, 2, [dt.timedelta(days=130)], status="unsupported")
    add_messages(db, 1, 3, [dt.timedelta(days=5)])
    for m in db.query(dm.cody_messages).filter(dm.cody_messages.review_status.isnot(None)):
        m.conversation_fk = 2 if m.review_status in ("labelled", "unsupported") else 1
    db.commit()

    assert cleanup.run(db, dry_run=True, now=NOW)["messages"] == 3
    result = cleanup.run(db, now=NOW)
    assert result["messages"] == 3 and result["conversations"] == 1
    left = {(m.conversation_fk, m.review_status) for m in db.query(dm.cody_messages)}
    assert left == {(2, "labelled"), (2, "unsupported"), (3, None)}
    assert {c.id for c in db.query(dm.cody_conversations)} == {2, 3}
