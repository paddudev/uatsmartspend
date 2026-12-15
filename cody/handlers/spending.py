"""Answers about the signed-in user's own spending and income.

Every query here is read-only and filtered on ctx.user.id (the user from the login token).
A transaction counts as income when its category's transaction type (commonmaster) is "Gains";
everything else, including uncategorised entries, counts as spending, as on the category report.
"""

import calendar
import datetime as dt
import re
from collections import defaultdict

from sqlalchemy import func

import database_models as dm
from cody import extract
from cody.engine import Context, handler, reply, suggestion

INCOME_TYPE = "gains"
UNCATEGORISED = "Uncategorised"
REPORT_PATH = "/app/reports/category-wise-transactions"
REPORT_MAX_MONTHS = 6          # the category report refuses longer ranges
# "spent on X" where X matched no category: ask which one rather than report the overall total.
ASKS_ABOUT_SOMETHING = re.compile(r"\b(?:spen[dt]|spending|paid|pay|cost|costs)\s+(?:on|for|towards)\s+(?:my\s+|the\s+)?([a-z]+)")
NOT_A_THING = {"this", "last", "the", "a", "an", "each", "every", "all", "year", "month", "week", "today", "yesterday",
               "average", "total", "in", "so", "q1", "q2", "q3", "q4", "fy", "it", "that", "things", "stuff", "everything"}
SPENDING_INTENTS = {"spending_top_category", "spending_by_category", "spending_total", "spending_trend",
                    "top_transactions", "compare_periods"}


# ---------- formatting ----------

def inr(amount: float) -> str:
    """₹1,24,500 (Indian digit grouping; paise only below ₹100)."""
    negative, amount = amount < 0, abs(amount)
    whole = int(round(amount)) if amount >= 100 or float(amount).is_integer() else None
    if whole is None:
        text = f"{amount:,.2f}"
    else:
        digits = str(whole)
        head, tail = digits[:-3], digits[-3:]
        groups = []
        while len(head) > 2:
            groups.insert(0, head[-2:])
            head = head[:-2]
        text = ",".join(([head] if head else []) + groups + [tail]) if head or groups else tail
    return f"{'-' if negative else ''}₹{text}"


def pct(part: float, whole: float) -> str:
    return f"{part / whole * 100:.0f}%" if whole else "–"


def words(kind: str) -> dict:
    return {"income": {"noun": "income", "verb": "earned", "did": "earned"},
            "expense": {"noun": "spending", "verb": "spent", "did": "spent"}}[kind]


# ---------- details: period, categories, kind ----------

def all_category_names(ctx: Context) -> list[str]:
    return [n for (n,) in ctx.db.query(dm.categorymaster.name).all()]


def resolve_periods(ctx: Context, default: str) -> list[extract.Period]:
    found = extract.periods(ctx.text, ctx.today)
    if not found and ctx.followup and ctx.previous:
        found = [extract.Period.from_dict(p) for p in ctx.previous.get("details", {}).get("periods", [])]
    if not found:
        found = extract.periods(default, ctx.today)
        ctx.details["period_defaulted"] = True
    ctx.details["periods"] = [p.as_dict() for p in found]
    return found


def resolve_categories(ctx: Context) -> list[str]:
    found = extract.categories(ctx.text, all_category_names(ctx))
    if not found and ctx.followup and ctx.previous:
        found = ctx.previous.get("details", {}).get("categories", [])
    if found:
        ctx.details["categories"] = found
    return found


def resolve_products(ctx: Context, categories: list[str]) -> list[str]:
    """Products named in the question; only looked for when no category was named."""
    if categories:
        return []
    names = [n for (n,) in ctx.db.query(dm.productsandservices.name).all()]
    found = extract.products(ctx.text, names)
    if not found and ctx.followup and ctx.previous:
        found = ctx.previous.get("details", {}).get("products", [])
    if found:
        ctx.details["products"] = found
    return found


