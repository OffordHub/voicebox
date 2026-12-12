"""Spell out numbers, money, dates, times and abbreviations before TTS.

TTS engines read ``$1,250.99``, ``4:15 PM`` or ``Dr.`` unreliably — some skip
digits, some read them digit-by-digit, some say "dollar sign". Rewriting them
as words ("one thousand two hundred fifty dollars and ninety-nine cents")
before chunking gives every engine the same, speakable input.

Only English is handled for now; other languages pass through unchanged.
Bracketed paralinguistic tags such as ``[laugh]`` (Chatterbox Turbo) are left
untouched.
"""

from __future__ import annotations

import re

from num2words import num2words

_MONTHS = (
    "January|February|March|April|May|June|July|August|September|"
    "October|November|December|Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec"
)
_MONTH_NAMES = [
    "January", "February", "March", "April", "May", "June", "July",
    "August", "September", "October", "November", "December",
]

_ABBREVIATIONS: list[tuple[str, str]] = [
    (r"\bDr\.", "Doctor"),
    (r"\bMr\.", "Mister"),
    (r"\bMrs\.", "Missus"),
    (r"\bMs\.", "Miz"),
    (r"\bProf\.", "Professor"),
    (r"\bSt\.(?=\s+[A-Z])", "Saint"),
    (r"(?<=\w )St\.", "Street"),
    (r"\bAve\.", "Avenue"),
    (r"\bBlvd\.", "Boulevard"),
    (r"\bJr\.", "Junior"),
    (r"\bSr\.", "Senior"),
    (r"\be\.g\.", "for example"),
    (r"\bi\.e\.", "that is"),
    (r"\betc\.", "et cetera"),
    (r"\bvs\.?(?=\s)", "versus"),
    (r"\bapprox\.", "approximately"),
    (r"\bno\.(?=\s*\d)", "number"),
]

_CURRENCY = {"$": ("dollar", "cent"), "£": ("pound", "pence"), "€": ("euro", "cent")}

# Split on [tags] so they pass through untouched; odd indexes are tags.
_TAG_SPLIT = re.compile(r"(\[[^\[\]]*\])")


def _words(n: int) -> str:
    # American style: "one thousand two hundred fifty", not "..., two hundred and fifty"
    return num2words(n).replace(",", "").replace(" and ", " ")


def _ordinal(n: int) -> str:
    return num2words(n, to="ordinal").replace(",", "").replace(" and ", " ")


def _year(y: str | int) -> str:
    y = int(y)
    if 2000 <= y <= 2009:
        return _words(y)
    return num2words(y, to="year").replace(" and ", " ")


def _decimal(s: str) -> str:
    s = s.replace(",", "")
    if "." in s:
        whole, frac = s.split(".", 1)
        return f"{_words(int(whole or 0))} point {' '.join(_words(int(d)) for d in frac)}"
    return _words(int(s))


def _money(m: re.Match) -> str:
    symbol, whole, cents, scale = m.group(1), m.group(2), m.group(3), m.group(4)
    unit, sub = _CURRENCY[symbol]
    if scale:
        return f"{_decimal(whole + (cents or ''))} {scale.lower()} {unit}s"
    whole_n = int(whole.replace(",", ""))
    out = f"{_words(whole_n)} {unit}{'' if whole_n == 1 else 's'}"
    if cents and int(cents[1:] or 0) > 0:
        c = int(cents[1:].ljust(2, "0")[:2])
        sub_word = sub if sub == "pence" or c == 1 else sub + "s"
        out += f" and {_words(c)} {sub_word}"
    return out


def _time(m: re.Match) -> str:
    hour, minute, ampm = int(m.group(1)), m.group(2), m.group(3)
    out = _words(hour)
    if minute == "00":
        out += "" if ampm else " o'clock"
    elif minute.startswith("0"):
        out += f" oh {_words(int(minute))}"
    else:
        out += f" {_words(int(minute))}"
    if ampm:
        out += " AM" if ampm[0].lower() == "a" else " PM"
    return out


