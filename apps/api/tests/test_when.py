"""Tests for the date and time resolver.

The property under test is not "it parses dates". It is that the resolver
never guesses: every expression here either produces exactly one moment or a
named reason it could not. A reminder silently set for the wrong hour is the
failure, so the cases that must be REFUSED matter as much as the ones that
must resolve.
"""

from datetime import datetime, timezone

import pytest

from src.core import when
from src.core.when import Resolved, Unclear

# Tuesday 17 November 2026, 10:00 in Dar es Salaam - written as UTC so the
# tests also prove the conversion to local time happens before "tomorrow" is
# decided.
NOW = datetime(2026, 11, 17, 7, 0, tzinfo=timezone.utc)


def _resolved(text: str, now: datetime = NOW) -> Resolved:
    result = when.resolve(text, now)
    assert isinstance(result, Resolved), f"{text!r} was unclear: {result}"
    return result


def _unclear(text: str, now: datetime = NOW) -> Unclear:
    result = when.resolve(text, now)
    assert isinstance(result, Unclear), f"{text!r} resolved to {result}"
    return result


def _local(result: Resolved) -> str:
    return result.when.strftime("%Y-%m-%d %H:%M %z")


# ---------- the sentence the release is built around ----------

def test_the_oxford_reminder_resolves_to_four_in_the_afternoon_tomorrow() -> None:
    result = _resolved("kuangalia Oxford application kesho saa kumi jioni")

    assert _local(result) == "2026-11-18 16:00 +0300"
    assert result.rest == "kuangalia Oxford application"


def test_the_result_is_in_dar_es_salaam_time() -> None:
    result = _resolved("kesho saa kumi jioni")
    assert result.when.utcoffset().total_seconds() == 3 * 3600


def test_tomorrow_is_decided_by_his_calendar_not_the_servers() -> None:
    """22:30 UTC on the 17th is already the 18th in Dar es Salaam."""
    late_evening_utc = datetime(2026, 11, 17, 22, 30, tzinfo=timezone.utc)
    result = _resolved("kesho saa nne asubuhi", late_evening_utc)
    assert _local(result) == "2026-11-19 10:00 +0300"


# ---------- the Swahili clock ----------

@pytest.mark.parametrize(
    ("said", "expected"),
    [
        ("kesho saa moja asubuhi", "07:00"),
        ("kesho saa tano asubuhi", "11:00"),
        ("kesho saa kumi na mbili asubuhi", "06:00"),
        ("kesho saa sita mchana", "12:00"),
        ("kesho saa nane mchana", "14:00"),
        ("kesho saa tisa alasiri", "15:00"),
        ("kesho saa kumi jioni", "16:00"),
        ("kesho saa kumi na moja jioni", "17:00"),
        ("kesho saa kumi na mbili jioni", "18:00"),
        ("kesho saa moja usiku", "19:00"),
        ("kesho saa tatu usiku", "21:00"),
        ("kesho saa kumi na moja alfajiri", "05:00"),
        ("kesho saa 10 jioni", "16:00"),
        ("kesho saa kumi na nusu jioni", "16:30"),
        ("kesho saa kumi na robo jioni", "16:15"),
        ("kesho saa kumi na moja kasorobo jioni", "16:45"),
        ("kesho saa kumi na dakika ishirini jioni", "16:20"),
        ("kesho saa kumi kamili jioni", "16:00"),
        ("kesho saa kumi za jioni", "16:00"),
        ("kesho jioni saa kumi", "16:00"),
    ],
)
def test_swahili_hours_count_from_sunrise(said: str, expected: str) -> None:
    assert _resolved(said).when.strftime("%H:%M") == expected


def test_a_swahili_hour_with_no_part_of_day_is_asked_about() -> None:
    result = _unclear("kesho saa kumi")
    assert result.reason == "am_pm"
    assert "04:00" in result.question_sw and "16:00" in result.question_sw


