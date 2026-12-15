"""HTTP endpoints for Cody. Every route needs a valid login token and the use_cody capability;
the user always comes from the token, so Cody only ever reads the signed-in user's data."""

import datetime

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import case, func, or_
from sqlalchemy.orm import Session

import database_models as dm
from auth import get_db, require_capability
from cody import engine, limits, nlu, train

router = APIRouter(prefix="/chat")
HISTORY_LIMIT = 50
use_cody = require_capability("use_cody")


class Question(BaseModel):
    text: str = Field(min_length=1, max_length=500)


class Feedback(BaseModel):
    message_id: int
    value: int = Field(ge=-1, le=1)          # 1 helpful, -1 not helpful, 0 clear


def _active_conversation(user_id: int, db: Session, create: bool) -> dm.cody_conversations | None:
    conv = (db.query(dm.cody_conversations)
            .filter(dm.cody_conversations.user_fk == user_id, dm.cody_conversations.is_active == 1)
            .order_by(dm.cody_conversations.id.desc()).first())
    if conv is None and create:
        conv = dm.cody_conversations(user_fk=user_id)
        db.add(conv)
        db.flush()
    return conv


def _message(row: dm.cody_messages) -> dict:
    return {"id": row.id, "text": row.text, "answer": row.answer, "intent": row.intent,
            "confidence": row.confidence, "feedback": row.feedback, "created_at": row.created_at}


@router.post("/ask")
def ask(question: Question, user: dm.User = Depends(use_cody), db: Session = Depends(get_db)):
    text = question.text.strip()
    if not text:
        raise HTTPException(status_code=400, detail="Type a question first")
    limits.check(user.id, db)
    conv = _active_conversation(user.id, db, create=True)
    last = (db.query(dm.cody_messages).filter(dm.cody_messages.conversation_fk == conv.id)
            .order_by(dm.cody_messages.id.desc()).first())
    previous = {"intent": last.intent, "details": last.details or {}} if last else None
    result = engine.respond(engine.Context(text=text, user=user, db=db, previous=previous))
    row = dm.cody_messages(conversation_fk=conv.id, user_fk=user.id, text=text, intent=result["intent"],
                           confidence=round(result["confidence"], 4), details=result["details"] or None,
                           answer=result["answer"])
    db.add(row)
    conv.last_used_at = func.now()
    db.commit()
    db.refresh(row)
    return {"conversation_id": conv.id, **_message(row)}


@router.get("/history")
def history(user: dm.User = Depends(use_cody), db: Session = Depends(get_db)):
    conv = _active_conversation(user.id, db, create=False)
    if conv is None:
        return {"conversation_id": None, "messages": []}
    rows = (db.query(dm.cody_messages).filter(dm.cody_messages.conversation_fk == conv.id)
            .order_by(dm.cody_messages.id.desc()).limit(HISTORY_LIMIT).all())
    return {"conversation_id": conv.id, "messages": [_message(r) for r in reversed(rows)]}


@router.post("/new")
def new_conversation(user: dm.User = Depends(use_cody), db: Session = Depends(get_db)):
    db.query(dm.cody_conversations).filter(dm.cody_conversations.user_fk == user.id,
                                           dm.cody_conversations.is_active == 1).update({"is_active": 0})
    db.commit()
    return {"conversation_id": None, "messages": []}


@router.post("/feedback")
def feedback(body: Feedback, user: dm.User = Depends(use_cody), db: Session = Depends(get_db)):
    row = db.get(dm.cody_messages, body.message_id)
    if row is None or row.user_fk != user.id:
        raise HTTPException(status_code=404, detail="Message not found")
    row.feedback = body.value or None
    db.commit()
    return {"id": row.id, "feedback": row.feedback}


# ---------- training (manage_cody) ----------

manage_cody = require_capability("manage_cody")
# A question needs review when Cody wasn't sure, said it can't answer, or got a thumbs down.
REVIEW_CONFIDENCE = 0.6
REVIEW_ACTIONS = {"label", "unsupported", "ignore", "reset"}


class Review(BaseModel):
    message_id: int
    action: str                       # label | unsupported | ignore | reset
    intent: str | None = None         # required for "label"


def _needs_review():
    m = dm.cody_messages
    return or_(m.intent.in_((engine.FALLBACK, "unsupported")), m.confidence < REVIEW_CONFIDENCE, m.feedback == -1)


def _queue_item(row: dm.cody_messages, username: str | None) -> dict:
    return {"id": row.id, "text": row.text, "intent": row.intent, "confidence": row.confidence,
            "feedback": row.feedback, "answer_text": (row.answer or {}).get("text", "")[:300],
            "review_status": row.review_status, "reviewed_intent": row.reviewed_intent,
            "reviewed_at": row.reviewed_at, "username": username, "created_at": row.created_at}


