"""Text in, tokens and concepts out: the shared ground under every reader in `argus.understand`.

Three ways of writing are read the same: English, Bangla (বাংলা) and Banglish (Bangla in Latin letters). A word from
any of them maps to the same *concept* ("invoice", "show", "this", "month" ...), so one example sentence in English
matches a request typed in Bangla, and a tool that only describes itself in English is still reachable.

Pure functions, no I/O, no model.
"""

from __future__ import annotations

import difflib
import re
import unicodedata
from dataclasses import dataclass

BN_DIGITS = str.maketrans("০১২৩৪৫৬৭৮৯", "0123456789")

# A token: an email, a number (with , or . inside), a run of Bangla letters and marks, a Latin word (with an
# apostrophe inside), or one symbol. Bangla vowel signs are combining marks, which `\w` does not cover, so the Bangla
# block is named outright.
_TOKEN = re.compile(
    r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+"
    r"|\d+(?:[.,]\d+)*"
    r"|[ঀ-৿]+"
    r"|[a-z]+(?:'[a-z]+)?"
    r"|[$৳€£₹¥%#@&+/:,;!?()\-]",
)


@dataclass(frozen=True)
class Token:
    text: str   # normalised: lower case, NFKC, ASCII digits
    raw: str    # as typed (case kept), for names and free text
    start: int
    end: int


def normalize(s: str) -> str:
    s = unicodedata.normalize("NFKC", s or "").translate(BN_DIGITS)
    s = s.replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"')
    return s


def tokenize(s: str) -> list[Token]:
    norm = normalize(s)
    low = norm.lower()
    return [Token(m.group(0), norm[m.start():m.end()], m.start(), m.end()) for m in _TOKEN.finditer(low)]


