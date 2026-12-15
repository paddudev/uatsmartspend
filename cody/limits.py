"""Per-user limits on questions to Cody, counted from cody_messages so they hold across API
processes and restarts. Generous for a person, low enough to stop a script hammering the API."""

import datetime as dt

from fastapi import HTTPException
from sqlalchemy import func
from sqlalchemy.orm import Session

import database_models as dm

# (window, most questions allowed in it, how to say it)
LIMITS = [
    (dt.timedelta(minutes=1), 15, "15 questions a minute"),
    (dt.timedelta(days=1), 400, "400 questions a day"),
]


def check(user_id: int, db: Session, now: dt.datetime | None = None) -> None:
    """Raises 429 when the user has used up a limit."""
    now = now or dt.datetime.now(dt.timezone.utc)
    for window, most, wording in LIMITS:
        since = now - window
        used, oldest = (db.query(func.count(dm.cody_messages.id), func.min(dm.cody_messages.created_at))
                        .filter(dm.cody_messages.user_fk == user_id, dm.cody_messages.created_at >= since).one())
        if used >= most:
            oldest = oldest if oldest.tzinfo else oldest.replace(tzinfo=dt.timezone.utc)
            wait = max(1, int((oldest + window - now).total_seconds()) + 1)
            when = f"{wait} seconds" if wait < 120 else f"{wait // 60} minutes" if wait < 7200 else f"{wait // 3600} hours"
            raise HTTPException(status_code=429, headers={"Retry-After": str(wait)},
                                detail=f"You've reached Cody's limit of {wording}. Try again in about {when}.")