def test_the_western_hour_said_after_saa_is_not_silently_accepted() -> None:
    """ "saa nne jioni" is 22:00 by the Swahili count, and 22:00 is not jioni."""
    result = _unclear("kesho saa nne jioni")
    assert result.reason == "clock_style"
    assert "16:00" in result.question_sw


def test_the_small_hours_are_asked_about_rather_than_assigned_a_day() -> None:
    assert _unclear("kesho saa nane usiku").reason == "late_night"
    assert _unclear("tomorrow at midnight").reason == "midnight"


# ---------- English and mixed ----------

@pytest.mark.parametrize(
    ("said", "expected"),
    [
        ("tomorrow at 4pm", "2026-11-18 16:00"),
        ("tomorrow at 4:30 pm", "2026-11-18 16:30"),
        ("tomorrow at 16:00", "2026-11-18 16:00"),
        ("tomorrow at 9 a.m.", "2026-11-18 09:00"),
        ("tomorrow at 4 in the afternoon", "2026-11-18 16:00"),
        ("tomorrow at noon", "2026-11-18 12:00"),
        ("today at 5pm", "2026-11-17 17:00"),
        ("tonight at 8", "2026-11-17 20:00"),
        ("day after tomorrow at 10am", "2026-11-19 10:00"),
        ("kesho kutwa saa nne asubuhi", "2026-11-19 10:00"),
        ("kesho at 4pm", "2026-11-18 16:00"),
        ("tomorrow saa kumi jioni", "2026-11-18 16:00"),
        ("on Friday at 3pm", "2026-11-20 15:00"),
        ("Ijumaa saa tisa alasiri", "2026-11-20 15:00"),
        ("next Monday at 9am", "2026-11-23 09:00"),
        ("Jumatatu wiki ijayo saa tatu asubuhi", "2026-11-23 09:00"),
        ("on 20 November at 2pm", "2026-11-20 14:00"),
        ("November 20th at 2pm", "2026-11-20 14:00"),
        ("tarehe 20 Novemba saa nane mchana", "2026-11-20 14:00"),
        ("tarehe 20 saa nane mchana", "2026-11-20 14:00"),
        ("2026-12-01 at 08:30", "2026-12-01 08:30"),
        ("25/12 at 9am", "2026-12-25 09:00"),
        ("12am tomorrow", "2026-11-18 00:00"),
        ("12pm tomorrow", "2026-11-18 12:00"),
    ],
)
def test_english_and_mixed_expressions(said: str, expected: str) -> None:
    assert _resolved(said).when.strftime("%Y-%m-%d %H:%M") == expected


def test_a_date_already_gone_this_year_means_next_year() -> None:
    assert _resolved("on 5 March at 9am").when.strftime("%Y-%m-%d") == "2027-03-05"


def test_a_day_of_month_already_gone_means_next_month() -> None:
    assert _resolved("tarehe 3 saa nne asubuhi").when.strftime("%Y-%m-%d") == "2026-12-03"


def test_a_time_with_no_date_means_today_when_it_is_still_ahead() -> None:
    assert _local(_resolved("at 5pm")) == "2026-11-17 17:00 +0300"


def test_relative_durations() -> None:
    assert _local(_resolved("in 2 hours")) == "2026-11-17 12:00 +0300"
    assert _local(_resolved("in 30 minutes")) == "2026-11-17 10:30 +0300"
    assert _local(_resolved("in half an hour")) == "2026-11-17 10:30 +0300"
    assert _local(_resolved("baada ya saa mbili")) == "2026-11-17 12:00 +0300"
    assert _local(_resolved("baada ya dakika 45")) == "2026-11-17 10:45 +0300"


def test_a_duration_is_not_mistaken_for_a_clock_time() -> None:
    """ "saa mbili" is eight o'clock; "baada ya saa mbili" is in two hours."""
    assert _resolved("baada ya saa mbili").when.hour == 12
    assert _unclear("saa mbili").reason == "am_pm"


# ---------- what must be asked about ----------