# --------------------------------------------------------------------------------------------- concepts
# concept -> words that mean it. English first, then Bangla, then Banglish. Keep entries lower case.
CONCEPTS: dict[str, list[str]] = {
    # verbs
    "create": ["create", "make", "new", "add", "generate", "prepare", "build", "raise", "issue", "draft", "write", "produce",
               "start", "open", "record", "log", "enter", "book", "file", "put", "set", "bill", "charge",
               "করো", "করুন", "কর", "বানাও", "বানান", "তৈরি", "যোগ", "নতুন", "লেখো", "রাখো",
               "koro", "korun", "banao", "banan", "toiri", "jog", "notun", "lekho", "rakho", "kor"],
    "show": ["show", "see", "view", "list", "get", "give", "find", "check", "display", "what", "whats", "what's", "how",
             "which", "who", "tell", "report", "pull", "run", "look", "search", "read",
             "দেখাও", "দেখান", "দেখি", "দাও", "দিন", "বলো", "বলুন", "খোঁজো", "খুঁজে", "কত", "কি", "কী", "কোন", "কারা",
             "dekhao", "dekhan", "dekhi", "dao", "din", "bolo", "bolun", "khojo", "khuje", "koto", "ki", "kon", "kara"],
    "send": ["send", "email", "mail", "forward", "remind", "chase", "deliver", "share",
             "পাঠাও", "পাঠান", "পাঠিয়ে", "মেইল", "pathao", "pathan", "pathiye"],
    "change": ["update", "change", "edit", "modify", "rename", "mark", "move", "fix", "correct",
               "বদলাও", "আপডেট", "পরিবর্তন", "সংশোধন", "bodlao", "update", "poriborton"],
    "delete": ["delete", "remove", "cancel", "void", "drop", "erase", "বাতিল", "মুছে", "মুছো", "batil", "muche", "mucho"],
    "pay": ["pay", "paid", "payment", "payments", "settle", "settled", "received", "receive",
            "পরিশোধ", "পেমেন্ট", "দিয়েছে", "পেয়েছি", "porishodh", "payment", "diyeche", "peyechi"],
    # business things
    "invoice": ["invoice", "invoices", "inv", "bill", "bills", "চালান", "ইনভয়েস", "বিল", "invoice", "chalan", "bil"],
    "quote": ["quote", "quotes", "quotation", "quotations", "estimate", "estimates", "proforma", "কোটেশন", "এস্টিমেট", "kotation"],
    "expense": ["expense", "expenses", "spend", "spent", "spending", "cost", "costs", "outgoings", "expenditure",
                "খরচ", "খরচের", "ব্যয়", "ব্যয়ের", "khoroch", "khorocher", "khoros", "bay"],
    "income": ["income", "revenue", "revenues", "earnings", "earned", "earn", "sales", "turnover", "takings",
               "আয়", "আয়ের", "ইনকাম", "ইনকামের", "বিক্রি", "ay", "ayer", "income", "bikri"],
    "profit": ["profit", "profits", "loss", "losses", "p&l", "pnl", "pl", "margin", "net",
               "লাভ", "ক্ষতি", "লোকসান", "মুনাফা", "labh", "khoti", "loksan", "munafa"],
    "growth": ["growth", "grow", "growing", "grown", "growth's", "trend", "trends", "compare", "comparison", "versus", "vs",
               "প্রবৃদ্ধি", "প্রবৃদ্ধির", "গ্রোথ", "বৃদ্ধি", "তুলনা", "probriddhi", "growth", "tulona"],
    "statement": ["statement", "statements", "report", "reports", "sheet",
                  "হিসাব", "রিপোর্ট", "বিবরণী", "স্টেটমেন্ট", "hishab", "hisab"],
    # A summary is not a statement: "income summary" and "income statement" (P&L) are different reports.
    "summary": ["summary", "summaries", "summery", "breakdown", "overview", "সারাংশ", "সামারি", "হিসাব", "saransho", "hishab", "hisab"],
    "balance": ["balance", "balances", "position", "ব্যালেন্স", "স্থিতি", "balance"],
    "trial": ["trial", "ট্রায়াল", "রেওয়ামিল", "trial"],
    "cash": ["cash", "bank", "money", "liquidity", "ক্যাশ", "নগদ", "টাকা", "ব্যাংক", "cash", "nogod", "taka", "bank"],
    "flow": ["flow", "flows", "cashflow", "ফ্লো", "প্রবাহ", "flow"],
    "tax": ["tax", "taxes", "vat", "gst", "ট্যাক্স", "কর", "ভ্যাট", "tax", "vat"],
    "client": ["client", "clients", "customer", "customers", "contact", "contacts", "buyer", "account",
               "ক্লায়েন্ট", "গ্রাহক", "কাস্টমার", "client", "grahok", "customer"],
    "supplier": ["supplier", "suppliers", "vendor", "vendors", "সাপ্লায়ার", "সরবরাহকারী", "supplier"],
    "lead": ["lead", "leads", "prospect", "prospects", "deal", "deals", "লিড", "ডিল", "lead", "deal"],
    "task": ["task", "tasks", "todo", "todos", "to-do", "job", "jobs", "কাজ", "টাস্ক", "kaj", "task"],
    "reminder": ["reminder", "reminders", "remind", "রিমাইন্ডার", "মনে", "reminder", "mone"],
    "note": ["note", "notes", "memo", "নোট", "note"],
    "project": ["project", "projects", "প্রজেক্ট", "প্রকল্প", "project", "prokolpo"],
    "order": ["order", "orders", "অর্ডার", "order"],
    "stock": ["stock", "inventory", "stocks", "স্টক", "মজুদ", "মজুত", "stock", "mojud"],
    "employee": ["employee", "employees", "staff", "team", "people", "colleague", "colleagues", "কর্মী", "স্টাফ", "কর্মচারী", "kormi", "staff"],
    "leave": ["leave", "leaves", "holiday", "vacation", "off", "ছুটি", "chuti"],
    "meeting": ["meeting", "meetings", "call", "calls", "মিটিং", "সভা", "meeting"],
    "document": ["document", "documents", "doc", "docs", "file", "files", "pdf", "ডকুমেন্ট", "ফাইল", "নথি", "document", "file"],
    "email_thing": ["inbox", "emails", "mails", "ইমেইল", "মেইলগুলো", "inbox"],
    "overdue": ["overdue", "late", "unpaid", "outstanding", "owed", "owe", "owes", "due", "বকেয়া", "বাকি", "পাওনা", "bokeya", "baki", "paona"],
    "low": ["low", "running", "short", "কম", "kom"],
    # time words (the period and date readers use these too)
    "this": ["this", "current", "এই", "চলতি", "ei", "cholti"],
    "last": ["last", "previous", "prior", "past", "গত", "আগের", "goto", "gota", "ager"],
    "next": ["next", "coming", "upcoming", "আগামী", "পরের", "agami", "porer"],
    "month": ["month", "months", "monthly", "মাস", "মাসের", "মাসে", "mash", "maser", "mase", "mas"],
    "quarter": ["quarter", "quarters", "quarterly", "কোয়ার্টার", "প্রান্তিক", "quarter"],
    "year": ["year", "years", "yearly", "annual", "annually", "বছর", "বছরের", "বছরে", "সাল", "bochor", "bochorer", "bochore"],
    "week": ["week", "weeks", "weekly", "সপ্তাহ", "সপ্তাহের", "soptaho", "soptaher"],
}

