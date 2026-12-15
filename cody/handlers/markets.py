"""Answers about Market Signals: today's cards, one stock, the models' win rates, and how past
signals actually turned out (market_signal_history, scored by markets.history).

Only for users whose group can open Market Signals (get_market_signals). All read-only.
"""

import datetime as dt
import difflib
import re

from sqlalchemy import func

import database_models as dm
from auth import user_capabilities
from cody import extract, nlu
from cody.engine import Context, handler, reply, suggestion
from cody.nlu import normalize
from markets.history import aware

MARKET_INTENTS = {"current_signals", "signal_detail", "model_win_rate", "best_past_signals"}
TIMEFRAMES = ("hourly", "daily", "weekly")
SIGNALS_PAGE = {"label": "Trade Signals", "to": "/app/markets/signals"}
PERFORMANCE_PAGE = {"label": "Model performance", "to": "/app/markets/performance"}
DISCLAIMER = "\n\n_Signals are model output, not investment advice._"
# Roughly how long each timeframe's hold period lasts in calendar days (12 hourly bars, 10 days, 8 weeks).
HOLD_DAYS = {"hourly": 3, "daily": 14, "weekly": 56}


# ---------- formatting ----------

def price(value: float | None) -> str:
    if value is None:
        return "–"
    whole, paise = f"{abs(value):.2f}".split(".")
    head, tail = whole[:-3], whole[-3:]
    groups = []
    while len(head) > 2:
        groups.insert(0, head[-2:])
        head = head[:-2]
    grouped = ",".join(([head] if head else []) + groups + [tail])
    return f"{'-' if value < 0 else ''}₹{grouped}.{paise}"


def pct(value: float | None, digits: int = 0) -> str:
    return "–" if value is None else f"{value * 100:.{digits}f}%"


def signed_pct(value: float | None) -> str:
    return "–" if value is None else f"{value * 100:+.1f}%"


def side(action: str) -> str:
    return "Buy" if action == "BUY" else "Short"


# ---------- details ----------

def timeframe_in(text: str) -> str | None:
    t = normalize(text)
    if re.search(r"\b(hourly|intraday|hour|hours|1h|60 ?min)\b", t):
        return "hourly"
    if re.search(r"\b(weekly|positional|long term|longer term)\b", t):
        return "weekly"
    if re.search(r"\b(daily|day|swing|today|tomorrow)\b", t):
        return "daily"
    return None


def action_in(text: str) -> str | None:
    t = normalize(text)
    if re.search(r"\b(short|shorts|shorting|sell|selling|bearish|go down|fall|falling)\b", t):
        return "SHORT"
    if re.search(r"\b(buy|buys|buying|long|bullish|go up|rise|rising)\b", t):
        return "BUY"
    return None


NAME_SUFFIXES = {"ltd", "limited", "inc", "corp", "corporation", "co"}


def _clean_name(name: str) -> str:
    """'Reliance Industries Ltd.' -> 'reliance industries'; 'Gold (per 10 g)' -> 'gold'."""
    words = normalize(re.sub(r"\(.*?\)", " ", name)).replace(".", " ").split()
    return " ".join(w for w in words if w not in NAME_SUFFIXES)


def find_instruments(ctx: Context, limit: int = 3) -> list[dm.market_instruments]:
    """Instruments named in the question: by alias, full name, symbol, or a name's distinctive first word."""
    instruments = ctx.db.query(dm.market_instruments).filter(dm.market_instruments.is_active == 1).all()
    by_symbol = {i.symbol.upper(): i for i in instruments}
    text = f" {normalize(ctx.text).replace('.', ' ')} "
    vocab = extract.vocab()
    ambiguous = {w.lower() for w in vocab.get("ambiguous_symbols") or []}
    hits: list[dm.market_instruments] = []

    def add(inst):
        if inst and inst not in hits:
            hits.append(inst)

    for alias, symbol in sorted((vocab.get("stock_aliases") or {}).items(), key=lambda kv: -len(kv[0])):
        if re.search(rf"\b{re.escape(normalize(alias))}\b", text):
            add(by_symbol.get(str(symbol).upper()))
    for inst in instruments:
        name = _clean_name(inst.name)
        if name and len(name) >= 4 and re.search(rf"\b{re.escape(name)}\b", text):
            add(inst)
    tokens = set(re.findall(r"[a-z0-9&-]+", text))
    for inst in instruments:
        symbol = inst.symbol.lower()
        if symbol in tokens and symbol not in ambiguous and len(symbol) >= 2:
            add(inst)
    if not hits:
        first_words: dict[str, list] = {}
        for inst in instruments:
            words = _clean_name(inst.name).split()
            if words and len(words[0]) >= 4:
                first_words.setdefault(words[0], []).append(inst)
        for word in tokens:
            if word in first_words and len(first_words[word]) == 1 and word not in ambiguous:
                add(first_words[word][0])
    if not hits:
        for inst in _close_spellings(text, instruments, by_symbol, ambiguous):
            add(inst)
    return hits[:limit]