def asks_about_unknown_thing(ctx: Context) -> str | None:
    """The word after "spent on ..." when it matched no category or product."""
    m = ASKS_ABOUT_SOMETHING.search(ctx.text.lower())
    if m and m.group(1) not in NOT_A_THING and m.group(1) not in extract.MONTHS:
        return m.group(1)
    return None


def resolve_kind(ctx: Context) -> str:
    kind = extract.kind(ctx.text)
    if kind == "expense" and ctx.followup and ctx.previous:
        kind = ctx.previous.get("details", {}).get("kind", kind)
    ctx.details["kind"] = kind
    return kind


def defaulted_note(ctx: Context, period: extract.Period) -> str:
    if ctx.details.get("period_defaulted"):
        return f"\n\n_No period given, so I used **{period.label}**. Ask e.g. “…in 2025” or “…last month” for another._"
    return ""


# ---------- data ----------

def transactions(ctx: Context, period: extract.Period, categories: list[str] | None = None,
                 products: list[str] | None = None):
    """(amount, date, category, kind, item) for the user's transactions in the period."""
    q = (ctx.db.query(dm.transactions.amount, dm.transactions.transaction_date, dm.categorymaster.name,
                      dm.commonmaster.name, dm.productsandservices.name, dm.transactions.note)
         .outerjoin(dm.categorymaster, dm.categorymaster.id == dm.transactions.categorymaster_fk)
         .outerjoin(dm.commonmaster, dm.commonmaster.id == dm.categorymaster.commonmaster_fk)
         .outerjoin(dm.productsandservices, dm.productsandservices.id == dm.transactions.products_services_fk)
         .filter(dm.transactions.userid_fk == ctx.user.id,
                 dm.transactions.transaction_date >= period.start.isoformat(),
                 dm.transactions.transaction_date <= period.end.isoformat()))
    if categories:
        q = q.filter(dm.categorymaster.name.in_(categories))
    if products:
        q = q.filter(dm.productsandservices.name.in_(products))
    rows = []
    for amount, date, category, type_name, product, note in q.all():
        kind = "income" if (type_name or "").strip().lower() == INCOME_TYPE else "expense"
        rows.append({"amount": float(amount or 0), "date": date, "category": category or UNCATEGORISED,
                     "kind": kind, "item": product or note or "–"})
    return rows


def by_category(rows: list[dict], kind: str) -> list[tuple[str, float]]:
    totals = defaultdict(float)
    for r in rows:
        if r["kind"] == kind:
            totals[r["category"]] += r["amount"]
    return sorted(totals.items(), key=lambda kv: -kv[1])


def total(rows: list[dict], kind: str) -> float:
    return sum(r["amount"] for r in rows if r["kind"] == kind)


def months_covered(ctx: Context, period: extract.Period) -> float:
    """Months in the period that the user's records cover (from their first transaction, up to today)."""
    span = data_span(ctx)
    start = max(period.start, dt.date.fromisoformat(span[0])) if span else period.start
    end = min(period.end, ctx.today)
    return max(0.0, ((end - start).days + 1) / 30.44)


def data_span(ctx: Context) -> tuple[str, str] | None:
    lo, hi = (ctx.db.query(func.min(dm.transactions.transaction_date), func.max(dm.transactions.transaction_date))
              .filter(dm.transactions.userid_fk == ctx.user.id).one())
    return (lo, hi) if lo else None


def nothing_found(ctx: Context, period: extract.Period, kind: str, categories: list[str] | None = None) -> dict:
    what = f"{words(kind)['noun']} on {', '.join(categories)}" if categories else words(kind)["noun"]
    span = data_span(ctx)
    if not span:
        return reply("You haven't recorded any transactions yet. Add one from **Transaction → Transactions**, "
                     "or upload a bill, and I can start answering.",
                     link={"label": "Transactions", "to": "/app/transaction"})
    first, last = (dt.date.fromisoformat(d) for d in span)
    hint = f"Your transactions run from **{first:%d %b %Y}** to **{last:%d %b %Y}**."
    suggestions = [suggestion(f"How much did I spend in {last:%B %Y}?"), suggestion("What is my spending by category this year?")]
    return reply(f"I found no {what} in **{period.label}** ({period.start:%d %b %Y} – {period.end:%d %b %Y}). {hint}"
                 + defaulted_note(ctx, period), suggestions=suggestions)