@router.get("/admin/queue")
def review_queue(status: str = "todo", user: dm.User = Depends(manage_cody), db: Session = Depends(get_db)):
    m = dm.cody_messages
    q = db.query(m, dm.User.username).outerjoin(dm.User, dm.User.id == m.user_fk)
    if status == "todo":
        q = q.filter(m.review_status.is_(None), _needs_review()).order_by(m.created_at.desc())
    elif status == "done":
        q = q.filter(m.review_status.isnot(None)).order_by(m.reviewed_at.desc().nullslast())
    else:
        raise HTTPException(status_code=400, detail="status must be todo or done")
    return [_queue_item(row, username) for row, username in q.limit(200).all()]


@router.post("/admin/review")
def review(body: Review, user: dm.User = Depends(manage_cody), db: Session = Depends(get_db)):
    if body.action not in REVIEW_ACTIONS:
        raise HTTPException(status_code=400, detail=f"action must be one of {sorted(REVIEW_ACTIONS)}")
    row = db.get(dm.cody_messages, body.message_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Message not found")
    if body.action == "label":
        if body.intent not in nlu.intents():
            raise HTTPException(status_code=400, detail="Pick one of Cody's intents")
        row.review_status, row.reviewed_intent = "labelled", body.intent
    elif body.action == "unsupported":
        # Teaches Cody to say "I can't answer that yet" and lists the question as a wish.
        row.review_status, row.reviewed_intent = "unsupported", "unsupported"
    elif body.action == "ignore":
        row.review_status, row.reviewed_intent = "ignored", None
    else:
        row.review_status, row.reviewed_intent = None, None
    row.reviewed_by = user.id if body.action != "reset" else None
    row.reviewed_at = func.now() if body.action != "reset" else None
    db.commit()
    db.refresh(row)
    return _queue_item(row, None)


@router.get("/admin/overview")
def overview(user: dm.User = Depends(manage_cody), db: Session = Depends(get_db)):
    m = dm.cody_messages
    since = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=30)
    recent = db.query(m.intent, m.feedback).filter(m.created_at >= since).all()
    total = len(recent)
    unsure = sum(1 for i, _ in recent if i == engine.FALLBACK)
    unsupported = sum(1 for i, _ in recent if i == "unsupported")

    # Questions per week (last 8 weeks) and how many Cody answered.
    week = func.date_trunc("week", m.created_at)
    weekly_rows = (db.query(week.label("week"), func.count(m.id),
                            func.sum(case((m.intent.in_((engine.FALLBACK, "unsupported")), 0), else_=1)))
                   .filter(m.created_at >= since - datetime.timedelta(days=26)).group_by(week).order_by(week).all())
    weekly = [{"week": w.date().isoformat(), "questions": int(n), "answered": int(a or 0)} for w, n, a in weekly_rows]

    wishes = (db.query(func.lower(m.text), func.count(m.id), func.max(m.created_at))
              .filter(m.review_status == "unsupported").group_by(func.lower(m.text))
              .order_by(func.count(m.id).desc(), func.max(m.created_at).desc()).limit(50).all())

    bundle = nlu.model()
    trained = {(nlu.normalize(t), i) for t, i in bundle.get("extra", [])}
    reviewed = train.reviewed_examples(db, nlu.intents())
    untrained = len({(nlu.normalize(t), i) for t, i in reviewed} ^ trained)
    runs = db.query(dm.cody_model_runs).order_by(dm.cody_model_runs.id.desc()).limit(10).all()
    return {
        "last_30_days": {
            "questions": total,
            "answered": total - unsure - unsupported,
            "unsure": unsure,
            "unsupported": unsupported,
            "thumbs_up": sum(1 for _, f in recent if f == 1),
            "thumbs_down": sum(1 for _, f in recent if f == -1),
        },
        "to_review": db.query(func.count(m.id)).filter(m.review_status.is_(None), _needs_review()).scalar(),
        "waiting_for_training": untrained,
        "weekly": weekly,
        "wishlist": [{"text": t, "times": int(n), "last_asked": last} for t, n, last in wishes],
        "intents": [{"name": i.name, "label": i.label, "sample": i.sample} for i in nlu.intents().values()],
        "live_model": {"trained_at": bundle.get("trained_at"), "reviewed_examples": len(bundle.get("extra", []))},
        "runs": [train.serialize_run(r) for r in runs],
    }


@router.post("/admin/retrain")
def retrain(user: dm.User = Depends(manage_cody), db: Session = Depends(get_db)):
    return train.run(db, "manual", user_id=user.id)