def _question_words() -> set[str]:
    """Every word in Cody's example questions: never treated as a misspelt stock name."""
    words = set()
    for intent in nlu.intents().values():
        for example in [intent.sample, *intent.examples]:
            words |= set(re.findall(r"[a-z]+", example.lower()))
    return words


def _close_spellings(text: str, instruments, by_symbol, ambiguous) -> list:
    """'relaince' -> RELIANCE, 'infosis' -> INFY, 'tata motrs' -> TATAMOTORS: close spellings of a
    symbol, a nickname, or a name's first one or two words. Only words that aren't ordinary question
    words (5+ letters, or a pair of words) are tried, so "signals" can never become a stock."""
    # Later sources override earlier ones for the same spelling: a name's first word < its first two
    # words < a nickname < an exact symbol ("reliance" is RELIANCE, not every Reliance company).
    candidates: dict[str, set] = {}
    for inst in instruments:
        words = _clean_name(inst.name).split()
        if words and len(words[0]) >= 5:
            candidates.setdefault(words[0], set()).add(inst.symbol.upper())
    for inst in instruments:
        words = _clean_name(inst.name).split()
        if len(words) >= 2:
            candidates.setdefault(" ".join(words[:2]), set()).add(inst.symbol.upper())
    for alias, symbol in (extract.vocab().get("stock_aliases") or {}).items():
        if len(alias) >= 5:
            candidates[normalize(alias)] = {str(symbol).upper()}
    for inst in instruments:
        candidates[inst.symbol.lower()] = {inst.symbol.upper()}

    known = _question_words()
    words = re.findall(r"[a-z0-9&-]+", text)
    unknown = [w for w in words if w not in known and w not in ambiguous]
    tries = [w for w in unknown if len(w) >= 5]
    # Pairs with at least one unknown word: "tata motrs", "bajaj fianance".
    tries += [f"{a} {b}" for a, b in zip(words, words[1:]) if (a in unknown or b in unknown) and len(a + b) >= 7]
    found = []
    for attempt in tries:
        for match in difflib.get_close_matches(attempt, list(candidates), n=1, cutoff=0.82):
            symbols = candidates[match]
            if len(symbols) <= 3 and match not in ambiguous:     # "tata motrs": both Tata Motors companies
                for symbol in sorted(symbols):
                    inst = by_symbol.get(symbol)
                    if inst and inst not in found:
                        found.append(inst)
    return found


def has_access(ctx: Context) -> bool:
    return "get_market_signals" in user_capabilities(ctx.user.id, ctx.db)


def no_access() -> dict:
    return reply("Your user group can't open **Market Signals**, so I can't answer market questions for you. "
                 "Ask your administrator if you need access.")


def market_handler(name: str):
    """Registers a market handler that first checks the user may see Market Signals."""
    def register(fn):
        def guarded(ctx: Context) -> dict:
            return fn(ctx) if has_access(ctx) else no_access()
        guarded.__name__ = fn.__name__
        handler(name)(guarded)
        return fn
    return register


# ---------- current cards ----------

def _rank(sig: dm.market_signals) -> float:
    return float((sig.technicals or {}).get("rank") or sig.confidence or 0)


def _card_row(sig, inst) -> list:
    won = (sig.technicals or {}).get("backtest_win_rate")
    return [f"{inst.symbol}", side(sig.action), sig.tier.capitalize(), price(sig.entry), price(sig.stop_loss),
            price(sig.target), f"{sig.risk_reward:.1f}", pct(won)]


CARD_COLUMNS = ["Stock", "Side", "Tier", "Entry", "Stop", "Target", "R:R", "Won (similar)"]


def _freshness(cards) -> str:
    now = dt.datetime.now(dt.timezone.utc)
    newest = max(aware(s.generated_at) for s, _ in cards)
    stale = any(s.is_stale for s, _ in cards)
    expired = all(aware(s.valid_until) < now for s, _ in cards)
    note = f"Scanned {newest.astimezone(dt.timezone(dt.timedelta(hours=5, minutes=30))):%d %b, %H:%M} IST."
    if stale:
        note += " ⚠ The last scan couldn't get fresh prices, so these cards may be out of date."
    elif expired:
        note += " These cards have passed their valid-until time; a fresh scan is due."
    return note