def report_link(period: extract.Period) -> dict:
    if period.start.year > 2000 and period.end <= extract.add_months(period.start, REPORT_MAX_MONTHS):
        return {"label": "Category Wise Transactions", "to": f"{REPORT_PATH}?from={period.start}&to={period.end}"}
    return {"label": "Category Wise Transactions", "to": REPORT_PATH}


def category_table(ranked: list[tuple[str, float]], whole: float, limit: int | None = None) -> dict:
    rows = [[name, inr(amount), pct(amount, whole)] for name, amount in ranked[:limit]]
    return {"columns": ["Category", "Amount", "Share"], "rows": rows}


# ---------- handlers ----------

@handler("spending_top_category")
def top_category(ctx: Context) -> dict:
    period = resolve_periods(ctx, "this year")[0]
    kind = "income" if resolve_kind(ctx) == "income" else "expense"
    rows = transactions(ctx, period)
    ranked = by_category(rows, kind)
    if not ranked:
        return nothing_found(ctx, period, kind)
    whole = total(rows, kind)
    lowest = extract.ascending(ctx.text)
    order = list(reversed(ranked)) if lowest else ranked
    name, amount = order[0]
    rank_word = "lowest" if lowest else "highest"
    others = ", ".join(f"{n} ({inr(a)})" for n, a in order[1:3])
    text = (f"**{name}** was your {rank_word} {words(kind)['noun']} category in **{period.label}**: "
            f"**{inr(amount)}**, {pct(amount, whole)} of the {inr(whole)} you {words(kind)['verb']}.")
    if others:
        text += f" {'Next' if not lowest else 'Then'}: {others}."
    return reply(text + defaulted_note(ctx, period), table=category_table(order, whole, 5), link=report_link(period),
                 suggestions=[suggestion(f"How much did I spend on {name} each month?" if kind == "expense" else f"Show my income by category for {period.label}"),
                              suggestion(f"Compare {period.label} with the period before", "Compare with the period before")])


@handler("spending_by_category")
def breakdown(ctx: Context) -> dict:
    period = resolve_periods(ctx, "this year")[0]
    kind = "income" if resolve_kind(ctx) == "income" else "expense"
    rows = transactions(ctx, period)
    ranked = by_category(rows, kind)
    if not ranked:
        return nothing_found(ctx, period, kind)
    whole = total(rows, kind)
    table = category_table(ranked, whole)
    table["rows"].append(["Total", inr(whole), "100%"])
    return reply(f"Your {words(kind)['noun']} by category in **{period.label}** ({len(ranked)} categories, {inr(whole)} in all):"
                 + defaulted_note(ctx, period), table=table, link=report_link(period),
                 suggestions=[suggestion(f"Show my monthly {words(kind)['noun']} trend for {period.label}", "Month by month")])


