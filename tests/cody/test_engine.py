"""Cody's answers: right article, honest about missing features, unsure questions fall back."""
from cody import engine, nlu


class User:
    full_name, username = "Asha Rao", "asha"


def ask(text):
    return engine.respond(engine.Context(text=text, user=User(), db=None))


def test_reset_profile_describes_the_real_steps():
    result = ask("i want to reset my profile what are the steps")
    text = result["answer"]["text"]
    assert result["intent"] == "how_to" and result["details"]["article"] == "profile"
    assert "Account → Users" in text and "Edit" in text
    assert result["answer"]["link"]["to"] == "/app/account"


def test_forgot_password_does_not_promise_an_email():
    text = ask("I forgot my password")["answer"]["text"]
    assert "administrator" in text and "doesn't send reset emails" in text


def test_greeting_uses_first_name():
    assert "Asha" in ask("hi")["answer"]["text"]


def test_out_of_scope_questions_are_declined_not_guessed():
    result = ask("what is the sensex today")
    assert result["intent"] == "unsupported" and "can't answer that yet" in result["answer"]["text"]


def test_low_confidence_falls_back_with_suggestions(monkeypatch):
    monkeypatch.setattr(nlu, "classify", lambda text: [("how_to", 0.3), ("greeting", 0.2), ("unsupported", 0.1)])
    result = ask("zzz")
    assert result["intent"] == engine.FALLBACK
    assert [s["label"] for s in result["answer"]["suggestions"]] == ["How do I ...?", "Say hello"]