@market_handler("current_signals")
def current_signals(ctx: Context) -> dict:
    timeframe = timeframe_in(ctx.text) or "daily"
    action = action_in(ctx.text)
    strong_only = bool(re.search(r"\bstrong\b", normalize(ctx.text)))
    ctx.details |= {"timeframe": timeframe, "action": action, "strong_only": strong_only}
    q = (ctx.db.query(dm.market_signals, dm.market_instruments)
         .join(dm.market_instruments, dm.market_instruments.id == dm.market_signals.instrument_fk)
         .filter(dm.market_signals.timeframe == timeframe))
    if action:
        q = q.filter(dm.market_signals.action == action)
    cards = q.all()
    what = f"{side(action).lower()} " if action else ""
    if not cards:
        return reply(f"There are no {timeframe} {what}signals right now. The scanner may not have run yet.",
                     link=SIGNALS_PAGE, suggestions=_other_timeframes(timeframe))
    strong = sorted([c for c in cards if c[0].tier == "strong"], key=lambda c: -_rank(c[0]))
    watch = sorted([c for c in cards if c[0].tier != "strong"], key=lambda c: -_rank(c[0]))
    if strong:
        text = f"**{len(strong)} strong {timeframe} {what}signal{'s' if len(strong) != 1 else ''}** right now"
        text += f", plus {len(watch)} on the watchlist." if watch and not strong_only else "."
        shown = strong[:8] if strong_only else (strong + watch)[:8]
    else:
        text = (f"**No strong {timeframe} {what}signals right now**: none passed the model's back-test bar. "
                f"{len(watch)} setup{'s are' if len(watch) != 1 else ' is'} on the watchlist; the top ones:")
        shown = watch[:5]
    table = {"columns": CARD_COLUMNS, "rows": [_card_row(s, i) for s, i in shown]}
    text += f"\n\n{_freshness(cards)} “Won (similar)” is how often similar past setups hit the target first."
    return reply(text + DISCLAIMER, table=table, link=SIGNALS_PAGE,
                 suggestions=[suggestion(f"Tell me about {shown[0][1].symbol}", f"About {shown[0][1].symbol}")] + _other_timeframes(timeframe)[:2])


def _other_timeframes(current: str) -> list[dict]:
    return [suggestion(f"Any {tf} signals?", f"{tf.capitalize()} signals") for tf in TIMEFRAMES if tf != current]


@market_handler("signal_detail")
def signal_detail(ctx: Context) -> dict:
    found = find_instruments(ctx)
    if not found and ctx.followup and ctx.previous:
        symbols = ctx.previous.get("details", {}).get("symbols", [])
        found = ctx.db.query(dm.market_instruments).filter(dm.market_instruments.symbol.in_(symbols)).all()
    if not found:
        return reply("Which stock or commodity? Name it by symbol or company, e.g. “What about RELIANCE?” or "
                     "“Any signal on Infosys?”", suggestions=[suggestion("Any strong buy signals today?")])
    ctx.details["symbols"] = [i.symbol for i in found]
    parts, rows = [], []
    for inst in found:
        cards = (ctx.db.query(dm.market_signals).filter(dm.market_signals.instrument_fk == inst.id)
                 .order_by(dm.market_signals.timeframe).all())
        label = f"**{inst.symbol}** ({re.sub(r'\s*\(.*?\)', '', inst.name)})"
        if cards:
            desc = ", ".join(f"{c.tier} {side(c.action).lower()} on {c.timeframe}" for c in cards)
            parts.append(f"{label}: {desc}.")
            for c in cards:
                tech = c.technicals or {}
                rows.append([inst.symbol, c.timeframe, side(c.action), c.tier.capitalize(), price(c.entry), price(c.stop_loss),
                             price(c.target), f"{c.risk_reward:.1f}", pct(tech.get("backtest_win_rate"))])
                if c.reasons:
                    parts.append(f"  Why ({c.timeframe}): " + "; ".join(str(r) for r in c.reasons[:3]) + ".")
        else:
            parts.append(f"{label}: no signal on any timeframe right now.")
        past = (ctx.db.query(dm.market_signal_history).filter(dm.market_signal_history.instrument_fk == inst.id,
                                                              dm.market_signal_history.outcome.in_(("win", "loss", "timeout")))
                .order_by(dm.market_signal_history.generated_at.desc()).limit(5).all())
        if past:
            record = ", ".join(f"{h.generated_at:%d %b} {side(h.action).lower()} {h.timeframe}: {h.outcome} ({signed_pct(h.return_pct)})" for h in past)
            parts.append(f"  Past signals: {record}.")
    table = {"columns": ["Stock", "Timeframe", "Side", "Tier", "Entry", "Stop", "Target", "R:R", "Won (similar)"], "rows": rows} if rows else None
    return reply("\n\n".join(parts) + DISCLAIMER, table=table, link=SIGNALS_PAGE)


