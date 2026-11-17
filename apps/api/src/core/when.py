"""Resolving "kesho saa kumi jioni" into one exact moment.

A reminder set for the wrong hour is worse than no reminder: it fires, he
trusts it, and the thing it was about has already happened. So this module has
one rule that outranks convenience — **it never guesses**. An expression either
resolves to exactly one moment, or the caller gets a specific question to put
to MORICE. There is no "probably meant".

Three decisions follow from that rule.

**No model is involved.** A language model will happily turn "at 4" into 16:00
and be right most of the time. Parsing here is regular expressions over a
closed vocabulary, so every reading is one a test can pin down, and anything
outside the vocabulary is reported as not understood rather than interpreted.

**English, Kiswahili, and the mixture he actually speaks.** Date and time are
parsed independently, so "kesho at 4pm" and "tomorrow saa kumi jioni" both
work. The Swahili clock counts from sunrise — "saa kumi" is the tenth hour,
four o'clock — and that offset is applied here and nowhere else.

**Everything is local time in Dar es Salaam.** "Tomorrow" depends on where you
are standing. The caller passes `now`; this module converts it to the local
zone before deciding what day it is, and returns an aware local datetime.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone, tzinfo

logger = logging.getLogger(__name__)

LOCAL_ZONE_NAME = "Africa/Dar_es_Salaam"


def local_zone() -> tzinfo:
    """MORICE's time zone.

    Windows ships no IANA zone data, so `zoneinfo` needs the `tzdata` package
    there. If it is missing this falls back to a fixed UTC+3 — East Africa Time
    has had no daylight saving and no offset change since 1961, so the fallback
    is exact rather than approximate — and says so in the log.
    """
    try:
        from zoneinfo import ZoneInfo

        return ZoneInfo(LOCAL_ZONE_NAME)
    except Exception:  # noqa: BLE001 - ZoneInfoNotFoundError, or no zoneinfo at all
        logger.warning(
            "No IANA data for %s (install tzdata); using fixed UTC+3",
            LOCAL_ZONE_NAME,
        )
        return timezone(timedelta(hours=3), "EAT")


# ---------- results ----------


@dataclass(frozen=True)
class Resolved:
    """Exactly one moment, and the text that was not part of saying when."""

    when: datetime  # timezone-aware, in the local zone
    rest: str


@dataclass(frozen=True)
class Unclear:
    """No single reading. `reason` is stable; the questions are for MORICE."""

    reason: str
    question_en: str
    question_sw: str
    rest: str = ""


# ---------- vocabulary ----------

_SW_UNITS = {
    "moja": 1, "mbili": 2, "tatu": 3, "nne": 4, "tano": 5,
    "sita": 6, "saba": 7, "nane": 8, "tisa": 9,
}
_SW_TENS = {
    "kumi": 10, "ishirini": 20, "thelathini": 30, "arobaini": 40, "hamsini": 50,
}
_SW_NUMBER = (
    r"(?:(?:" + "|".join(_SW_TENS) + r")(?:\s+na\s+(?:" + "|".join(_SW_UNITS) + r"))?"
    r"|" + "|".join(_SW_UNITS) + r")"
)
_EN_NUMBERS = {
    "a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5,
    "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10, "eleven": 11,
    "twelve": 12, "fifteen": 15, "twenty": 20, "thirty": 30, "forty": 40,
    "forty-five": 45, "forty five": 45,
}
_EN_NUMBER = r"(?:" + "|".join(sorted(_EN_NUMBERS, key=len, reverse=True)) + r")"
_NUMBER = rf"(?:\d{{1,3}}|{_SW_NUMBER}|{_EN_NUMBER})"

_WEEKDAYS = {
    "monday": 0, "mon": 0, "jumatatu": 0,
    "tuesday": 1, "tue": 1, "tues": 1, "jumanne": 1,
    "wednesday": 2, "wed": 2, "jumatano": 2,
    "thursday": 3, "thu": 3, "thur": 3, "thurs": 3, "alhamisi": 3, "alhamis": 3,
    "friday": 4, "fri": 4, "ijumaa": 4,
    "saturday": 5, "sat": 5, "jumamosi": 5,
    "sunday": 6, "sun": 6, "jumapili": 6,
}
_WEEKDAY = r"(?:" + "|".join(sorted(_WEEKDAYS, key=len, reverse=True)) + r")"

_MONTHS = {
    "january": 1, "jan": 1, "januari": 1,
    "february": 2, "feb": 2, "februari": 2,
    "march": 3, "mar": 3, "machi": 3,
    "april": 4, "apr": 4, "aprili": 4,
    "may": 5, "mei": 5,
    "june": 6, "jun": 6, "juni": 6,
    "july": 7, "jul": 7, "julai": 7,
    "august": 8, "aug": 8, "agosti": 8,
    "september": 9, "sep": 9, "sept": 9, "septemba": 9,
    "october": 10, "oct": 10, "oktoba": 10,
    "november": 11, "nov": 11, "novemba": 11,
    "december": 12, "dec": 12, "desemba": 12,
}
_MONTH = r"(?:" + "|".join(sorted(_MONTHS, key=len, reverse=True)) + r")"

_EN_WEEKDAY_NAMES = (
    "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday",
)
_SW_WEEKDAY_NAMES = (
    "Jumatatu", "Jumanne", "Jumatano", "Alhamisi", "Ijumaa", "Jumamosi", "Jumapili",
)
_EN_MONTH_NAMES = (
    "January", "February", "March", "April", "May", "June", "July", "August",
    "September", "October", "November", "December",
)
_SW_MONTH_NAMES = (
    "Januari", "Februari", "Machi", "Aprili", "Mei", "Juni", "Julai", "Agosti",
    "Septemba", "Oktoba", "Novemba", "Desemba",
)
_SW_HOUR_WORDS = (
    "", "moja", "mbili", "tatu", "nne", "tano", "sita", "saba", "nane", "tisa",
    "kumi", "kumi na moja", "kumi na mbili",
)

# The parts of the day, as 24-hour ranges a time in that part can fall in.
# Used to reject a reading that contradicts its own words ("saa nne jioni" is
# ten o'clock by the Swahili count, and ten is not jioni).
_PERIOD_HOURS = {
    "alfajiri": range(3, 7),
    "asubuhi": range(5, 12),
    "mchana": range(12, 17),
    "alasiri": range(15, 18),
    "jioni": range(16, 20),
    "usiku": range(19, 24),
    "morning": range(3, 12),
    "afternoon": range(12, 18),
    "evening": range(16, 22),
    "night": range(18, 24),
}
_PM_PERIODS = {"mchana", "alasiri", "jioni", "afternoon", "evening"}
_AM_PERIODS = {"alfajiri", "asubuhi", "morning"}
_SW_PERIOD = r"(?:alfajiri|asubuhi|mchana|alasiri|jioni|usiku)"
_EN_PERIOD = r"(?:in\s+the\s+(?:morning|afternoon|evening)|at\s+night)"


def _flags(pattern: str) -> re.Pattern[str]:
    return re.compile(pattern, re.IGNORECASE | re.VERBOSE)


# ---------- relative durations ("in two hours", "baada ya dakika 30") ----------

_RELATIVE = _flags(
    rf"""
    \b(?:
        in\s+(?P<en_half>half\s+an\s+hour)
      | in\s+(?P<en_n>{_NUMBER})\s+(?P<en_unit>minutes?|mins?|hours?|hrs?|days?|weeks?)
      | baada\s+ya\s+(?P<sw_half>nusu\s+saa)
      | baada\s+ya\s+(?P<sw_unit>dakika|saa|masaa|siku|wiki)\s+(?P<sw_n>{_NUMBER})
    )\b
    """
)

# ---------- dates ----------

_ISO_DATE = _flags(r"\b(?P<y>\d{4})-(?P<m>\d{2})-(?P<d>\d{2})\b")
_NUMERIC_DATE = _flags(
    r"\b(?:on\s+|tarehe\s+)?(?P<a>\d{1,2})[/.](?P<b>\d{1,2})(?:[/.](?P<y>\d{4}|\d{2}))?\b"
    r"(?!\s*(?:a\.?m|p\.?m)\b)"
)
_DAY_MONTH = _flags(
    rf"""
    \b(?:on\s+|tarehe\s+)?(?:the\s+)?
    (?P<d>\d{{1,2}})(?:st|nd|rd|th)?\s+(?:of\s+)?(?P<mon>{_MONTH})\b
    (?:,?\s+(?P<y>\d{{4}}))?
    """
)
_MONTH_DAY = _flags(
    rf"""
    \b(?:on\s+)?(?P<mon>{_MONTH})\s+(?:the\s+)?(?P<d>\d{{1,2}})(?:st|nd|rd|th)?\b
    (?:,?\s+(?P<y>\d{{4}}))?
    """
)
_SW_DAY_OF_MONTH = _flags(
    rf"""
    \btarehe\s+(?P<d>\d{{1,2}}|{_SW_NUMBER})
    (?:\s+(?:ya\s+)?mwezi\s+(?:wa\s+)?(?P<m>\d{{1,2}}|{_SW_NUMBER}))?\b
    """
)
_EN_DAY_OF_MONTH = _flags(r"\bon\s+the\s+(?P<d>\d{1,2})(?:st|nd|rd|th)\b")

_RELATIVE_DAY = _flags(
    r"""
    \b(?:
        (?P<d2>day\s+after\s+tomorrow|kesho\s*kutwa)
      | (?P<d3>mtondo)
      | (?P<d1>tomorrow|kesho)
      | (?P<d0>today|leo)
      | (?P<tonight>tonight)
      | this\s+(?P<this_part>morning|afternoon|evening)
    )\b
    """
)
_WEEKDAY_DATE = _flags(
    rf"""
    \b(?:on\s+|siku\s+ya\s+)?
    (?P<next_before>next\s+|this\s+|coming\s+)?
    (?P<wd>{_WEEKDAY})
    (?P<next_after>\s+(?:ijayo|hii|wiki\s+ijayo|next\s+week))?\b
    """
)
# Phrases that name a period but no day or hour. Recognised so they can be
# asked about, instead of being ignored and the reminder landing on today.
_VAGUE = _flags(
    r"""
    \b(?:next\s+(?:week|month|year)|wiki\s+ijayo|mwezi\s+ujao|mwaka\s+ujao
       |soon|later|sometime|someday|baadaye|siku\s+moja|hivi\s+karibuni)\b
    """
)

# ---------- times ----------

_SW_TIME = _flags(
    rf"""
    \bsaa\s+(?:ya\s+)?
    (?P<h>\d{{1,2}}|{_SW_NUMBER})
    (?::(?P<colon_m>[0-5]\d))?
    (?:\s+(?:
        na\s+(?P<nusu>nusu)
      | na\s+(?P<robo>robo)
      | (?P<kasorobo>kaso\s*robo)
      | na\s+dakika\s+(?P<plus>\d{{1,2}}|{_SW_NUMBER})
      | kasoro\s+dakika\s+(?P<minus>\d{{1,2}}|{_SW_NUMBER})
    ))?
    (?:\s+kamili)?
    (?:\s+(?:za|ya)?\s*(?P<period>{_SW_PERIOD}|{_EN_PERIOD}))?
    (?![\w:])
    """
)
_EN_AMPM = _flags(
    rf"""
    \b(?:at\s+|by\s+)?(?P<h>\d{{1,2}})(?:[:.](?P<m>[0-5]\d))?\s*
    (?P<ap>a\.?m\.?|p\.?m\.?)(?![\w])
    """
)
_EN_CLOCK = _flags(
    rf"""
    \b(?:at\s+|by\s+)?(?P<h>[01]?\d|2[0-3]):(?P<m>[0-5]\d)(?![\w:])
    (?:\s+(?:hrs|hours))?
    (?:\s+(?:za|ya)?\s*(?P<period>{_SW_PERIOD}|{_EN_PERIOD}))?
    """
)
_EN_BARE_HOUR = _flags(
    rf"""
    \bat\s+(?P<h>\d{{1,2}})(?:\s*o'?clock)?(?![\w:./-])
    (?:\s+(?:za|ya)?\s*(?P<period>{_SW_PERIOD}|{_EN_PERIOD}))?
    """
)
_NOON = _flags(r"\b(?:at\s+)?(?:noon|midday|mid-day)\b")
_MIDNIGHT = _flags(r"\b(?:at\s+)?midnight\b")
_LOOSE_PERIOD = _flags(rf"\b(?P<period>{_SW_PERIOD}|{_EN_PERIOD})(?![\w])")

# Words left dangling once the date and time are cut out of a sentence.
_EDGE_NOISE = _flags(
    r"""
    ^(?:[\s,.;:!?-]|\b(?:to|that|about|on|at|by|for|kuhusu|kwamba|mnamo|siku\s+ya)\b)+
    |
    (?:[\s,.;:!?-]|\b(?:on|at|by|for|mnamo|siku\s+ya|ya|na)\b)+$
    """
)


# ---------- number helpers ----------


def _number(text: str) -> int | None:
    """A numeral or a Swahili/English number word, as an int."""
    word = " ".join(text.lower().split())
    if word.isdigit():
        return int(word)
    if word in _EN_NUMBERS:
        return _EN_NUMBERS[word]
    if word in _SW_UNITS:
        return _SW_UNITS[word]
    tens, _, unit = word.partition(" na ")
    if tens in _SW_TENS:
        if not unit:
            return _SW_TENS[tens]
        if unit in _SW_UNITS:
            return _SW_TENS[tens] + _SW_UNITS[unit]
    return None


def _period_key(raw: str | None) -> str | None:
    """Normalise "in the evening" / "jioni" to one vocabulary word."""
    if not raw:
        return None
    word = raw.lower().split()[-1]
    return word if word in _PERIOD_HOURS else None


# ---------- parsing ----------


@dataclass
class _Found:
    """What one pass over the text turned up."""

    spans: list[tuple[int, int]]
    day: date | None = None
    clock: time | None = None
    moment: datetime | None = None  # a relative duration fixes both at once
    problem: Unclear | None = None
    dates_seen: int = 0


def resolve(text: str, now: datetime) -> Resolved | Unclear:
    """Turn the date and time in `text` into one moment, or a question.

    `now` may be in any zone (or naive, read as UTC); it is converted to the
    local zone first, because "tomorrow" is decided by MORICE's calendar and
    not by the server's.
    """
    zone = local_zone()
    aware_now = now if now.tzinfo is not None else now.replace(tzinfo=timezone.utc)
    local_now = aware_now.astimezone(zone)

    found = _Found(spans=[])
    _find_relative(text, local_now, found)
    if found.moment is None:
        _find_date(text, local_now, found)
        _find_time(text, found)

    rest = _remainder(text, found.spans)

    if found.problem is not None:
        return _with_rest(found.problem, rest)

    if found.moment is not None:
        return Resolved(when=found.moment, rest=rest)

    if found.dates_seen > 1:
        return Unclear(
            "two_dates",
            "I found more than one date in that. Which day do you mean?",
            "Nimeona tarehe zaidi ya moja. Unamaanisha siku gani?",
            rest,
        )

    vague = _VAGUE.search(text)
    if found.day is None and vague is not None:
        return Unclear(
            "vague_date",
            f'"{vague.group(0)}" is not a specific day. Which day, and at what time?',
            f'"{vague.group(0)}" si siku maalum. Siku gani, na saa ngapi?',
            rest,
        )

    if found.day is None and found.clock is None:
        return Unclear(
            "no_when",
            "When should I remind you? Give me a day and a time.",
            "Nikukumbushe lini? Nipe siku na saa.",
            rest,
        )

    if found.clock is None:
        day_en = describe_date(found.day, "en")
        day_sw = describe_date(found.day, "sw")
        return Unclear(
            "no_time",
            f"What time on {day_en}?",
            f"Saa ngapi {day_sw}?",
            rest,
        )

    if found.day is None:
        candidate = datetime.combine(local_now.date(), found.clock, tzinfo=zone)
        if candidate <= local_now:
            return Unclear(
                "time_passed_today",
                f"{candidate:%H:%M} has already passed today. Do you mean tomorrow?",
                f"{describe_clock_sw(candidate)} ya leo imeshapita. Unamaanisha kesho?",
                rest,
            )
        return Resolved(when=candidate, rest=rest)

    candidate = datetime.combine(found.day, found.clock, tzinfo=zone)
    if candidate <= local_now:
        return Unclear(
            "past",
            f"{describe(candidate, 'en')} is already in the past. When did you mean?",
            f"{describe(candidate, 'sw')} imeshapita. Ulimaanisha lini?",
            rest,
        )
    return Resolved(when=candidate, rest=rest)


def _with_rest(problem: Unclear, rest: str) -> Unclear:
    return Unclear(problem.reason, problem.question_en, problem.question_sw, rest)


def _find_relative(text: str, local_now: datetime, found: _Found) -> None:
    match = _RELATIVE.search(text)
    if match is None:
        return
    found.spans.append(match.span())

    if match["en_half"] or match["sw_half"]:
        delta = timedelta(minutes=30)
    else:
        raw_n = match["en_n"] or match["sw_n"]
        unit = (match["en_unit"] or match["sw_unit"]).lower()
        count = _number(raw_n)
        if count is None or count <= 0:
            found.problem = Unclear(
                "invalid",
                "I could not read that duration. How long from now?",
                "Sijaelewa muda huo. Baada ya muda gani?",
            )
            return
        if unit.startswith(("min", "dakika")):
            delta = timedelta(minutes=count)
        elif unit.startswith(("hour", "hr", "saa", "masaa")):
            delta = timedelta(hours=count)
        elif unit.startswith(("day", "siku")):
            delta = timedelta(days=count)
        else:
            delta = timedelta(weeks=count)

    # Whole minutes: a reminder at 16:00:37 is a reminder at 16:00 that looks
    # wrong on every screen that shows it.
    found.moment = (local_now + delta).replace(second=0, microsecond=0)


def _find_date(text: str, local_now: datetime, found: _Found) -> None:
    today = local_now.date()

    def claim(match: re.Match[str], day: date | None) -> None:
        found.spans.append(match.span())
        found.dates_seen += 1
        if found.day is None:
            found.day = day

    for match in _ISO_DATE.finditer(text):
        claim(match, _safe_date(int(match["y"]), int(match["m"]), int(match["d"]), found))

    for match in _DAY_MONTH.finditer(text):
        claim(match, _dated(match["d"], _MONTHS[match["mon"].lower()], match["y"], today, found))
    for match in _MONTH_DAY.finditer(text):
        if _overlaps(match.span(), found.spans):
            continue
        claim(match, _dated(match["d"], _MONTHS[match["mon"].lower()], match["y"], today, found))

    for match in _NUMERIC_DATE.finditer(text):
        if _overlaps(match.span(), found.spans):
            continue
        first, second = int(match["a"]), int(match["b"])
        if first <= 12 and second <= 12 and first != second:
            found.spans.append(match.span())
            found.problem = Unclear(
                "day_month_order",
                f'"{match.group(0).strip()}" could be day/month or month/day. '
                "Say it with the month name, like 5 March.",
                f'"{match.group(0).strip()}" inaweza kuwa siku/mwezi au mwezi/siku. '
                "Taja jina la mwezi, kama tarehe 5 Machi.",
            )
            return
        day_number, month_number = (first, second) if first > 12 else (second, first)
        if first == second:
            day_number = month_number = first
        claim(match, _dated(str(day_number), month_number, match["y"], today, found))

    for match in _SW_DAY_OF_MONTH.finditer(text):
        if _overlaps(match.span(), found.spans):
            continue
        day_number = _number(match["d"])
        month_number = _number(match["m"]) if match["m"] else None
        claim(match, _day_of_month(day_number, month_number, today, found))
    for match in _EN_DAY_OF_MONTH.finditer(text):
        if _overlaps(match.span(), found.spans):
            continue
        claim(match, _day_of_month(int(match["d"]), None, today, found))

    for match in _RELATIVE_DAY.finditer(text):
        if _overlaps(match.span(), found.spans):
            continue
        if match["d2"]:
            claim(match, today + timedelta(days=2))
        elif match["d3"]:
            claim(match, today + timedelta(days=3))
        elif match["d1"]:
            claim(match, today + timedelta(days=1))
        else:
            # today, tonight, "this evening": the day is known; any part of the
            # day they name is read later, with the time.
            claim(match, today)
            if match["tonight"] or match["this_part"]:
                # Leave the word in place for _find_time to read as a period.
                found.spans.pop()
                found.spans.append((match.start(), match.start()))

    for match in _WEEKDAY_DATE.finditer(text):
        if _overlaps(match.span(), found.spans):
            continue
        target = _WEEKDAYS[match["wd"].lower()]
        marker = ((match["next_before"] or "") + (match["next_after"] or "")).lower()
        ahead = (target - today.weekday()) % 7
        if "wiki ijayo" in marker or "next week" in marker:
            monday = today + timedelta(days=7 - today.weekday())
            claim(match, monday + timedelta(days=target))
        elif ahead == 0 and not marker.strip():
            found.spans.append(match.span())
            name_en, name_sw = _EN_WEEKDAY_NAMES[target], _SW_WEEKDAY_NAMES[target]
            found.problem = Unclear(
                "weekday_is_today",
                f"Today is {name_en}. Do you mean today, or {name_en} next week?",
                f"Leo ni {name_sw}. Unamaanisha leo, au {name_sw} wiki ijayo?",
            )
            return
        elif ahead == 0:
            claim(match, today + timedelta(days=7) if "this" not in marker and "hii" not in marker else today)
        else:
            claim(match, today + timedelta(days=ahead))


def _find_time(text: str, found: _Found) -> None:
    if found.problem is not None:
        return

    for pattern, reader in (
        (_SW_TIME, _read_sw_time),
        (_EN_AMPM, _read_en_ampm),
        (_EN_CLOCK, _read_en_clock),
        (_EN_BARE_HOUR, _read_en_bare),
    ):
        for match in pattern.finditer(text):
            if _overlaps(match.span(), found.spans):
                continue
            found.spans.append(match.span())
            result = reader(match, text)
            if isinstance(result, Unclear):
                found.problem = result
            else:
                found.clock = result
            _swallow_loose_period(text, found)
            return

    match = _NOON.search(text)
    if match is not None and not _overlaps(match.span(), found.spans):
        found.spans.append(match.span())
        found.clock = time(12, 0)
        return

    match = _MIDNIGHT.search(text)
    if match is not None and not _overlaps(match.span(), found.spans):
        found.spans.append(match.span())
        found.problem = Unclear(
            "midnight",
            "Midnight sits between two days. Say 23:59 for the end of the day, "
            "or 00:01 for the start of it.",
            "Saa sita usiku iko kati ya siku mbili. Sema 23:59 kwa mwisho wa "
            "siku, au 00:01 kwa mwanzo wake.",
        )
        return

    # A part of the day with no hour: "tomorrow evening", "kesho jioni".
    loose = _loose_period(text, found)
    if loose is not None:
        word = loose.group(0).strip()
        found.problem = Unclear(
            "no_exact_time",
            f'What time, exactly? "{word}" is not an hour.',
            f'Saa ngapi hasa? "{word}" si saa kamili.',
        )


def _loose_period(text: str, found: _Found) -> re.Match[str] | None:
    for match in _LOOSE_PERIOD.finditer(text):
        if not _overlaps(match.span(), found.spans):
            return match
    # Bare English parts of the day too: "tomorrow evening" names no hour any
    # more than "kesho jioni" does, and _LOOSE_PERIOD only knows the longer
    # "in the evening" forms.
    for match in _flags(
        r"\b(?:tonight|(?:this\s+)?(?:morning|afternoon|evening)|night)\b"
    ).finditer(text):
        return match
    return None


def _swallow_loose_period(text: str, found: _Found) -> None:
    """Remove "tonight" / "this evening" from the remainder once it is used."""
    for match in _flags(r"\b(?:tonight|this\s+(?:morning|afternoon|evening))\b").finditer(text):
        found.spans.append(match.span())


def _trailing_period(text: str, match: re.Match[str]) -> str | None:
    """A part-of-day word anywhere in the text that this time has not claimed.

    "kesho jioni saa kumi" and "tonight at 8" put the period before the hour,
    where the time pattern itself cannot see it.
    """
    for other in _flags(
        rf"\b(?P<period>{_SW_PERIOD}|morning|afternoon|evening|tonight|night)\b"
    ).finditer(text):
        if other.start() >= match.start() and other.end() <= match.end():
            continue
        word = other["period"].lower()
        return "night" if word == "tonight" else word
    return None


def _read_sw_time(match: re.Match[str], text: str) -> time | Unclear:
    count = _number(match["h"])
    if count is None or not 1 <= count <= 12:
        return Unclear(
            "invalid",
            f'"{match.group(0).strip()}" is not a time I can read.',
            f'Sijaelewa "{match.group(0).strip()}" kama saa.',
        )

    minutes = 0
    if match["colon_m"]:
        minutes = int(match["colon_m"])
    elif match["nusu"]:
        minutes = 30
    elif match["robo"]:
        minutes = 15
    elif match["kasorobo"]:
        minutes = -15
    elif match["plus"]:
        minutes = _number(match["plus"]) or 0
    elif match["minus"]:
        minutes = -(_number(match["minus"]) or 0)
    if not -59 <= minutes <= 59:
        return Unclear(
            "invalid",
            "Those minutes do not make a time. What time did you mean?",
            "Dakika hizo hazileti saa sahihi. Ulimaanisha saa ngapi?",
        )

    period = _period_key(match["period"]) or _trailing_period(text, match)

    # The Swahili clock starts at sunrise: saa moja is seven, saa kumi is four.
    western = (count + 6) % 12  # 0 means twelve
    if period is None:
        early = time(western, 0)
        late = time(western + 12, 0)
        words = _SW_HOUR_WORDS[count]
        return Unclear(
            "am_pm",
            f"Saa {words} is {early:%H:%M} or {late:%H:%M}. Which one?",
            f"Saa {words} asubuhi ({early:%H:%M}) au jioni ({late:%H:%M})?",
        )

    if period == "usiku" or period == "night":
        if count >= 6:
            # Saa sita usiku onward is after midnight, and whether that night
            # belongs to today or tomorrow is exactly what cannot be assumed.
            hour = western
            return Unclear(
                "late_night",
                f"That is {hour:02d}:00 in the small hours. Give me the calendar "
                "date and the time as 24-hour, like 02:00.",
                f"Hiyo ni {hour:02d}:00 baada ya saa sita usiku. Nipe tarehe na "
                "saa kwa mfumo wa saa 24, kama 02:00.",
            )
        hour = western + 12
    elif period in _PM_PERIODS:
        hour = 12 if western == 0 else western + 12
    else:
        hour = western

    if hour not in _PERIOD_HOURS[period]:
        # The count and the part of the day disagree. The usual cause is the
        # Western hour said after "saa" - "saa nne jioni" meaning 4 pm.
        alternative = count % 12 + (12 if period in _PM_PERIODS or period in ("usiku", "night") else 0)
        if alternative in _PERIOD_HOURS[period]:
            return Unclear(
                "clock_style",
                f'"{match.group(0).strip()}" is {hour:02d}:00 by the Swahili count, '
                f"which is not {period}. Do you mean {alternative:02d}:00?",
                f'"{match.group(0).strip()}" ni {hour:02d}:00 kwa saa za Kiswahili, '
                f"ambayo si {period}. Unamaanisha {alternative:02d}:00?",
            )
        return Unclear(
            "invalid",
            f'"{match.group(0).strip()}" does not fit together. What time did you mean?',
            f'"{match.group(0).strip()}" haieleweki. Ulimaanisha saa ngapi?',
        )

    return _shift(hour, minutes)


def _shift(hour: int, minutes: int) -> time | Unclear:
    """Apply minutes that may be negative ("kasorobo" is a quarter to)."""
    total = hour * 60 + minutes
    if not 0 <= total < 24 * 60:
        return Unclear(
            "invalid",
            "That time crosses midnight. Say it as 24-hour, like 23:45.",
            "Saa hiyo inavuka saa sita usiku. Itaje kwa saa 24, kama 23:45.",
        )
    return time(total // 60, total % 60)


def _read_en_ampm(match: re.Match[str], text: str) -> time | Unclear:
    hour = int(match["h"])
    minutes = int(match["m"] or 0)
    if not 1 <= hour <= 12:
        return Unclear(
            "invalid",
            f'"{match.group(0).strip()}" is not a time I can read.',
            f'Sijaelewa "{match.group(0).strip()}" kama saa.',
        )
    afternoon = match["ap"].lower().startswith("p")
    hour = hour % 12 + (12 if afternoon else 0)
    return time(hour, minutes)


def _read_en_clock(match: re.Match[str], text: str) -> time | Unclear:
    hour = int(match["h"])
    minutes = int(match["m"])
    period = _period_key(match["period"]) or _trailing_period(text, match)
    if hour == 0 or hour >= 13:
        return time(hour, minutes)  # unambiguous on a 24-hour clock
    if period is None and match["h"].startswith("0"):
        # A zero-padded hour is 24-hour notation: nobody writes "08:30" for
        # half past eight at night. "8:30" carries no such signal and is asked
        # about; a stated part of the day still outranks the padding.
        return time(hour, minutes)
    return _with_period(hour, minutes, period, match.group(0).strip())


def _read_en_bare(match: re.Match[str], text: str) -> time | Unclear:
    hour = int(match["h"])
    if hour > 23:
        return Unclear(
            "invalid",
            f'"{match.group(0).strip()}" is not a time I can read.',
            f'Sijaelewa "{match.group(0).strip()}" kama saa.',
        )
    if hour == 0 or hour >= 13:
        return time(hour, 0)
    period = _period_key(match["period"]) or _trailing_period(text, match)
    return _with_period(hour, 0, period, match.group(0).strip())


def _with_period(
    hour: int, minutes: int, period: str | None, said: str
) -> time | Unclear:
    """A 1-12 hour, made exact by a part of the day — or asked about."""
    if period is None:
        early = time(hour % 12, minutes)
        late = time(hour % 12 + 12, minutes)
        return Unclear(
            "am_pm",
            f"{early:%H:%M} in the morning, or {late:%H:%M}?",
            f"{early:%H:%M} asubuhi, au {late:%H:%M}?",
        )
    if period in ("night", "usiku"):
        if hour == 12 or hour <= 5:
            return Unclear(
                "late_night",
                f'"{said}" at night is around or after midnight. Give me the '
                "calendar date and the time as 24-hour, like 02:00.",
                f'"{said}" usiku ni karibu au baada ya saa sita usiku. Nipe '
                "tarehe na saa kwa mfumo wa saa 24, kama 02:00.",
            )
        resolved = hour + 12
    elif period in _PM_PERIODS:
        resolved = 12 if hour == 12 else hour + 12
    else:
        resolved = 0 if hour == 12 else hour

    if resolved not in _PERIOD_HOURS[period]:
        return Unclear(
            "invalid",
            f'"{said}" and "{period}" do not fit together. What time did you mean?',
            f'"{said}" na "{period}" haviendani. Ulimaanisha saa ngapi?',
        )
    return time(resolved, minutes)


# ---------- date helpers ----------


def _safe_date(year: int, month: int, day: int, found: _Found) -> date | None:
    try:
        return date(year, month, day)
    except ValueError:
        found.problem = Unclear(
            "invalid",
            f"{day}/{month}/{year} is not a real date. Which day did you mean?",
            f"{day}/{month}/{year} si tarehe halisi. Ulimaanisha siku gani?",
        )
        return None


def _dated(
    day_text: str, month: int, year_text: str | None, today: date, found: _Found
) -> date | None:
    """A day and month, in the stated year or else the next time it comes."""
    day_number = int(day_text)
    if year_text:
        year = int(year_text)
        if year < 100:
            year += 2000
        return _safe_date(year, month, day_number, found)
    candidate = _safe_date(today.year, month, day_number, found)
    if candidate is not None and candidate < today:
        return _safe_date(today.year + 1, month, day_number, found)
    return candidate


def _day_of_month(
    day_number: int | None, month: int | None, today: date, found: _Found
) -> date | None:
    """ "tarehe 20" - the 20th of this month, or of next if it has gone by."""
    if day_number is None:
        return None
    if month is not None:
        return _dated(str(day_number), month, None, today, found)
    candidate = _safe_date(today.year, today.month, day_number, found)
    if candidate is None or candidate >= today:
        return candidate
    year, next_month = (today.year + 1, 1) if today.month == 12 else (today.year, today.month + 1)
    found.problem = None
    return _safe_date(year, next_month, day_number, found)


def _overlaps(span: tuple[int, int], spans: list[tuple[int, int]]) -> bool:
    start, end = span
    return any(start < other_end and other_start < end for other_start, other_end in spans)


def _remainder(text: str, spans: list[tuple[int, int]]) -> str:
    """The sentence with every date and time expression cut out."""
    pieces: list[str] = []
    cursor = 0
    for start, end in sorted(spans):
        if start > cursor:
            pieces.append(text[cursor:start])
        cursor = max(cursor, end)
    pieces.append(text[cursor:])
    rest = " ".join(" ".join(pieces).split())

    # Cutting "tomorrow at 4pm" out of a sentence leaves the words that joined
    # it on. Trim until nothing more comes off.
    previous = None
    while previous != rest:
        previous = rest
        rest = _EDGE_NOISE.sub("", rest).strip()
    return rest


# ---------- saying a moment back ----------


def describe_date(day: date | None, language: str = "en") -> str:
    if day is None:
        return ""
    if language == "sw":
        return (
            f"{_SW_WEEKDAY_NAMES[day.weekday()]} tarehe {day.day} "
            f"{_SW_MONTH_NAMES[day.month - 1]} {day.year}"
        )
    return (
        f"{_EN_WEEKDAY_NAMES[day.weekday()]} {day.day} "
        f"{_EN_MONTH_NAMES[day.month - 1]} {day.year}"
    )


def describe_clock_sw(moment: datetime | time) -> str:
    """A time on the Swahili clock: 16:00 is "saa kumi jioni"."""
    hour, minute = moment.hour, moment.minute
    count = (hour - 6) % 12 or 12
    if hour < 4:
        period = "usiku"
    elif hour < 6:
        period = "alfajiri"
    elif hour < 12:
        period = "asubuhi"
    elif hour < 16:
        period = "mchana"
    elif hour < 19:
        period = "jioni"
    else:
        period = "usiku"

    if minute == 0:
        tail = ""
    elif minute == 30:
        tail = " na nusu"
    elif minute == 15:
        tail = " na robo"
    else:
        tail = f" na dakika {minute}"
    return f"saa {_SW_HOUR_WORDS[count]}{tail} {period}"


def describe(moment: datetime, language: str = "en") -> str:
    """The exact moment, in words he can check at a glance.

    Both the 24-hour figure and the spoken form are given, because the figure
    is what removes doubt and the spoken form is what he said.
    """
    local = moment.astimezone(local_zone())
    if language == "sw":
        return (
            f"{describe_date(local.date(), 'sw')}, {describe_clock_sw(local)} "
            f"({local:%H:%M})"
        )
    twelve = local.strftime("%I:%M %p").lstrip("0")
    return f"{describe_date(local.date(), 'en')} at {local:%H:%M} ({twelve})"