@pytest.mark.parametrize(
    ("said", "reason"),
    [
        ("tomorrow at 4", "am_pm"),
        ("tomorrow at 4:30", "am_pm"),
        ("tomorrow", "no_time"),
        ("kesho", "no_time"),
        ("tomorrow evening", "no_exact_time"),
        ("kesho jioni", "no_exact_time"),
        ("call the embassy", "no_when"),
        ("next week at 4pm", "vague_date"),
        ("wiki ijayo", "vague_date"),
        ("03/04 at 9am", "day_month_order"),
        ("at 9am", "time_passed_today"),
        ("today at 8am", "past"),
        ("on Tuesday at 4pm", "weekday_is_today"),
        ("tomorrow or Friday at 4pm", "two_dates"),
        ("on 31 February at 9am", "invalid"),
        ("kesho saa kumi na tatu jioni", "invalid"),
    ],
)
def test_ambiguity_is_asked_about_never_guessed(said: str, reason: str) -> None:
    result = _unclear(said)
    assert result.reason == reason
    # A question in both languages, every time.
    assert result.question_en and result.question_sw


def test_the_question_names_the_day_when_only_the_time_is_missing() -> None:
    result = _unclear("kesho")
    assert "Jumatano tarehe 18 Novemba 2026" in result.question_sw
    assert "Wednesday 18 November 2026" in result.question_en


# ---------- what is left over ----------

@pytest.mark.parametrize(
    ("said", "rest"),
    [
        ("check the Oxford application tomorrow at 4pm", "check the Oxford application"),
        ("tomorrow at 4pm check the Oxford application", "check the Oxford application"),
        ("to call mama on Friday at 3pm", "call mama"),
        ("kumpigia mama kesho saa tatu usiku", "kumpigia mama"),
        ("kuhusu mkutano kesho saa nne asubuhi", "mkutano"),
        ("submit the form by 5pm today", "submit the form"),
    ],
)
def test_the_remainder_is_the_thing_to_be_reminded_about(said: str, rest: str) -> None:
    assert _resolved(said).rest == rest


def test_the_remainder_keeps_its_capitals() -> None:
    assert _resolved("Email Dr Mwakyusa kesho saa nne asubuhi").rest == "Email Dr Mwakyusa"


def test_an_unclear_result_still_carries_the_remainder() -> None:
    assert _unclear("kuangalia Oxford application kesho saa kumi").rest == (
        "kuangalia Oxford application"
    )


# ---------- saying it back ----------

def test_a_moment_is_described_with_the_figure_and_the_spoken_form() -> None:
    moment = _resolved("kesho saa kumi jioni").when

    assert when.describe(moment, "sw") == (
        "Jumatano tarehe 18 Novemba 2026, saa kumi jioni (16:00)"
    )
    assert when.describe(moment, "en") == (
        "Wednesday 18 November 2026 at 16:00 (4:00 PM)"
    )


@pytest.mark.parametrize(
    ("clock", "spoken"),
    [
        ("07:00", "saa moja asubuhi"),
        ("12:00", "saa sita mchana"),
        ("16:30", "saa kumi na nusu jioni"),
        ("18:15", "saa kumi na mbili na robo jioni"),
        ("19:00", "saa moja usiku"),
        ("21:40", "saa tatu na dakika 40 usiku"),
        ("05:00", "saa kumi na moja alfajiri"),
        ("00:00", "saa sita usiku"),
    ],
)
def test_the_swahili_clock_reads_back_what_was_said(clock: str, spoken: str) -> None:
    hour, minute = (int(part) for part in clock.split(":"))
    moment = datetime(2026, 11, 18, hour, minute, tzinfo=when.local_zone())
    assert when.describe_clock_sw(moment) == spoken


def test_a_naive_now_is_read_as_utc() -> None:
    naive = datetime(2026, 11, 17, 7, 0)
    assert _local(_resolved("kesho saa kumi jioni", naive)) == "2026-11-18 16:00 +0300"