# ---------- model results ----------

def _latest_runs(ctx: Context) -> dict[str, dm.market_model_runs]:
    runs = {}
    for run in ctx.db.query(dm.market_model_runs).order_by(dm.market_model_runs.id.desc()).all():
        runs.setdefault(run.timeframe, run)
    return runs


def _live_record(ctx: Context, timeframe: str | None = None, since: dt.datetime | None = None) -> dict:
    H = dm.market_signal_history
    q = ctx.db.query(H.tier, H.outcome, func.count(H.id)).filter(H.outcome.in_(("win", "loss", "timeout")))
    if timeframe:
        q = q.filter(H.timeframe == timeframe)
    if since:
        q = q.filter(H.generated_at >= since)
    out = {"strong": {"win": 0, "total": 0}, "watchlist": {"win": 0, "total": 0}}
    for tier, outcome, n in q.group_by(H.tier, H.outcome).all():
        bucket = out.setdefault(tier, {"win": 0, "total": 0})
        bucket["total"] += n
        bucket["win"] += n if outcome == "win" else 0
    return out


@market_handler("model_win_rate")
def model_win_rate(ctx: Context) -> dict:
    runs = _latest_runs(ctx)
    if not runs:
        return reply("The market models haven't been trained yet, so there's no win rate to report.", link=PERFORMANCE_PAGE)
    asked = timeframe_in(ctx.text)
    ctx.details["timeframe"] = asked
    rows, lines = [], []
    for tf in TIMEFRAMES:
        run = runs.get(tf)
        if not run or (asked and tf != asked):
            continue
        for key in ("buy", "short"):
            s = (run.metrics or {}).get(key) or {}
            label = f"{tf.capitalize()} {key}"
            if s.get("threshold") is None:
                rows.append([label, "no strong rule", "–", "–", pct(s.get("base_win_rate"), 1)])
                continue
            rows.append([label, pct(s.get("win_rate"), 1), f"{s.get('signals', 0):,}",
                         f"{s.get('calls_per_month') or 0:.1f}", pct(s.get("base_win_rate"), 1)])
            lines.append(f"**{label}**: strong calls won **{pct(s.get('win_rate'), 1)}** of {s.get('signals', 0):,} back-tested "
                         f"calls (every setup: {pct(s.get('base_win_rate'), 1)}; break-even {pct(s.get('break_even_win_rate'), 1)}).")
    live = _live_record(ctx, asked)
    strong = live.get("strong", {"win": 0, "total": 0})
    if strong["total"]:
        lines.append(f"**Live so far** ({asked or 'all timeframes'}): strong signals won {strong['win']} of {strong['total']} "
                     f"({strong['win'] / strong['total']:.0%}).")
    else:
        lines.append("No strong signal has finished its hold period since tracking began, so there's no live win rate yet.")
    trained = max(r.trained_at for tf, r in runs.items() if not asked or tf == asked)
    text = "\n\n".join(lines) + f"\n\n_Back-test figures are out-of-sample; models trained {trained:%d %b %Y}._"
    return reply(text + DISCLAIMER, table={"columns": ["Model", "Strong win rate", "Back-test calls", "Calls / month", "Every setup"],
                                            "rows": rows}, link=PERFORMANCE_PAGE)


# ---------- how past signals turned out ----------