@handler("spending_total")
def totals(ctx: Context) -> dict:
    period = resolve_periods(ctx, "this year")[0]
    kind = resolve_kind(ctx)
    categories = resolve_categories(ctx)
    products = resolve_products(ctx, categories)
    if not categories and not products:
        unknown = asks_about_unknown_thing(ctx)
        if unknown:
            return ask_for_category(ctx, period, unknown)
    rows = transactions(ctx, period, categories or None, products or None)
    if kind == "net" and not (categories or products):
        income, spent = total(rows, "income"), total(rows, "expense")
        if not rows:
            return nothing_found(ctx, period, "expense")
        net = income - spent
        verdict = f"you saved **{inr(net)}** ({pct(net, income)} of income)" if net >= 0 else f"you spent **{inr(-net)}** more than you earned"
        return reply(f"In **{period.label}** you earned **{inr(income)}** and spent **{inr(spent)}**, so {verdict}."
                     + defaulted_note(ctx, period),
                     table={"columns": ["", "Amount"], "rows": [["Income", inr(income)], ["Spending", inr(spent)], ["Net", inr(net)]]},
                     link=report_link(period))
    if kind == "net":
        kind = "expense"
    if categories:
        # A category decides the kind: "Salary" is income even when asked "how much on salary".
        kinds = {r["kind"] for r in rows}
        if len(kinds) == 1:
            kind = kinds.pop()
    selected = [r for r in rows if r["kind"] == kind]
    if not selected:
        return nothing_found(ctx, period, kind, categories or products)
    amount = sum(r["amount"] for r in selected)
    months = months_covered(ctx, period)
    named = categories or products
    subject = f"on **{', '.join(named)}**" if named else ""
    text = f"You {words(kind)['verb']} **{inr(amount)}** {subject} in **{period.label}** across {len(selected)} transaction{'s' if len(selected) != 1 else ''}"
    text = text.replace("  ", " ")
    if months >= 2:
        text += f", about {inr(amount / months)} a month"
    text += "."
    table = None
    if categories and len(by_category(selected, kind)) > 1:
        table = category_table(by_category(selected, kind), amount)
    elif not named:
        whole_other = total(rows, "income" if kind == "expense" else "expense")
        if whole_other:
            other = "income" if kind == "expense" else "spending"
            text += f" Your {other} in the same period was {inr(whole_other)}."
    return reply(text + defaulted_note(ctx, period), table=table, link=report_link(period),
                 suggestions=[suggestion(f"Compare {period.label} with the period before", "Compare with the period before"),
                              suggestion(f"Which category was highest in {period.label}?", "Top category")])


def ask_for_category(ctx: Context, period: extract.Period, word: str) -> dict:
    ranked = by_category(transactions(ctx, period), "expense")[:4]
    options = [suggestion(f"How much did I spend on {n} in {period.label}?", n) for n, _ in ranked if n != UNCATEGORISED]
    ctx.details["unknown_subject"] = word
    return reply(f"I couldn't find a category or product called “{word}”. Which category do you mean? "
                 "You can use any name from **Category Master** or **Products & Services**.",
                 suggestions=options)


@handler("spending_trend")
def trend(ctx: Context) -> dict:
    period = resolve_periods(ctx, "last 12 months")[0]
    kind = "income" if resolve_kind(ctx) == "income" else "expense"
    categories = resolve_categories(ctx)
    products = resolve_products(ctx, categories)
    categories = categories or products
    rows = [r for r in transactions(ctx, period, categories if not products else None, products or None) if r["kind"] == kind]
    if not rows:
        return nothing_found(ctx, period, kind, categories)
    monthly = defaultdict(float)
    for r in rows:
        monthly[r["date"][:7]] += r["amount"]
    # Every month in the range, so gaps show as ₹0 rather than disappearing.
    months, cursor = [], period.start.replace(day=1)
    while cursor <= period.end:
        months.append(f"{cursor:%Y-%m}")
        cursor = extract.add_months(cursor, 1)
    if len(months) > 36:
        months = sorted(monthly)
    first_data = min(monthly)
    months = [m for m in months if m >= first_data]
    table = {"columns": ["Month", words(kind)["noun"].capitalize()],
             "rows": [[f"{calendar.month_abbr[int(m[5:])]} {m[:4]}", inr(monthly.get(m, 0.0))] for m in months]}
    best = max(monthly.items(), key=lambda kv: kv[1])
    low = min(((m, monthly.get(m, 0.0)) for m in months), key=lambda kv: kv[1])
    label = lambda m: f"{calendar.month_name[int(m[5:])]} {m[:4]}"
    lowest = extract.ascending(ctx.text)
    focus, value = (low if lowest else best)
    subject = f" on {', '.join(categories)}" if categories else ""
    text = (f"Your {'lowest' if lowest else 'highest'} month{subject} in **{period.label}** was **{label(focus)}** "
            f"at **{inr(value)}**. Average: {inr(sum(monthly.get(m, 0.0) for m in months) / len(months))} a month.")
    return reply(text + defaulted_note(ctx, period), table=table, link=report_link(period))