# Words that carry no meaning for matching.
STOP = {
    "a", "an", "the", "me", "us", "my", "our", "i", "we", "you", "please", "pls", "plz", "can", "could", "would", "will",
    "to", "of", "for", "on", "in", "at", "by", "and", "or", "is", "are", "was", "be", "do", "does", "did", "it", "that",
    "kindly", "just", "hey", "ok", "okay", "want", "need", "like", "let's", "lets", "some", "all", "with", "from",
    "আমার", "আমাদের", "আমি", "একটা", "একটি", "টা", "টি", "এর", "র", "কে", "জন্য", "দয়া", "করে", "প্লিজ", "একটু", "ও", "আর",
    "amar", "amader", "ami", "ekta", "er", "ke", "jonno", "doya", "kore", "plz", "ektu", "o", "ar",
}

WORD_TO_CONCEPTS: dict[str, set[str]] = {}
for _c, _words in CONCEPTS.items():
    for _w in _words:
        WORD_TO_CONCEPTS.setdefault(unicodedata.normalize("NFKC", _w), set()).add(_c)

_FUZZY_POOL = [w for w in WORD_TO_CONCEPTS if len(w) >= 4 and w.isascii()]


def concepts_of(word: str) -> set[str]:
    """The concepts a word stands for, forgiving one typo in longer Latin words ("invocie", "expnse")."""
    w = unicodedata.normalize("NFKC", word.lower())
    if w in WORD_TO_CONCEPTS:
        return WORD_TO_CONCEPTS[w]
    # Bangla case endings: "ইনভয়েসের", "খরচগুলো" -> the stem.
    for suffix in ("গুলো", "গুলি", "দের", "টির", "টার", "ের", "য়ের", "েরা", "কে", "টা", "টি", "ে", "র"):
        if len(w) > len(suffix) + 1 and w.endswith(suffix) and w[: -len(suffix)] in WORD_TO_CONCEPTS:
            return WORD_TO_CONCEPTS[w[: -len(suffix)]]
    if len(w) >= 5 and w.isascii() and w.isalpha():
        close = difflib.get_close_matches(w, _FUZZY_POOL, n=1, cutoff=0.84)
        if close:
            return WORD_TO_CONCEPTS[close[0]]
    return set()


# Verbs and time words say little about *which* tool: they count half in an example.
GENERIC = {"create", "show", "send", "change", "delete", "this", "last", "next", "month", "quarter", "year", "week"}


def concept_bag(tokens: list[Token], example: bool = False) -> dict[str, float]:
    """Concepts in a text with a weight each. In a request, words not in the lexicon count 0.6 (they may be names or
    filler); in an example they count fully, because an example's own words ("stripe", "trial") are what set it apart."""
    bag: dict[str, float] = {}
    for t in tokens:
        if t.text in STOP or not any(ch.isalpha() for ch in t.text):
            continue
        cs = concepts_of(t.text)
        if cs:
            for c in cs:
                w = 0.5 if example and c in GENERIC else 1.0
                bag[c] = max(bag.get(c, 0.0), w)
        else:
            bag["w:" + t.text] = max(bag.get("w:" + t.text, 0.0), 1.0 if example else 0.6)
    return bag


def similarity(a: dict[str, float], b: dict[str, float]) -> float:
    """How well a request (`a`) matches an example (`b`), 0..1. Mostly: how much of the example the request covers,
    so one shared word with a two-word example is at most half; then how much of the request the example explains."""
    if not a or not b:
        return 0.0
    shared_b = sum(b[k] for k in a.keys() & b.keys())
    shared_a = sum(a[k] for k in a.keys() & b.keys())
    cover = shared_b / sum(b.values())
    precision = shared_a / sum(a.values())
    return cover * (0.6 + 0.4 * precision)