@market_handler("best_past_signals")
def best_past_signals(ctx: Context) -> dict:
    H, I = dm.market_signal_history, dm.market_instruments
    periods = extract.periods(ctx.text, ctx.today)
    period = periods[0] if periods else extract.periods("last 3 months", ctx.today)[0]
    ctx.details["periods"] = [period.as_dict()]
    timeframe = timeframe_in(ctx.text)
    action = action_in(ctx.text)
    worst = bool(re.search(r"\b(worst|lowest|biggest loss|most loss|lost the most)\b", normalize(ctx.text)))
    start = dt.datetime.combine(period.start, dt.time.min, dt.timezone.utc)
    end = dt.datetime.combine(period.end, dt.time.max, dt.timezone.utc)
    q = (ctx.db.query(H, I).join(I, I.id == H.instrument_fk)
         .filter(H.generated_at >= start, H.generated_at <= end, H.outcome.in_(("win", "loss", "timeout"))))
    if timeframe:
        q = q.filter(H.timeframe == timeframe)
    if action:
        q = q.filter(H.action == action)
    scored = q.all()
    n = extract.top_n(ctx.text)
    if scored:
        scored.sort(key=lambda hi: (hi[0].return_pct or 0), reverse=not worst)
        top = scored[:n]
        best, inst = top[0]
        verb = "worst" if worst else "most profitable"
        text = (f"Of the {len(scored)} signals tracked in **{period.label}**, the {verb} was **{inst.symbol}**: a "
                f"{best.tier} {side(best.action).lower()} on {best.timeframe} from {best.generated_at:%d %b %Y}, "
                f"which {'hit its target' if best.outcome == 'win' else 'hit its stop' if best.outcome == 'loss' else 'timed out'} "
                f"for **{signed_pct(best.return_pct)}** ({best.r_multiple:+.1f}R).")
        record = _live_record(ctx, timeframe, start)
        parts = [f"{tier}: {r['win']} of {r['total']} won" for tier, r in record.items() if r["total"]]
        if parts:
            text += " Record in this period: " + "; ".join(parts) + "."
        table = {"columns": ["Stock", "Timeframe", "Side", "Tier", "Signal date", "Result", "Return", "R"],
                 "rows": [[i.symbol, h.timeframe, side(h.action), h.tier.capitalize(), f"{h.generated_at:%d %b %Y}",
                           h.outcome.capitalize(), signed_pct(h.return_pct), f"{h.r_multiple:+.1f}"] for h, i in top]}
        return reply(text + "\n\n_Returns are per share from the card's entry price, before costs._" + DISCLAIMER,
                     table=table, link=SIGNALS_PAGE)
    return _no_history_yet(ctx, period)


def _no_history_yet(ctx: Context, period) -> dict:
    """No signal has been scored in the period: say why, when results will come, and give back-test figures."""
    H = dm.market_signal_history
    first, waiting = ctx.db.query(func.min(H.generated_at), func.count(H.id)).filter(H.outcome.is_(None)).one()
    tracked_since = ctx.db.query(func.min(H.generated_at)).scalar()
    lines = []
    if tracked_since is None:
        lines.append("I don't have any past signals yet: tracking starts with the next market scan.")
    else:
        lines.append(f"No tracked signal from **{period.label}** has finished yet. I've kept every card since "
                     f"**{tracked_since:%d %b %Y}**, and each is scored once its hold period ends "
                     f"(about {HOLD_DAYS['hourly']} days for hourly, {HOLD_DAYS['daily']} for daily, "
                     f"{HOLD_DAYS['weekly']} for weekly).")
        if waiting:
            pending = ctx.db.query(H.timeframe, func.min(H.generated_at)).filter(H.outcome.is_(None)).group_by(H.timeframe).all()
            soonest = min(aware(started) + dt.timedelta(days=HOLD_DAYS[tf]) for tf, started in pending).date()
            plural = "s are" if waiting != 1 else " is"
            if soonest > ctx.today:
                when = f"the first results should be in around **{soonest:%d %b %Y}**"
            else:
                when = "the first are due now"
            lines.append(f"{waiting} signal{plural} waiting; {when}. Signals are scored on weekdays at 16:45 "
                         "by the markets worker, once it has fetched the newer prices.")
    runs = _latest_runs(ctx)
    backtest = []
    for tf in TIMEFRAMES:
        s = ((runs.get(tf) or dm.market_model_runs(metrics={})).metrics or {}).get("buy") or {}
        if s.get("threshold") is not None:
            backtest.append([f"{tf.capitalize()} buy", pct(s.get("win_rate"), 1), f"{s.get('avg_r') or 0:+.2f}R", f"{s.get('signals', 0):,}"])
    if backtest:
        lines.append("Until then, this is how the strong calls did in the **back-test** (not real results):")
    return reply("\n\n".join(lines) + DISCLAIMER,
                 table={"columns": ["Model", "Won", "Average profit", "Calls"], "rows": backtest} if backtest else None,
                 link=PERFORMANCE_PAGE, suggestions=[suggestion("Any strong buy signals today?")])
