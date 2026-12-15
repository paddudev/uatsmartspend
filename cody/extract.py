"""Pulls the details out of a question: which period, which category, income or spending, top N.

Rule-based on purpose: every date range Cody reports on is one these rules produced, so an answer
can always say exactly which dates it covers. `today` is passed in so tests are repeatable.
"""

import calendar
import datetime as dt
import difflib
import re
from dataclasses import dataclass
from pathlib import Path

import yaml

from cody.nlu import normalize

VOCAB_PATH = Path(__file__).resolve().parent / "vocab.yaml"

MONTHS = {name.lower(): i for i, name in enumerate(calendar.month_name) if name}
MONTHS |= {name.lower(): i for i, name in enumerate(calendar.month_abbr) if name}
MONTHS["sept"] = 9
MONTH_RE = "|".join(sorted(MONTHS, key=len, reverse=True))
NUMBER_WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
                "nine": 9, "ten": 10, "twelve": 12, "fifteen": 15, "twenty": 20}
INCOME_WORDS = re.compile(r"\b(income|incomes|earn|earned|earning|earnings|gains?|received|receive|credited|salary)\b")
NET_WORDS = re.compile(r"\b(net|save|saved|saving|savings|left over|balance)\b")


@dataclass(frozen=True)
class Period:
    start: dt.date
    end: dt.date
    label: str                       # how answers name it: "2025", "March 2025", "last 3 months"

    def as_dict(self) -> dict:
        return {"start": self.start.isoformat(), "end": self.end.isoformat(), "label": self.label}

    @staticmethod
    def from_dict(d: dict) -> "Period":
        return Period(dt.date.fromisoformat(d["start"]), dt.date.fromisoformat(d["end"]), d["label"])

    def previous(self) -> "Period":
        """The period of the same shape just before this one (for "compared with ...")."""
        if self.start.month == 1 and self.start.day == 1 and self.end == dt.date(self.start.year, 12, 31):
            y = self.start.year - 1
            return year_period(y)
        if self.start.day == 1 and self.end == month_end(self.start) and self.start.month == self.end.month:
            prev = self.start - dt.timedelta(days=1)
            return month_period(prev.year, prev.month)
        length = (self.end - self.start).days + 1
        end = self.start - dt.timedelta(days=1)
        return Period(end - dt.timedelta(days=length - 1), end, f"the {length} days before")


def month_end(d: dt.date) -> dt.date:
    return dt.date(d.year, d.month, calendar.monthrange(d.year, d.month)[1])


def year_period(year: int) -> Period:
    return Period(dt.date(year, 1, 1), dt.date(year, 12, 31), str(year))


def month_period(year: int, month: int) -> Period:
    start = dt.date(year, month, 1)
    return Period(start, month_end(start), f"{calendar.month_name[month]} {year}")


def add_months(d: dt.date, months: int) -> dt.date:
    m = d.month - 1 + months
    y, m = d.year + m // 12, m % 12 + 1
    return dt.date(y, m, min(d.day, calendar.monthrange(y, m)[1]))


def _number(word: str) -> int | None:
    return int(word) if word.isdigit() else NUMBER_WORDS.get(word)


def _relative_periods(text: str, today: dt.date) -> list[tuple[int, Period]]:
    """Phrases like "last month", "this year", "last 3 months", "yesterday"; (position, period)."""
    found = []
    year_start = dt.date(today.year, 1, 1)
    month_start = today.replace(day=1)
    week_start = today - dt.timedelta(days=today.weekday())
    fixed = [
        (r"\btoday\b", Period(today, today, "today")),
        (r"\byesterday\b", Period(today - dt.timedelta(days=1), today - dt.timedelta(days=1), "yesterday")),
        (r"\bthis week\b", Period(week_start, today, "this week")),
        (r"\b(last|previous|past) week\b", Period(week_start - dt.timedelta(days=7), week_start - dt.timedelta(days=1), "last week")),
        (r"\b(this|current) month\b|\bmonth to date\b|\bmtd\b", Period(month_start, today, "this month")),
        (r"\b(last|previous|past) month\b", month_period((month_start - dt.timedelta(days=1)).year, (month_start - dt.timedelta(days=1)).month)),
        (r"\b(this|current) year\b|\byear to date\b|\bytd\b|\bso far this year\b", Period(year_start, today, f"{today.year} so far")),
        (r"\b(last|previous|past) year\b", year_period(today.year - 1)),
        (r"\b(all time|ever|overall|till date|till now|so far|since the beginning|since i started)\b",
         Period(dt.date(2000, 1, 1), today, "all time")),
    ]
    for pattern, period in fixed:
        for m in re.finditer(pattern, text):
            found.append((m.start(), period))
    word_numbers = "|".join(NUMBER_WORDS)
    for m in re.finditer(rf"\b(?:last|past|previous)\s+(\d+|{word_numbers})\s+(day|week|month|year)s?\b", text):
        n, unit = _number(m.group(1)), m.group(2)
        if not n:
            continue
        if unit == "day":
            start = today - dt.timedelta(days=n - 1)
        elif unit == "week":
            start = today - dt.timedelta(days=7 * n - 1)
        elif unit == "month":
            start = add_months(today, -n) + dt.timedelta(days=1)
        else:
            start = add_months(today, -12 * n) + dt.timedelta(days=1)
        found.append((m.start(), Period(start, today, f"the last {n} {unit}{'s' if n > 1 else ''}")))
    return found


