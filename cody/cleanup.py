"""Deletes old Cody conversations so chat logs aren't kept forever.

    python -m cody.cleanup             # delete questions older than 90 days
    python -m cody.cleanup --dry-run   # only count them

Reviewed questions (labelled, or marked "can't answer yet") are kept however old they are,
because Cody trains on them; everything else older than RETENTION_DAYS goes, then any
conversation left empty. Also runs daily from the markets worker.
"""

import argparse
import datetime as dt

from sqlalchemy.orm import Session

import database_models as dm

RETENTION_DAYS = 90
KEEP_STATUSES = ("labelled", "unsupported")


def run(db: Session, days: int = RETENTION_DAYS, dry_run: bool = False, now: dt.datetime | None = None) -> dict:
    cutoff = (now or dt.datetime.now(dt.timezone.utc)) - dt.timedelta(days=days)
    m, c = dm.cody_messages, dm.cody_conversations
    old = db.query(m).filter(m.created_at < cutoff,
                             (m.review_status.is_(None)) | (m.review_status.notin_(KEEP_STATUSES)))
    messages = old.count()
    still_used = db.query(m.conversation_fk).distinct()
    empty = db.query(c).filter(c.last_used_at < cutoff, c.id.notin_(still_used))
    if dry_run:
        return {"messages": messages, "conversations": empty.count(), "cutoff": cutoff.isoformat(), "dry_run": True}
    old.delete(synchronize_session=False)
    db.flush()
    # Recompute after deleting messages: conversations that only held old questions are now empty.
    empty = db.query(c).filter(c.last_used_at < cutoff, c.id.notin_(db.query(m.conversation_fk).distinct()))
    conversations = empty.delete(synchronize_session=False)
    db.commit()
    return {"messages": messages, "conversations": conversations, "cutoff": cutoff.isoformat()}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--dry-run", action="store_true", help="count only")
    parser.add_argument("--days", type=int, default=RETENTION_DAYS)
    args = parser.parse_args()
    from database import session

    db = session()
    try:
        print(run(db, args.days, args.dry_run))
    finally:
        db.close()


if __name__ == "__main__":
    main()
