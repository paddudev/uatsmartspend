"""Turns a question into Cody's answer: classify the intent, then run that intent's handler.

A handler gets a Context and returns an answer dict:
    {"text": markdown, "table": {"columns": [...], "rows": [[...]]} | None,
     "link": {"label", "to"} | None, "suggestions": [{"label", "text"}]}
Handlers only read data, and only the signed-in user's (ctx.user comes from the login token).
To add a kind of question: add an intent YAML (cody/intents) and a handler registered here.
"""

import datetime as dt
import re
from dataclasses import dataclass, field
from typing import Callable

from sqlalchemy.orm import Session

import database_models
from cody import extract, help_search, nlu

FALLBACK = "fallback"          # intent recorded when Cody wasn't confident enough to answer


@dataclass
class Context:
    text: str
    user: database_models.User
    db: Session
    details: dict = field(default_factory=dict)
    previous: dict | None = None        # the previous turn: {"intent", "details"}
    today: dt.date = field(default_factory=dt.date.today)
    intent: str | None = None
    followup: bool = False              # a short follow-up ("and 2024?") reusing the previous question


Handler = Callable[[Context], dict]
HANDLERS: dict[str, Handler] = {}


def handler(name: str):
    def register(fn: Handler) -> Handler:
        HANDLERS[name] = fn
        return fn
    return register


def reply(text: str, table: dict | None = None, link: dict | None = None, suggestions: list | None = None) -> dict:
    return {"text": text, "table": table, "link": link, "suggestions": suggestions or []}


def suggestion(text: str, label: str | None = None) -> dict:
    return {"label": label or text, "text": text}


STARTERS = [
    suggestion("Which category was highest this year?"),
    suggestion("How much did I spend last month?"),
    suggestion("How do I reset my profile?"),
]


def _first_name(user) -> str:
    return (user.full_name or user.username or "there").split()[0]


@handler("greeting")
def greeting(ctx: Context) -> dict:
    return reply(f"Hi {_first_name(ctx.user)}! I'm **Cody**, your SmartSpend assistant. "
                 "Ask me about your spending, or how to do something in SmartSpend.", suggestions=STARTERS)


@handler("thanks")
def thanks(ctx: Context) -> dict:
    return reply("You're welcome! Anything else?")


@handler("goodbye")
def goodbye(ctx: Context) -> dict:
    return reply(f"Bye, {_first_name(ctx.user)}! I'm here on the right whenever you need me.")


@handler("capabilities")
def capabilities(ctx: Context) -> dict:
    return reply(
        "I'm **Cody**, SmartSpend's built-in assistant. I run inside SmartSpend and never send your "
        "questions to an outside service.\n\n"
        "**Your money:** your top category, spending by category, totals and savings, spending on one "
        "category, month-by-month trends, your biggest purchases, and comparisons such as 2025 vs 2024. "
        "Name a period like “2025”, “last month”, “March”, “Q1” or “FY 2024-25”.\n\n"
        "**Markets** (if you can open Market Signals): today's signals, one stock's card, how often "
        "the models win, and how past signals actually turned out.\n\n"
        "**How-to:** your profile, transactions, bill upload, reports, categories, access and the "
        "Market Signal page.\n\n"
        "When I can't answer something I note it, so I can learn it later.",
        suggestions=STARTERS)


@handler("how_to")
def how_to(ctx: Context) -> dict:
    found = help_search.index().search(ctx.text)
    if not found or found[0][1] < help_search.MIN_SCORE:
        topics = [suggestion(f"How to {a.title[0].lower()}{a.title[1:]}", a.title) for a in help_search.index().articles[:6]]
        return reply("I couldn't find a help article for that. These are the topics I can explain:",
                     suggestions=topics)
    article, score = found[0]
    ctx.details["article"] = article.slug
    ctx.details["article_score"] = round(score, 3)
    related = [suggestion(f"How to {a.title[0].lower()}{a.title[1:]}", a.title)
               for a, s in found[1:] if s >= help_search.MIN_SCORE and s >= score * 0.6]
    return reply(f"**{article.title}**\n\n{article.body}", link=article.link, suggestions=related)


@handler("unsupported")
def unsupported(ctx: Context) -> dict:
    return reply("I can't answer that yet. I can answer questions about your spending and income, SmartSpend's "
                 "market signals, and how to use SmartSpend.\n\n"
                 "I've noted your question so I can learn to answer it.",
                 suggestions=[suggestion("What can you do?")])


def fallback(ctx: Context, ranked: list[tuple[str, float]]) -> dict:
    intents = nlu.intents()
    guesses = [suggestion(intents[name].sample, intents[name].label)
               for name, _ in ranked if name in intents and name != "unsupported"][:3]
    return reply("Sorry, I'm not sure what you mean. Did you want one of these?", suggestions=guesses)


FOLLOWUP_START = re.compile(r"^(and|what about|how about|same for|same|also|now|then|ok|okay|for|in|only)\b")


def followup_intent(ctx: Context) -> str | None:
    """The intent of a short follow-up that only changes a detail of the previous data question
    ("and 2024?", "what about Dine Out", "and weekly?", "what about TCS"); None otherwise."""
    from cody.handlers.markets import MARKET_INTENTS, find_instruments, timeframe_in
    from cody.handlers.spending import SPENDING_INTENTS, all_category_names

    previous = (ctx.previous or {}).get("intent")
    if previous not in SPENDING_INTENTS and previous not in MARKET_INTENTS:
        return None
    text = nlu.normalize(ctx.text)
    if len(text.split()) > 6 or not (FOLLOWUP_START.match(text) or len(text.split()) <= 3):
        return None
    if previous in SPENDING_INTENTS:
        if extract.periods(text, ctx.today) or extract.categories(text, all_category_names(ctx)):
            return previous
        return None
    if find_instruments(ctx):
        return "signal_detail"           # "what about TCS?" after any market question
    if timeframe_in(text) or extract.periods(text, ctx.today):
        return previous
    return None


def respond(ctx: Context) -> dict:
    """Answers one question: {"answer", "intent", "confidence", "details"}."""
    followup = followup_intent(ctx)
    if followup:
        intent, confidence = followup, 1.0
        ctx.followup = True
        ctx.details["followup"] = True
    else:
        ranked = nlu.classify(ctx.text)
        intent, confidence = ranked[0]
        if confidence < nlu.MIN_CONFIDENCE:
            return {"answer": fallback(ctx, ranked), "intent": FALLBACK, "confidence": confidence, "details": ctx.details}
        if intent == "current_signals":
            from cody.handlers.markets import find_instruments

            if find_instruments(ctx):
                intent = "signal_detail"      # "any buy on Infosys?" is about that stock, not the whole list
                ctx.details["routed_by_instrument"] = True
    ctx.intent = intent
    spec = nlu.intents()[intent]
    answer = HANDLERS[spec.handler](ctx)
    return {"answer": answer, "intent": intent, "confidence": confidence, "details": ctx.details}


# Registers the data handlers (they import this module, so this comes last).
from cody.handlers import markets, spending  # noqa: E402,F401