def _quarter_periods(text: str, today: dt.date) -> list[tuple[int, Period]]:
    found = []
    for m in re.finditer(r"\bq([1-4])(?:\s*(?:of\s+)?(?:fy\s*)?(20\d\d))?\b", text):
        q, year = int(m.group(1)), int(m.group(2) or today.year)
        start = dt.date(year, 3 * q - 2, 1)
        found.append((m.start(), Period(start, month_end(dt.date(year, 3 * q, 1)), f"Q{q} {year}")))
    return found


def _month_periods(text: str, today: dt.date) -> tuple[list[tuple[int, Period]], set[int]]:
    """'March', 'march 2025', 'mar-25', '2025 march'. Returns the periods and the years they used."""
    found, used_years = [], set()
    pattern = rf"\b(?:(20\d\d)\s+)?({MONTH_RE})\b(?:\s*(?:,|-|')?\s*(20\d\d|\d\d)\b)?"
    for m in re.finditer(pattern, text):
        word = m.group(2)
        if word == "may" and not (m.group(1) or m.group(3)) and not re.search(r"\b(in|of|for|during|since|from|to|and|vs|till|until)\s+may\b", text):
            continue  # "may" as in "may I ..."
        year_text = m.group(1) or m.group(3)
        if year_text:
            year = int(year_text) if len(year_text) == 4 else 2000 + int(year_text)
            used_years.add(year)
        else:
            # A bare month means its most recent occurrence (this year's, or last year's if still ahead).
            year = today.year if MONTHS[word] <= today.month else today.year - 1
        found.append((m.start(), month_period(year, MONTHS[word])))
    return found, used_years


def _fy_periods(text: str) -> list[tuple[int, Period]]:
    """Indian financial years: 'FY 2024-25', 'fy25', 'financial year 2024'."""
    found = []
    for m in re.finditer(r"\b(?:fy|financial year|fiscal year|fiscal)\s*'?(20\d\d|\d\d)(?:\s*[-/]\s*(\d\d|20\d\d))?\b", text):
        first = int(m.group(1)) if len(m.group(1)) == 4 else 2000 + int(m.group(1))
        # "FY25" on its own names the year ending in March 2025; "FY 2024-25" and "FY 2024" start in 2024.
        start_year = first - 1 if (len(m.group(1)) == 2 and not m.group(2)) else first
        found.append((m.start(), Period(dt.date(start_year, 4, 1), dt.date(start_year + 1, 3, 31),
                                         f"FY {start_year}-{str(start_year + 1)[2:]}")))
    return found