@handler("top_transactions")
def biggest(ctx: Context) -> dict:
    period = resolve_periods(ctx, "this year")[0]
    kind = "income" if resolve_kind(ctx) == "income" else "expense"
    categories = resolve_categories(ctx)
    products = resolve_products(ctx, categories)
    n = extract.top_n(ctx.text)
    ctx.details["top_n"] = n
    rows = [r for r in transactions(ctx, period, categories or None, products or None) if r["kind"] == kind]
    categories = categories or products
    if not rows:
        return nothing_found(ctx, period, kind, categories)
    lowest = extract.ascending(ctx.text)
    rows.sort(key=lambda r: (r["amount"], r["date"]), reverse=not lowest)
    picked = rows[:n]
    table = {"columns": ["Date", "Category", "Item", "Amount"],
             "rows": [[dt.date.fromisoformat(r["date"]).strftime("%d %b %Y"), r["category"], r["item"], inr(r["amount"])] for r in picked]}
    what = "smallest" if lowest else "largest"
    noun = "income entries" if kind == "income" else "purchases"
    subject = f" on {', '.join(categories)}" if categories else ""
    text = f"Your {len(picked)} {what} {noun}{subject} in **{period.label}**:"
    return reply(text + defaulted_note(ctx, period), table=table, link=report_link(period))


@handler("compare_periods")
def compare(ctx: Context) -> dict:
    found = extract.periods(ctx.text, ctx.today)
    if not found and ctx.followup and ctx.previous:
        found = [extract.Period.from_dict(p) for p in ctx.previous.get("details", {}).get("periods", [])]
    if len(found) >= 2:
        a, b = found[0], found[1]
    elif len(found) == 1:
        a, b = found[0], found[0].previous()
    else:
        a = extract.periods("this month", ctx.today)[0]
        b = extract.periods("last month", ctx.today)[0]
        ctx.details["period_defaulted"] = True
    ctx.details["periods"] = [a.as_dict(), b.as_dict()]
    kind = "income" if resolve_kind(ctx) == "income" else "expense"
    categories = resolve_categories(ctx)
    products = resolve_products(ctx, categories)
    rows_a = transactions(ctx, a, categories or None, products or None)
    rows_b = transactions(ctx, b, categories or None, products or None)
    categories = categories or products
    total_a, total_b = total(rows_a, kind), total(rows_b, kind)
    if not total_a and not total_b:
        return nothing_found(ctx, a, kind, categories)
    diff = total_a - total_b
    if total_b:
        change = f"**{abs(diff) / total_b * 100:.0f}% {'more' if diff > 0 else 'less'}** than"
    else:
        change = "compared with nothing in"
    noun = words(kind)["noun"]
    subject = f" on {', '.join(categories)}" if categories else ""
    text = (f"Your {noun}{subject} in **{a.label}** was **{inr(total_a)}**, {change} **{b.label}** ({inr(total_b)})"
            if diff else f"Your {noun}{subject} was the same, {inr(total_a)}, in **{a.label}** and **{b.label}**")
    text += f": a difference of {inr(abs(diff))}." if diff else "."
    cat_a, cat_b = dict(by_category(rows_a, kind)), dict(by_category(rows_b, kind))
    names = sorted(set(cat_a) | set(cat_b), key=lambda n: -abs(cat_a.get(n, 0) - cat_b.get(n, 0)))[:8]
    table = {"columns": ["Category", a.label, b.label, "Change"],
             "rows": [[n, inr(cat_a.get(n, 0)), inr(cat_b.get(n, 0)), inr(cat_a.get(n, 0) - cat_b.get(n, 0))] for n in names]}
    if names and not categories:
        mover = names[0]
        delta = cat_a.get(mover, 0) - cat_b.get(mover, 0)
        if delta:
            text += f" The biggest change was **{mover}** ({'+' if delta > 0 else '−'}{inr(abs(delta))})."
    if ctx.details.get("period_defaulted"):
        text += "\n\n_No periods given, so I compared this month with last month. Ask e.g. “Compare 2025 with 2024”._"
    return reply(text, table=table if names else None)
