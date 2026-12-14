"""Readers for the values inside a request: numbers, money, dates, periods, line items, names, emails.

Each reader looks at the whole request and returns what it found with the token span it used, so the engine can
take the remaining words as free text. Everything is relative to `today` (an ISO date), never the clock, so results
are reproducible and testable. English, Bangla and Banglish are read alike.
"""

from __future__ import annotations

import calendar
import re
from dataclasses import dataclass, field
from datetime import date, timedelta

from .text import Token, concepts_of

# ------------------------------------------------------------------------------------------------- numbers
UNITS = {
    "zero": 0, "a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
    "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15, "sixteen": 16,
    "seventeen": 17, "eighteen": 18, "nineteen": 19, "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60,
    "seventy": 70, "eighty": 80, "ninety": 90, "half": 0.5, "dozen": 12, "couple": 2,
    "এক": 1, "দুই": 2, "তিন": 3, "চার": 4, "পাঁচ": 5, "ছয়": 6, "সাত": 7, "আট": 8, "নয়": 9, "দশ": 10, "বিশ": 20,
    "ত্রিশ": 30, "চল্লিশ": 40, "পঞ্চাশ": 50, "ষাট": 60, "সত্তর": 70, "আশি": 80, "নব্বই": 90, "দেড়": 1.5, "আড়াই": 2.5, "আধা": 0.5,
    "ek": 1, "dui": 2, "tin": 3, "char": 4, "pach": 5, "panch": 5, "choy": 6, "sat": 7, "shat": 7, "aat": 8, "at": 8,
    "noy": 9, "dosh": 10, "bish": 20, "tirish": 30, "chollish": 40, "ponchash": 50, "der": 1.5, "arai": 2.5,
}
SCALES = {
    "hundred": 100, "thousand": 1_000, "k": 1_000, "grand": 1_000, "lakh": 100_000, "lakhs": 100_000, "lac": 100_000,
    "crore": 10_000_000, "million": 1_000_000, "m": 1_000_000, "mn": 1_000_000, "billion": 1_000_000_000, "bn": 1_000_000_000,
    "শ": 100, "শো": 100, "শত": 100, "হাজার": 1_000, "লাখ": 100_000, "লক্ষ": 100_000, "কোটি": 10_000_000,
    "sho": 100, "hajar": 1_000, "hazar": 1_000, "lakh": 100_000, "koti": 10_000_000,
}
# Words read as 1 only next to a scale ("a thousand"), never alone ("a client").
_WEAK_ONE = {"a", "an", "at", "sat"}


def _digits(s: str) -> float | None:
    # "1,500.50" or "1,50,000" (Indian grouping): commas group; one dot is the decimal point. "1.500" stays 1.5.
    if re.fullmatch(r"\d+(?:,\d{2,3})+(?:\.\d+)?", s):
        return float(s.replace(",", ""))
    if re.fullmatch(r"\d+(?:\.\d+)?", s):
        return float(s)
    if re.fullmatch(r"\d+,\d{1,2}", s):  # "12,5": a decimal comma
        return float(s.replace(",", "."))
    return None


def read_number(tokens: list[Token], i: int) -> tuple[float, int] | None:
    """A number starting at token i: digits ("1,500", "2.5k"), words ("two thousand five hundred"), or both
    ("5 lakh", "দেড় হাজার"). Returns (value, index after it)."""
    total, current, j, seen = 0.0, 0.0, i, False
    while j < len(tokens):
        w = tokens[j].text
        m = re.fullmatch(r"(\d+(?:[.,]\d+)*)(k|m|mn|bn|l)?", w)
        val = _digits(m.group(1)) if m else None
        if val is not None and m.group(2):
            val *= {"k": 1e3, "m": 1e6, "mn": 1e6, "bn": 1e9, "l": 1e5}[m.group(2)]
        if val is not None:
            if seen and current:  # "5 6": two numbers, stop at the second
                break
            current += val
            seen = True
        elif w in UNITS and not (w in _WEAK_ONE and not (j + 1 < len(tokens) and tokens[j + 1].text in SCALES)):
            if seen and current and UNITS[w] >= 1 and current % 10 == 0 and UNITS[w] < 10 and current >= 20:
                current += UNITS[w]  # "twenty five"
            elif seen and current and not (current >= 20 and UNITS[w] < 10):
                break
            else:
                current += UNITS[w]
            seen = True
        elif w in SCALES and seen:
            scale = SCALES[w]
            if scale == 100:
                current = (current or 1) * 100
            else:
                total += (current or 1) * scale
                current = 0
        elif w == "and" and seen and j + 1 < len(tokens) and tokens[j + 1].text in UNITS:
            pass  # "two hundred and fifty"
        else:
            break
        j += 1
    if not seen:
        return None
    return total + current, j


