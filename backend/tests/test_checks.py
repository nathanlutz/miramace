"""Tests for checks.py: what Claude read must have been said; what Mira said must be ours."""

from case import Turn
from checks import heard_code, heard_date, heard_fax, money_not_given


def call(them: str, us: str = "") -> list[Turn]:
    return [Turn(speaker="them", text=them), Turn(speaker="us", text=us)]


def test_a_code_counts_only_if_they_said_it():
    assert heard_code("K0001", call("It says standard manual wheelchair, K-0001.")) == "K0001"
    assert heard_code("K0001", call("Yes, it's signed.", us="Is that K0001?")) is None  # only we said it
    assert heard_code(None, call("K0001")) is None


def test_a_fax_number_must_be_real_and_said_by_them():
    assert heard_fax("312-555-0149", call("Our fax is (312) 555-0149.")) == "(312) 555-0149"
    assert heard_fax("1 (312) 555-0149", call("Fax: 312.555.0149")) == "(312) 555-0149"
    assert heard_fax("(312) 555-0148", call("Our fax is (312) 555-0149.")) is None  # misheard
    assert heard_fax("555-0149", call("555-0149")) is None  # not a full number
    assert heard_fax("(312) 555-0100", call("Sure.", us="Our callback is (312) 555-0100.")) is None


def test_a_date_counts_if_its_weekday_and_day_came_up():
    assert heard_date("Tuesday, December 8", call("We can do Tuesday the 8th.")) == "Tuesday, December 8"
    assert heard_date("Tuesday, December 8", call("Yes, that works.", us="How about Tuesday, December 8?"))
    assert heard_date("Wednesday, December 9", call("We can do Tuesday the 8th.")) is None
    assert heard_date("as soon as tomorrow, once we have the order", call("We could do tomorrow.")) is not None
    assert heard_date("Friday morning", call("Friday works.", us="Morning is best for her.")) == "Friday morning"
    assert heard_date("next week", call("Sometime soon.")) is None
    assert heard_date("soon", call("Soon.")) is None  # nothing in it to check
    assert heard_date("within about three business days", call("Usually three business days.")) is not None
    assert heard_date("within about three business days", call("Usually five business days.")) is None


def test_mira_may_only_quote_money_we_gave_her():
    facts = "- Her estimated share: $125.60 ($57.00 deductible + 20% of $343.00; approved $400.00)"
    assert money_not_given(call("How much?", us="About $125.60, and $400 is the approved price."), facts) == []
    assert money_not_given(call("How much?", us="Somewhere around $150 to $200."), facts) == ["$150", "$200"]
    assert money_not_given(call("They said $90 delivery fee?", us="Yes, the $90 fee."), facts) == []