def _date(m: re.Match) -> str:
    month, day, year = m.group(1), m.group(2), m.group(3)
    out = f"{month} {_ordinal(int(day))}"
    if year:
        out += f", {_year(year)}"
    return out


def _numeric_date(m: re.Match) -> str:
    month, day, year = int(m.group(1)), int(m.group(2)), m.group(3)
    if not (1 <= month <= 12 and 1 <= day <= 31):
        return m.group(0)
    return f"{_MONTH_NAMES[month - 1]} {_ordinal(day)}, {_year(year)}"


def _normalize_plain(t: str) -> str:
    for pattern, repl in _ABBREVIATIONS:
        t = re.sub(pattern, repl, t)

    # a.m. / p.m. → AM / PM, keeping a sentence-ending period
    t = re.sub(r"\b([AaPp])\.[Mm]\.(?=\s*$|\s+[A-Z])", lambda m: m.group(1).upper() + "M.", t)
    t = re.sub(r"\b([AaPp])\.[Mm]\.?", lambda m: m.group(1).upper() + "M", t)

    # Money: $1,250.99  $2.5 million
    t = re.sub(
        r"([$£€])(\d[\d,]*)(\.\d+)?(?:\s*(million|billion|thousand|trillion))?\b", _money, t
    )

    # Times: 4:15 PM, 9:30am, 7:05
    t = re.sub(r"\b(\d{1,2}):(\d{2})(?:\s*([AaPp][Mm])\b)?", _time, t)
    t = re.sub(
        r"\b(\d{1,2})\s*([AaPp])[Mm]\b",
        lambda m: f"{_words(int(m.group(1)))} {'AM' if m.group(2).lower() == 'a' else 'PM'}",
        t,
    )

    # Dates: March 3rd, 2027 / March 3 2027 / March 3
    t = re.sub(rf"\b({_MONTHS})\.?\s+(\d{{1,2}})(?:st|nd|rd|th)?(?:,?\s+(\d{{4}}))?\b", _date, t)
    # Numeric US dates: 3/15/2027
    t = re.sub(r"\b(\d{1,2})/(\d{1,2})/(\d{4})\b", _numeric_date, t)

    # Percentages: 18.5%
    t = re.sub(r"(\d[\d,]*(?:\.\d+)?)\s*%", lambda m: f"{_decimal(m.group(1))} percent", t)

    # Ordinals: 1st 22nd 103rd
    t = re.sub(r"\b(\d+)(st|nd|rd|th)\b", lambda m: _ordinal(int(m.group(1))), t)

    # Decades: 1990s
    t = re.sub(
        r"\b(\d{2})(\d0)s\b",
        lambda m: re.sub(r"y$", "ies", _year(m.group(1) + m.group(2))),
        t,
    )

    # Years after a year-ish word: "in 1998", "since 2027"
    t = re.sub(
        r"\b(in|since|by|from|until|of|year)\s+(1[1-9]\d\d|20\d\d)\b",
        lambda m: f"{m.group(1)} {_year(m.group(2))}",
        t,
        flags=re.IGNORECASE,
    )

    # Decimals, then plain integers (with or without thousands separators)
    t = re.sub(r"\b\d[\d,]*\.\d+\b", lambda m: _decimal(m.group(0)), t)
    t = re.sub(r"\b\d{1,3}(?:,\d{3})+\b|\b\d+\b", lambda m: _words(int(m.group(0).replace(",", ""))), t)

    t = t.replace("&", " and ")
    return t


def normalize_text_for_speech(text: str, language: str | None = "en") -> str:
    """Return *text* with numbers, money, dates, times and abbreviations as words.

    Non-English languages and empty input are returned unchanged. Bracketed
    tags like ``[laugh]`` are preserved exactly.
    """
    if not text or not (language or "en").lower().startswith("en"):
        return text
    parts = _TAG_SPLIT.split(text)
    out = [p if i % 2 else _normalize_plain(p) for i, p in enumerate(parts)]
    return re.sub(r"[ \t]{2,}", " ", "".join(out)).strip()
