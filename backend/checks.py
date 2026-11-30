"""
Checks on Claude: plain code that doesn't take its word for things.

Claude does two jobs: it reads each call (readers.py) and it speaks as Mira
(phone.py). Prompts ask it to stick to the facts; these functions check that it did.

  - What it read must actually have been said. A billing code, fax number or
    date Claude extracted has to appear in the other side's words on the call.
    If it doesn't, the engine treats it as not given, and the usual "we don't
    know" path takes over (retry, ask again, or escalate). Never a guess.
  - What Mira said must come from what we gave her. Every dollar figure she
    says has to be in her facts (or something the other side said first).
"""

import re
from decimal import Decimal

from case import Turn

WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
WHEN_WORDS = (
    "today", "tomorrow", "tonight", "morning", "afternoon", "evening",
    "day", "days", "business", "week", "weeks", "month",
    "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten",
)


def heard_code(code: str | None, transcript: list[Turn]) -> str | None:
    """The billing code Claude read, if the other side actually said it."""
    if code and code in squash(their_words(transcript)):
        return code
    return None


def heard_fax(fax: str | None, transcript: list[Turn]) -> str | None:
    """The fax number Claude read, if it's a real 10-digit number the other side said."""
    number = digits(fax or "")
    if len(number) == 11 and number.startswith("1"):
        number = number[1:]
    if len(number) != 10 or number not in phone_numbers(their_words(transcript)):
        return None
    return f"({number[:3]}) {number[3:6]}-{number[6:]}"


def heard_date(date: str | None, transcript: list[Turn]) -> str | None:
    """A date Claude read, if the words that pin it down came up on the call.

    "Tuesday, December 8" passes if "Tuesday" and "8" (or "8th") were said;
    "as soon as tomorrow" passes if "tomorrow" was; "within three business days"
    if "three", "business" and "days" were. Either side may have said
    them: a supplier often just agrees to a date we proposed.
    """
    if not date:
        return None
    call = " ".join(turn.text for turn in transcript).lower()
    words = re.findall(r"[a-z]+|\d+", date.lower())
    anchors = [w for w in words if w in WEEKDAYS or w in WHEN_WORDS]
    days = [w for w in words if w.isdigit() and 1 <= int(w) <= 31]
    if not anchors and not days:
        return None  # nothing in it we could check, so nothing to rely on
    said = all(re.search(rf"\b{w}\b", call) for w in anchors) and all(
        re.search(rf"\b{d}(st|nd|rd|th)?\b", call) for d in days
    )
    return date if said else None


def money_not_given(transcript: list[Turn], facts: str) -> list[str]:
    """Dollar figures Mira said that weren't in her facts or said to her first."""
    allowed = amounts(facts) | amounts(their_words(transcript))
    said = re.findall(r"\$\s?\d[\d,]*(?:\.\d+)?", our_words(transcript))
    return sorted({figure for figure in said if amount(figure) not in allowed})


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def their_words(transcript: list[Turn]) -> str:
    return "\n".join(turn.text for turn in transcript if turn.speaker == "them")


def our_words(transcript: list[Turn]) -> str:
    return "\n".join(turn.text for turn in transcript if turn.speaker == "us")


def phone_numbers(text: str) -> list[str]:
    """Every phone or fax number in the text, as 10 digits."""
    return [digits(n)[-10:] for n in re.findall(r"(?:\+?1[\s.-]*)?\(?\d{3}\)?[\s.-]*\d{3}[\s.-]*\d{4}", text)]


def amounts(text: str) -> set[Decimal]:
    return {amount(figure) for figure in re.findall(r"\$\s?\d[\d,]*(?:\.\d+)?", text)}


def amount(figure: str) -> Decimal:
    """'$1,250' -> Decimal('1250'); '$400.00' equals '$400'."""
    return Decimal(re.sub(r"[^\d.]", "", figure).rstrip("."))


def squash(text: str) -> str:
    """'k-0001' -> 'K0001': drop everything but letters and digits."""
    return re.sub(r"[^A-Z0-9]", "", text.upper())


def digits(text: str) -> str:
    return re.sub(r"\D", "", text)