# --------------------------------------------------------------------------------------------------- money
CURRENCIES = {
    "$": "USD", "usd": "USD", "dollar": "USD", "dollars": "USD", "bucks": "USD",
    "৳": "BDT", "bdt": "BDT", "tk": "BDT", "taka": "BDT", "টাকা": "BDT", "টাকার": "BDT", "takar": "BDT",
    "€": "EUR", "eur": "EUR", "euro": "EUR", "euros": "EUR", "£": "GBP", "gbp": "GBP", "pound": "GBP", "pounds": "GBP",
    "₹": "INR", "inr": "INR", "rs": "INR", "rupee": "INR", "rupees": "INR", "¥": "JPY", "jpy": "JPY", "yen": "JPY",
    "aed": "AED", "dirham": "AED", "dirhams": "AED", "sar": "SAR", "riyal": "SAR", "cad": "CAD", "aud": "AUD", "pkr": "PKR",
}


@dataclass
class Found:
    kind: str
    value: object
    start: int  # token index
    end: int    # token index after
    extra: dict = field(default_factory=dict)


def read_money(tokens: list[Token]) -> list[Found]:
    out: list[Found] = []
    i = 0
    while i < len(tokens):
        cur = CURRENCIES.get(tokens[i].text)
        if cur:  # "$500", "tk 500"
            n = read_number(tokens, i + 1)
            if n:
                out.append(Found("money", {"amount": round(n[0], 2), "currency": cur}, i, n[1]))
                i = n[1]
                continue
        n = read_number(tokens, i)
        if n:
            value, j = n
            cur = CURRENCIES.get(tokens[j].text) if j < len(tokens) else None
            if cur:
                out.append(Found("money", {"amount": round(value, 2), "currency": cur}, i, j + 1))
                i = j + 1
                continue
            i = j
            continue
        i += 1
    return out


# ---------------------------------------------------------------------------------------------------- dates
MONTHS = {m.lower(): i for i, m in enumerate(calendar.month_name) if m}
MONTHS.update({m.lower(): i for i, m in enumerate(calendar.month_abbr) if m})
MONTHS.update({"sept": 9})
MONTHS.update({
    "জানুয়ারি": 1, "ফেব্রুয়ারি": 2, "মার্চ": 3, "এপ্রিল": 4, "মে": 5, "জুন": 6, "জুলাই": 7, "আগস্ট": 8,
    "সেপ্টেম্বর": 9, "অক্টোবর": 10, "নভেম্বর": 11, "ডিসেম্বর": 12,
})
WEEKDAYS = {d.lower(): i for i, d in enumerate(calendar.day_name)}
WEEKDAYS.update({d.lower(): i for i, d in enumerate(calendar.day_abbr)})
WEEKDAYS.update({"tues": 1, "thur": 3, "thurs": 3,
                 "সোমবার": 0, "মঙ্গলবার": 1, "বুধবার": 2, "বৃহস্পতিবার": 3, "শুক্রবার": 4, "শনিবার": 5, "রবিবার": 6,
                 "sombar": 0, "mongolbar": 1, "budhbar": 2, "brihospotibar": 3, "shukrobar": 4, "shonibar": 5, "robibar": 6})