def periods(question: str, today: dt.date | None = None) -> list[Period]:
    """Every period named in the question, in the order they appear."""
    today = today or dt.date.today()
    text = normalize(question)
    found = _relative_periods(text, today) + _quarter_periods(text, today) + _fy_periods(text)
    months, used_years = _month_periods(text, today)
    found += months
    # "between march and june 2025" / "from jan to mar": one range instead of two months.
    range_match = re.search(rf"\b(?:from|between)\s+({MONTH_RE})(?:\s+(20\d\d))?\s+(?:to|and|till|until|-)\s+({MONTH_RE})(?:\s+(20\d\d))?\b", text)
    if range_match:
        y2 = int(range_match.group(4) or range_match.group(2) or today.year)
        y1 = int(range_match.group(2) or y2)
        m1, m2 = MONTHS[range_match.group(1)], MONTHS[range_match.group(3)]
        if not (range_match.group(2) or range_match.group(4)) and m2 > today.month:
            y1, y2 = y1 - 1, y2 - 1
        start, end = dt.date(y1, m1, 1), month_end(dt.date(y2, m2, 1))
        if start <= end:
            label = f"{calendar.month_abbr[m1]} {y1} to {calendar.month_abbr[m2]} {y2}"
            found = [f for f in found if not (range_match.start() <= f[0] <= range_match.end())]
            found.append((range_match.start(), Period(start, end, label)))
    fy_spans = [m.span() for m in re.finditer(r"\b(?:fy|financial year|fiscal year|fiscal)\s*'?(20\d\d|\d\d)(?:\s*[-/]\s*(\d\d|20\d\d))?\b", text)]
    for m in re.finditer(r"\b(20\d\d)\b", text):
        year = int(m.group(1))
        inside_other = year in used_years or any(a <= m.start() < b for a, b in fy_spans)
        q_attached = re.search(rf"\bq[1-4]\s*(?:of\s+)?(?:fy\s*)?{year}\b", text)
        if not inside_other and not q_attached and 2000 <= year <= today.year + 1:
            found.append((m.start(), year_period(year)))
    found.sort(key=lambda f: f[0])
    unique = []
    for _, p in found:
        if p not in unique:
            unique.append(p)
    return unique


def kind(question: str) -> str:
    """'income', 'net' (income and spending side by side) or 'expense' (the default)."""
    text = normalize(question)
    if NET_WORDS.search(text):
        return "net"
    if INCOME_WORDS.search(text) and not re.search(r"\b(spend|spent|spending|expense|expenses|paid|pay|cost)\b", text):
        return "income"
    return "expense"


def top_n(question: str, default: int = 5, cap: int = 20) -> int:
    text = normalize(question)
    m = re.search(rf"\b(?:top|biggest|largest|highest)\s+(\d+|{'|'.join(NUMBER_WORDS)})\b", text) or \
        re.search(rf"\b(\d+|{'|'.join(NUMBER_WORDS)})\s+(?:biggest|largest|highest|top|most expensive|big)\b", text)
    n = _number(m.group(1)) if m else None
    return max(1, min(n or default, cap))


def ascending(question: str) -> bool:
    """True for "lowest/least/smallest" questions."""
    return bool(re.search(r"\b(lowest|least|smallest|minimum|min|cheapest|fewest)\b", normalize(question)))


_vocab_cache: dict = {}


def vocab() -> dict:
    stamp = VOCAB_PATH.stat().st_mtime_ns
    if _vocab_cache.get("stamp") != stamp:
        _vocab_cache["data"] = yaml.safe_load(VOCAB_PATH.read_text(encoding="utf-8")) or {}
        _vocab_cache["stamp"] = stamp
    return _vocab_cache["data"]


def products(question: str, names: list[str]) -> list[str]:
    """Product or service names (Products & Services) written out in the question, longest first."""
    text = f" {normalize(question)} "
    hits = []
    for name in sorted(names, key=len, reverse=True):
        lower = normalize(name)
        if len(lower) >= 3 and re.search(rf"\b{re.escape(lower)}s?\b", text) and not any(lower in normalize(h) for h in hits):
            hits.append(name)
    return hits


def categories(question: str, names: list[str]) -> list[str]:
    """Category names (from `names`, the categorymaster list) that the question refers to.

    Exact names win ("dine out"), then words from cody/vocab.yaml ("food" -> Groceries, Dine In,
    Dine Out), then close spellings ("grocries").
    """
    text = f" {normalize(question)} "
    by_lower = {n.lower(): n for n in names}
    hits = []
    for lower, name in sorted(by_lower.items(), key=lambda kv: -len(kv[0])):
        if re.search(rf"\b{re.escape(lower)}s?\b", text) and not any(lower in h.lower() for h in hits):
            hits.append(name)
    if hits:
        return hits
    for word, targets in (vocab().get("category_words") or {}).items():
        if re.search(rf"\b{re.escape(word.lower())}\b", text):
            hits += [by_lower[t.lower()] for t in targets if t.lower() in by_lower and by_lower[t.lower()] not in hits]
    if hits:
        return hits
    stop = set(vocab().get("not_categories") or [])
    for word in re.findall(r"[a-z]{4,}", text):
        if word in stop:
            continue
        for match in difflib.get_close_matches(word, list(by_lower), n=1, cutoff=0.84):
            if by_lower[match] not in hits:
                hits.append(by_lower[match])
    return hits
