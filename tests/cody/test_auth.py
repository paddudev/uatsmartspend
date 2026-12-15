"""Login tokens: only an unexpired token signed with our secret identifies a user."""
import base64
import json
import time

import pytest
from fastapi import HTTPException

import auth


def test_valid_token_round_trips():
    assert auth.verify_token(auth.issue_token(42)) == 42


def test_expired_token_is_rejected():
    assert auth.verify_token(auth.issue_token(42, hours=-1)) is None


def test_forged_payload_is_rejected():
    payload, signature = auth.issue_token(42).split(".")
    forged = base64.urlsafe_b64encode(json.dumps({"uid": 1, "exp": time.time() + 3600}).encode()).decode().rstrip("=")
    assert auth.verify_token(f"{forged}.{signature}") is None


@pytest.mark.parametrize("token", ["", "abc", "a.b.c", "....", None])
def test_garbage_is_rejected(token):
    assert auth.verify_token(token) is None


class FakeUser:
    def __init__(self, id, is_active=1):
        self.id, self.is_active = id, is_active


class FakeDB:
    def __init__(self, user):
        self.user = user

    def get(self, model, pk):
        return self.user if self.user and self.user.id == pk else None


def test_current_user_needs_a_bearer_token():
    with pytest.raises(HTTPException) as err:
        auth.current_user(None, FakeDB(FakeUser(7)))
    assert err.value.status_code == 401
    with pytest.raises(HTTPException) as err:
        auth.current_user("Bearer nonsense", FakeDB(FakeUser(7)))
    assert err.value.status_code == 401


def test_current_user_comes_from_the_token():
    user = FakeUser(7)
    assert auth.current_user(f"Bearer {auth.issue_token(7)}", FakeDB(user)) is user


def test_inactive_user_is_refused():
    with pytest.raises(HTTPException) as err:
        auth.current_user(f"Bearer {auth.issue_token(7)}", FakeDB(FakeUser(7, is_active=0)))
    assert err.value.status_code == 403


def test_require_capability(monkeypatch):
    check = auth.require_capability("use_cody")
    monkeypatch.setattr(auth, "user_capabilities", lambda uid, db: {"use_cody"} if uid == 1 else set())
    assert check(FakeUser(1), None).id == 1
    with pytest.raises(HTTPException) as err:
        check(FakeUser(2), None)
    assert err.value.status_code == 403
