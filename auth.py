"""Signed login tokens and the dependencies that check them.

POST /login returns a token alongside the user; the frontend sends it back as
`Authorization: Bearer <token>`. Endpoints that read a user's own data take the user from
`current_user` (the verified token), never from a user id the page sends.

A token is base64url(JSON {"uid", "exp"}) + "." + base64url(HMAC-SHA256 of that part), keyed by
SESSION_SECRET. Without SESSION_SECRET a random secret is created once in keys/session_secret
(fine for development; set SESSION_SECRET in production).
"""

import base64
import hashlib
import hmac
import json
import os
import secrets
import time
from pathlib import Path

from fastapi import Depends, Header, HTTPException
from sqlalchemy.orm import Session

import database_models
from database import session
from secure_payload import IS_PRODUCTION

TOKEN_HOURS = 12
SECRET_FILE = Path(__file__).resolve().parent / "keys" / "session_secret"


def _load_secret() -> bytes:
    value = os.environ.get("SESSION_SECRET")
    if value:
        return value.encode()
    if IS_PRODUCTION:
        raise RuntimeError("SESSION_SECRET must be set in production")
    if not SECRET_FILE.exists():
        SECRET_FILE.parent.mkdir(parents=True, exist_ok=True)
        SECRET_FILE.write_text(secrets.token_hex(32))
    return SECRET_FILE.read_text().strip().encode()


_SECRET = _load_secret()


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def _sign(body: str) -> str:
    return _b64(hmac.new(_SECRET, body.encode(), hashlib.sha256).digest())


def issue_token(user_id: int, hours: float = TOKEN_HOURS) -> str:
    body = _b64(json.dumps({"uid": user_id, "exp": int(time.time() + hours * 3600)}, separators=(",", ":")).encode())
    return f"{body}.{_sign(body)}"


def verify_token(token: str | None) -> int | None:
    """The user id in a valid, unexpired token; None otherwise."""
    if not isinstance(token, str):
        return None
    try:
        body, signature = token.split(".")
        if not hmac.compare_digest(signature, _sign(body)):
            return None
        payload = json.loads(_unb64(body))
        if payload["exp"] < time.time():
            return None
        return int(payload["uid"])
    except (ValueError, KeyError, TypeError):
        return None


def get_db():
    db = session()
    try:
        yield db
    finally:
        db.close()


def current_user(authorization: str | None = Header(default=None), db: Session = Depends(get_db)) -> database_models.User:
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(status_code=401, detail="Sign in again: missing session token")
    user_id = verify_token(authorization[7:].strip())
    user = db.get(database_models.User, user_id) if user_id is not None else None
    if user is None:
        raise HTTPException(status_code=401, detail="Sign in again: session expired or invalid")
    if not user.is_active:
        raise HTTPException(status_code=403, detail="User is deactivated")
    return user


def user_capabilities(user_id: int, db: Session) -> set[str]:
    user = db.get(database_models.User, user_id)
    if not user or not user.usergroup_fk:
        return set()
    group = db.get(database_models.usergroup, user.usergroup_fk)
    ids = ((group.capabilitymaster_fk or {}).get("capability_ids", [])) if group else []
    if not ids:
        return set()
    return {r.name for r in db.query(database_models.capabilitymaster).filter(database_models.capabilitymaster.id.in_(ids)).all()}


def require_capability(name: str):
    """Dependency: the signed-in user, provided their group has capability `name`."""
    def check(user: database_models.User = Depends(current_user), db: Session = Depends(get_db)) -> database_models.User:
        if name not in user_capabilities(user.id, db):
            raise HTTPException(status_code=403, detail=f"{name} capability required")
        return user
    return check