DAY_WORDS = {
    "today": 0, "tod": 0, "tonight": 0, "আজ": 0, "আজকে": 0, "aj": 0, "ajke": 0,
    "tomorrow": 1, "tmrw": 1, "tmr": 1, "tomorow": 1, "tommorow": 1, "আগামীকাল": 1, "কাল": 1, "কালকে": 1, "kal": 1, "kalke": 1, "agamikal": 1,
    "yesterday": -1, "গতকাল": -1, "gotokal": -1, "gotkal": -1,
    "পরশু": 2, "porshu": 2, "poroshu": 2,
}
UNIT_DAYS = {"day": 1, "days": 1, "দিন": 1, "din": 1, "week": 7, "weeks": 7, "সপ্তাহ": 7, "soptaho": 7,
             "month": 30, "months": 30, "মাস": 30, "mash": 30, "mas": 30, "year": 365, "years": 365, "বছর": 365, "bochor": 365}
AFTER_WORDS = {"পরে", "পর", "pore", "por", "later", "from"}


def _clamp(y: int, m: int, d: int) -> date:
    return date(y, m, min(d, calendar.monthrange(y, m)[1]))


def add_months(d: date, n: int) -> date:
    total = d.year * 12 + d.month - 1 + n
    return _clamp(total // 12, total % 12 + 1, d.day)


def _pick_year(y: int | None, mo: int, day: int, t0: date, prefer_past: bool) -> date:
    if y:
        return date(y, mo, day)
    d = date(t0.year, mo, day)
    if prefer_past:
        return d if d <= t0 else date(t0.year - 1, mo, day)
    return date(t0.year + 1, mo, day) if d < t0 - timedelta(days=60) else d


def _ordinal(w: str) -> int | None:
    m = re.fullmatch(r"(\d{1,2})(st|nd|rd|th|তারিখ|ta|tarikh)?", w)
    if m and 1 <= int(m.group(1)) <= 31:
        return int(m.group(1))
    return None


def read_dates(tokens: list[Token], today: str, day_first: bool = True, prefer_past: bool = False) -> list[Found]:
    """Single days: "today", "next friday", "in 2 weeks", "3 din pore", "1 March", "March 1 2027", "2026-03-01",
    "01/03/2026", "end of the month", "১৫ তারিখ". A date written without a year is the coming one (a due date), or
    with `prefer_past` the latest one not after today (a report's range)."""
    t0 = date.fromisoformat(today)
    words = [t.text for t in tokens]
    out: list[Found] = []
    i = 0
    n = len(words)

    def nxt(k: int) -> str:
        return words[k] if k < n else ""

    while i < n:
        w = words[i]
        # ISO
        if re.fullmatch(r"\d{4}-\d{1,2}-\d{1,2}", w) or (re.fullmatch(r"\d{4}", w) and nxt(i + 1) == "-"):
            joined = "".join(words[i:i + 5])
            m = re.match(r"(\d{4})-(\d{1,2})-(\d{1,2})", joined)
            if m:
                try:
                    out.append(Found("date", date(int(m[1]), int(m[2]), int(m[3])).isoformat(), i, i + (1 if "-" in w else 5)))
                    i += 1 if "-" in w else 5
                    continue
                except ValueError:
                    pass
        # 01/03/2026 or 1/3
        if re.fullmatch(r"\d{1,2}", w) and nxt(i + 1) == "/" and re.fullmatch(r"\d{1,2}", nxt(i + 2)):
            a, b = int(w), int(nxt(i + 2))
            y, end = t0.year, i + 3
            if nxt(i + 3) == "/" and re.fullmatch(r"\d{2,4}", nxt(i + 4)):
                y = int(nxt(i + 4)) + (2000 if len(nxt(i + 4)) == 2 else 0)
                end = i + 5
            d, mo = (a, b) if day_first else (b, a)
            try:
                found = date(y, mo, d)
                if end == i + 3 and found < t0:
                    found = date(y + 1, mo, d)
                out.append(Found("date", found.isoformat(), i, end))
                i = end
                continue
            except ValueError:
                pass
        if w in DAY_WORDS:
            out.append(Found("date", (t0 + timedelta(days=DAY_WORDS[w])).isoformat(), i, i + 1))
            i += 1
            continue
        if w in ("day",) and nxt(i + 1) == "after" and nxt(i + 2) in ("tomorrow", "tmrw"):
            out.append(Found("date", (t0 + timedelta(days=2)).isoformat(), i, i + 3))
            i += 3
            continue
        # end of (the) month / week / year
        if w in ("end", "eod", "মাসের", "maser") and (nxt(i + 1) == "of" or w != "end"):
            k = i + 2 if w == "end" else i
            k += 1 if nxt(k) == "the" else 0
            unit = nxt(k) if w == "end" else ("month" if nxt(i + 1) in ("শেষে", "sheshe", "shesh") else "")
            if unit in ("month", "week", "year"):
                if unit == "month":
                    d = _clamp(t0.year, t0.month, 31)
                elif unit == "week":
                    d = t0 + timedelta(days=(4 - t0.weekday()) % 7)
                else:
                    d = date(t0.year, 12, 31)
                out.append(Found("date", d.isoformat(), i, (k + 1) if w == "end" else i + 2))
                i = (k + 1) if w == "end" else i + 2
                continue
        # next / this / last <weekday>, or a bare weekday (the next one)
        rel = None
        if concepts_of(w) & {"next", "this", "last"} and nxt(i + 1) in WEEKDAYS:
            rel = "next" if "next" in concepts_of(w) else ("last" if "last" in concepts_of(w) else "this")
            wd, end = WEEKDAYS[nxt(i + 1)], i + 2
        elif w in WEEKDAYS and len(w) > 2:
            wd, end, rel = WEEKDAYS[w], i + 1, "bare"
        if rel:
            delta = (wd - t0.weekday()) % 7
            if rel in ("next", "bare"):
                delta = delta or 7  # "friday" on a Friday means the next one
            elif rel == "last":
                delta = -((t0.weekday() - wd) % 7 or 7)
            out.append(Found("date", (t0 + timedelta(days=delta)).isoformat(), i, end))
            i = end
            continue
        # in N days / N days from now / N din pore / after N days
        lead = w in ("in", "within", "after")
        k = i + 1 if lead else i
        num = read_number(tokens, k)
        if num and num[1] < n and words[num[1]] in UNIT_DAYS:
            count, unit_i = num[0], num[1]
            follows = nxt(unit_i + 1)
            if lead or follows in AFTER_WORDS:
                unit = words[unit_i]
                if UNIT_DAYS[unit] == 30:
                    d = add_months(t0, int(count))
                elif UNIT_DAYS[unit] == 365:
                    d = add_months(t0, int(count) * 12)
                else:
                    d = t0 + timedelta(days=int(count * UNIT_DAYS[unit]))
                end = unit_i + 1
                if follows in AFTER_WORDS:
                    end += 2 if follows == "from" and nxt(unit_i + 2) in ("now", "today") else 1
                out.append(Found("date", d.isoformat(), i, end))
                i = end
                continue
        # 1 March [2027] / 1st of March / March 1 [2027] / ১৫ তারিখ
        day = _ordinal(w)
        if day is not None:
            k = i + 1 + (1 if nxt(i + 1) == "of" else 0)
            if nxt(k) in MONTHS:
                mo, end = MONTHS[nxt(k)], k + 1
                y = int(nxt(end)) if re.fullmatch(r"\d{4}", nxt(end)) else None
                end += 1 if y else 0
                try:
                    d = _pick_year(y, mo, day, t0, prefer_past)
                    out.append(Found("date", d.isoformat(), i, end))
                    i = end
                    continue
                except ValueError:
                    pass
            if re.fullmatch(r"\d{1,2}(তারিখ|ta|tarikh)", w) or nxt(i + 1) in ("তারিখ", "tarikh", "ta"):
                d = _clamp(t0.year, t0.month, day)
                if d < t0:
                    d = _clamp(add_months(t0, 1).year, add_months(t0, 1).month, day)
                end = i + (1 if re.fullmatch(r"\d{1,2}(তারিখ|ta|tarikh)", w) else 2)
                out.append(Found("date", d.isoformat(), i, end))
                i = end
                continue
        if w in MONTHS and len(w) >= 3 and _ordinal(nxt(i + 1)) is not None:
            day, end = _ordinal(nxt(i + 1)), i + 2
            y = int(nxt(end)) if re.fullmatch(r"\d{4}", nxt(end)) else None
            end += 1 if y else 0
            try:
                d = _pick_year(y, MONTHS[w], day, t0, prefer_past)
                out.append(Found("date", d.isoformat(), i, end))
                i = end
                continue
            except ValueError:
                pass
        i += 1
    return out


# -------------------------------------------------------------------------------------------------- periods
@dataclass
class Period:
    start: str
    end: str
    label: str
    preset: str = ""  # "this-month", "last-month", "this-quarter", "last-quarter", "this-year", "last-year", "all"


def _month(y: int, m: int) -> tuple[date, date]:
    return date(y, m, 1), _clamp(y, m, 31)


def _quarter(y: int, q: int) -> tuple[date, date]:
    return date(y, 3 * q - 2, 1), _clamp(y, 3 * q, 31)


def _period(kind: str, rel: str, t0: date) -> Period | None:
    if kind == "month":
        d = t0 if rel == "this" else add_months(t0, -1 if rel == "last" else 1)
        a, b = _month(d.year, d.month)
        return Period(a.isoformat(), b.isoformat(), f"{calendar.month_name[d.month]} {d.year}", f"{rel}-month")
    if kind == "quarter":
        q = (t0.month - 1) // 3 + 1
        y = t0.year
        if rel == "last":
            q, y = (4, y - 1) if q == 1 else (q - 1, y)
        elif rel == "next":
            q, y = (1, y + 1) if q == 4 else (q + 1, y)
        a, b = _quarter(y, q)
        return Period(a.isoformat(), b.isoformat(), f"Q{q} {y}", f"{rel}-quarter")
    if kind == "year":
        y = t0.year + {"this": 0, "last": -1, "next": 1}[rel]
        return Period(f"{y}-01-01", f"{y}-12-31", str(y), f"{rel}-year")
    if kind == "week":
        start = t0 - timedelta(days=t0.weekday()) + timedelta(days={"this": 0, "last": -7, "next": 7}[rel])
        return Period(start.isoformat(), (start + timedelta(days=6)).isoformat(), f"week of {start.isoformat()}", f"{rel}-week")
    return None


def read_periods(tokens: list[Token], today: str, day_first: bool = True) -> list[Found]:
    """Spans of time: "this month", "last quarter", "গত বছর", "ytd", "Q3 2026", "March 2026", "in 2025",
    "last 30 days", "from 1 March to 31 May", "since January"."""
    t0 = date.fromisoformat(today)
    words = [t.text for t in tokens]
    n = len(words)
    out: list[Found] = []

    def nxt(k: int) -> str:
        return words[k] if k < n else ""

    # from X to Y / between X and Y: two dates (or months)
    found_dates = read_dates(tokens, today, day_first, prefer_past=True)
    dates = {f.start: f for f in found_dates}
    in_date = {k for f in found_dates for k in range(f.start, f.end)}
    i = 0
    while i < n:
        w = words[i]
        if w in ("from", "between", "since") and (i + 1) in dates:
            a = dates[i + 1]
            if w == "since":
                out.append(Found("period", Period(a.value, today, f"since {a.value}"), i, a.end))
                i = a.end
                continue
            j = a.end
            if nxt(j) in ("to", "and", "until", "till", "through", "-") and (j + 1) in dates:
                b = dates[j + 1]
                out.append(Found("period", Period(a.value, b.value, f"{a.value} to {b.value}"), i, b.end))
                i = b.end
                continue
        i += 1

    covered = {k for f in out for k in range(f.start, f.end)}
    i = 0
    while i < n:
        w = words[i]
        if i in covered:
            i += 1
            continue
        cs = concepts_of(w)
        # this/last/next month|quarter|year|week
        rel = "this" if "this" in cs else "last" if "last" in cs else "next" if "next" in cs else None
        if rel:
            # "last 30 days", "last 3 months"
            num = read_number(tokens, i + 1)
            if rel in ("last", "next") and num and num[1] < n and words[num[1]] in UNIT_DAYS:
                count, unit = int(num[0]), words[num[1]]
                if UNIT_DAYS[unit] == 30:
                    a = add_months(t0, -count) + timedelta(days=1)
                elif UNIT_DAYS[unit] == 365:
                    a = add_months(t0, -12 * count) + timedelta(days=1)
                else:
                    a = t0 - timedelta(days=count * UNIT_DAYS[unit] - 1)
                out.append(Found("period", Period(a.isoformat(), today, f"last {count} {unit}"), i, num[1] + 1))
                i = num[1] + 1
                continue
            k = i + 1
            if nxt(k) in ("financial", "fiscal"):
                k += 1
            kind = next((c for c in ("month", "quarter", "year", "week") if c in concepts_of(nxt(k))), None)
            if kind:
                p = _period(kind, rel, t0)
                out.append(Found("period", p, i, k + 1))
                i = k + 1
                continue
        if w in ("mtd", "qtd", "ytd"):
            kind = {"mtd": "month", "qtd": "quarter", "ytd": "year"}[w]
            p = _period(kind, "this", t0)
            out.append(Found("period", Period(p.start, today, f"{p.label} to date", p.preset), i, i + 1))
            i += 1
            continue
        if w in ("month", "quarter", "year") and nxt(i + 1) == "to" and nxt(i + 2) == "date":
            p = _period(w, "this", t0)
            out.append(Found("period", Period(p.start, today, f"{p.label} to date", p.preset), i, i + 3))
            i += 3
            continue
        if w == "q" and nxt(i + 1) in ("1", "2", "3", "4"):  # "Q3" is two tokens
            q = int(nxt(i + 1))
            has_year = bool(re.fullmatch(r"\d{4}", nxt(i + 2)))
            y = int(nxt(i + 2)) if has_year else t0.year
            a, b = _quarter(y, q)
            out.append(Found("period", Period(a.isoformat(), b.isoformat(), f"Q{q} {y}"), i, i + (3 if has_year else 2)))
            i += 3 if has_year else 2
            continue
        if w in MONTHS and len(w) >= 3 and _ordinal(nxt(i + 1)) is None and i not in in_date:
            y = int(nxt(i + 1)) if re.fullmatch(r"\d{4}", nxt(i + 1)) else (t0.year if MONTHS[w] <= t0.month else t0.year - 1)
            a, b = _month(y, MONTHS[w])
            out.append(Found("period", Period(a.isoformat(), b.isoformat(), f"{calendar.month_name[MONTHS[w]]} {y}"), i, i + (2 if re.fullmatch(r"\d{4}", nxt(i + 1)) else 1)))
            i += 2 if re.fullmatch(r"\d{4}", nxt(i + 1)) else 1
            continue
        if re.fullmatch(r"(19|20)\d{2}", w) and (i == 0 or words[i - 1] in ("in", "for", "of", "during", "year", "fy")) and i not in in_date:
            out.append(Found("period", Period(f"{w}-01-01", f"{w}-12-31", w), i - (1 if i and words[i - 1] in ("year", "fy") else 0), i + 1))
            i += 1
            continue
        if w in ("today", "আজ", "aj", "ajke", "আজকে"):
            out.append(Found("period", Period(today, today, "today"), i, i + 1))
        elif w in ("yesterday", "গতকাল", "gotokal"):
            y = (t0 - timedelta(days=1)).isoformat()
            out.append(Found("period", Period(y, y, "yesterday"), i, i + 1))
        elif w in ("ever", "overall", "all-time") or (w == "all" and nxt(i + 1) == "time"):
            out.append(Found("period", Period("1900-01-01", today, "all time", "all"), i, i + (2 if w == "all" else 1)))
        i += 1
    out.sort(key=lambda f: f.start)
    return out


# ----------------------------------------------------------------------------------------------- line items
_ITEM_SPLIT = {"and", ",", "+", "plus", ";", "আর", "ar", "এবং"}
_RATE_WORDS = {"at", "@", "x", "each", "per", "for", "করে", "kore", "rate"}
_QTY_UNITS = {"hours", "hour", "hrs", "hr", "h", "days", "day", "pcs", "pieces", "piece", "units", "unit", "items", "item",
              "x", "nos", "sessions", "session", "ঘণ্টা", "ঘন্টা", "পিস", "টা", "ghonta", "pis", "ta"}


def read_line_items(tokens: list[Token], start: int, end: int) -> list[dict]:
    """Invoice lines from a span: "10 hours design at 50 and logo for 300", "3 x chair @ 2,500",
    "ডিজাইন ১০ ঘণ্টা ৫০০ টাকা করে". Each line: description, quantity, rate."""
    chunks: list[list[Token]] = [[]]
    for t in tokens[start:end]:
        if t.text in _ITEM_SPLIT:
            chunks.append([])
        else:
            chunks[-1].append(t)
    items = []
    for ch in chunks:
        if not ch:
            continue
        nums: list[tuple[float, int, int]] = []
        k = 0
        while k < len(ch):
            if CURRENCIES.get(ch[k].text):
                k += 1
                continue
            r = read_number(ch, k)
            if r and any(c.isdigit() for c in "".join(x.text for x in ch[k:r[1]])) or (r and ch[k].text in UNITS and ch[k].text not in _WEAK_ONE):
                nums.append((r[0], k, r[1]))
                k = r[1]
            else:
                k += 1
        used: set[int] = set()
        qty, rate = 1.0, None
        if len(nums) >= 2:
            qty, rate = nums[0][0], nums[1][0]
            for a in nums[:2]:
                used.update(range(a[1], a[2]))
        elif len(nums) == 1:
            rate = nums[0][0]
            used.update(range(nums[0][1], nums[0][2]))
        if rate is None:
            continue
        desc = [t.raw for idx, t in enumerate(ch) if idx not in used and t.text not in _RATE_WORDS and t.text not in _QTY_UNITS
                and any(c.isalnum() for c in t.text)
                and not CURRENCIES.get(t.text) and t.text not in ("of", "the", "a", "an", "for")]
        unit = next((t.text for idx, t in enumerate(ch) if t.text in _QTY_UNITS and t.text not in ("x",)), "")
        items.append({"description": " ".join(desc).strip(" ,.-") or "Item", "quantity": qty, "rate": round(rate, 2),
                      **({"unit": unit} if unit else {})})
    return items


# ------------------------------------------------------------------------------------------- names, emails
EMAIL = re.compile(r"^[\w.+-]+@[\w-]+(\.[\w-]+)+$")
NAME_CUES = {"for", "to", "from", "with", "client", "customer", "supplier", "vendor", "named", "called", "bill"}
NAME_AFTER = {"কে", "এর", "র", "ke", "er", "jonno", "জন্য"}
NAME_STOP = {"at", "on", "by", "due", "in", "for", "to", "from", "with", "and", "of", "the", "this", "last", "next",
             "today", "tomorrow", "please", "worth", "about", "as", "is", "net", "tax", "vat"}


def read_emails(tokens: list[Token]) -> list[Found]:
    return [Found("email", t.raw, i, i + 1) for i, t in enumerate(tokens) if EMAIL.match(t.text)]


def read_names(tokens: list[Token], taken: set[int]) -> list[Found]:
    """A name after a cue ("for Acme Ltd", "to Sara") or before a Bangla case word ("Acme কে", "Rahim er jonno"),
    stopping at numbers, dates and other cue words. Words already used by another reader are skipped."""
    out: list[Found] = []
    n = len(tokens)
    for i, t in enumerate(tokens):
        if t.text in NAME_CUES and i + 1 < n and (i + 1) not in taken:
            j = i + 1
            while j < n and j not in taken and tokens[j].text not in NAME_STOP and not any(c.isdigit() for c in tokens[j].text) \
                    and any(c.isalpha() for c in tokens[j].text) \
                    and not concepts_of(tokens[j].text) & {"invoice", "expense", "statement", "income", "this", "last", "next"} \
                    and j - i <= 4:
                j += 1
            if j > i + 1:
                out.append(Found("name", " ".join(tok.raw for tok in tokens[i + 1:j]), i + 1, j))
        if t.text in NAME_AFTER and i > 0 and (i - 1) not in taken:
            j = i
            while j > 0 and (j - 1) not in taken and i - j < 3 and not concepts_of(tokens[j - 1].text) \
                    and tokens[j - 1].text not in NAME_STOP and not any(c.isdigit() for c in tokens[j - 1].text):
                j -= 1
            if j < i:
                out.append(Found("name", " ".join(tok.raw for tok in tokens[j:i]), j, i))
    return out
