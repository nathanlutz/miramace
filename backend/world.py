"""
The simulated outside world. EVERYTHING IN THIS FILE IS A MOCK.

These personas stand in for the real people our system would phone. Each one
has scripted behaviour, including the failure modes from the take-home, so the
demo exercises them on purpose. Claude plays each persona (see phone.py); our
side of the call never sees these instructions.
"""

import re
from dataclasses import dataclass, field
from decimal import Decimal

from case import Call, Supplier, Turn
from phone import Persona


# ---------------------------------------------------------------------------
# Medicare lookups. A real system would get the approved amount from Medicare's
# published DMEPOS fee schedule (by billing code and state), and how much of her
# Part B deductible is left from Medicare's eligibility check (HETS), using her
# Medicare number. These numbers are MADE UP.
# ---------------------------------------------------------------------------

MEDICARE_APPROVED_AMOUNT = {"K0001": Decimal("400.00")}  # what Medicare allows for the item
DEDUCTIBLE_REMAINING = {"1EG4-TE5-MK73": Decimal("57.00")}  # Eleanor has paid most of hers this year


def medicare_approved_amount(hcpcs_code: str) -> Decimal | None:
    return MEDICARE_APPROVED_AMOUNT.get(hcpcs_code)


def part_b_deductible_remaining(medicare_number: str | None) -> Decimal | None:
    return DEDUCTIBLE_REMAINING.get(medicare_number or "")


# ---------------------------------------------------------------------------
# What the world remembers. The mock doesn't script "call 3 goes like this":
# it works out what has actually happened from the transcripts of our calls,
# i.e. only from what was said on the phone, never from what our engine
# concluded. So if our side misses a mistake, the mistake stays in the world.
# ---------------------------------------------------------------------------

RIGHT_CODE = "K0001"
WRONG_CODE = "K0003"  # the take-home's "the order is wrong": the office picks the wrong line
ITEMS = {"K0001": "standard manual wheelchair", "K0003": "lightweight wheelchair"}


@dataclass
class OfficeRecord:
    """What Dr. Chen's office has actually done about Eleanor's order."""

    calls: int = 0  # our calls to the office that someone answered
    order_code: str | None = None  # the code on the signed order, once there is one
    faxed: dict[str, str] = field(default_factory=dict)  # fax number (digits) -> code on the order sent there


def office_record(calls: list[Call]) -> OfficeRecord:
    """Replay our calls to the office, in order, to see what it has done."""
    record = OfficeRecord()
    for call in calls:
        if call.party != "pcp" or not call.transcript:
            continue
        if record.order_code:
            # It's signed, so the office faxes it, as it stands, to any number we give.
            for number in numbers_said(call.transcript, by="us"):
                record.faxed[number] = record.order_code
            if record.order_code == WRONG_CODE and pointed_out_wrong_code(call.transcript):
                record.order_code = RIGHT_CODE  # Dr. Chen corrects and re-signs it
        else:
            record.order_code = WRONG_CODE  # our request reached Dr. Chen, who signs it with the wrong code
        record.calls += 1
    return record


def order_received(supplier: Supplier, calls: list[Call]) -> str | None:
    """The code on the order the office actually faxed this supplier, if it faxed one."""
    return office_record(calls).faxed.get(digits(fax_number(supplier)))


def pointed_out_wrong_code(transcript: list[Turn]) -> bool:
    """Did our side say the right code after the wrong one came up on the call?"""
    wrong_seen = False
    for turn in transcript:
        text = squash(turn.text)
        if not wrong_seen and WRONG_CODE in text:
            wrong_seen, text = True, text[text.index(WRONG_CODE) :]
        if wrong_seen and turn.speaker == "us" and RIGHT_CODE in text:
            return True
    return False


def numbers_said(transcript: list[Turn], by: str) -> list[str]:
    """Phone or fax numbers one side said on the call, as digits."""
    found = (re.findall(r"\(?\d{3}\)?[\s.-]*\d{3}[\s.-]*\d{4}", t.text) for t in transcript if t.speaker == by)
    return [digits(number) for numbers in found for number in numbers]


def squash(text: str) -> str:
    """'k-0001' -> 'K0001': drop everything but letters and digits."""
    return re.sub(r"[^A-Z0-9]", "", text.upper())


def digits(text: str) -> str:
    return re.sub(r"\D", "", text)


# ---------------------------------------------------------------------------
# Dr. Chen's office. Two of the take-home's failure modes live here: the request
# falls in a hole, and the signed order has the wrong billing code.
# ---------------------------------------------------------------------------

OFFICE_NOTHING_ON_FILE = """\
The caller is asking about a written order for Eleanor Martinez's wheelchair.
Dr. Chen saw her recently and noted it in the chart, but nobody ever drafted the
written order: as far as you can tell, no request reached your office. Say you
don't see anything. Then be helpful: take down what's needed (patient name, the
equipment and its billing code) and say you'll put it in Dr. Chen's inbox to sign.
Signing usually takes a couple of business days. Don't promise a specific day."""

OFFICE_SIGNED_WRONG = """\
The caller is following up on a written order for Eleanor Martinez's wheelchair.
Dr. Chen has signed it. If they ask what it says, read it exactly: "lightweight
wheelchair, K0003". (Someone picked the wrong line on the form; you don't notice.)
If the caller points out it should be a standard manual wheelchair, K0001, apologise,
say you'll have Dr. Chen correct and re-sign it today, and ask them to call back
tomorrow to confirm. If they ask you to fax it somewhere, fax it as it is and say it's sent."""

OFFICE_SIGNED_RIGHT = """\
The caller is following up on a written order for Eleanor Martinez's wheelchair.
It's done: Dr. Chen signed a standard written order for a standard manual
wheelchair, K0001 (corrected, if there was ever a mix-up). If they ask, read that
back. You can fax it to whichever equipment supplier they're using: ask which
supplier and their fax number. If they don't have one yet, say to call back with it.
Once you have a supplier name and fax number, that's all you need: take the fax
number the caller gives you as correct, and make no extra checks with the doctor.
Fax it right away while they're on the line and tell them it's sent.
(No need to wait for a confirmation page.)"""


def pcp_front_desk(calls: list[Call]) -> Persona:
    """Dr. Chen's front desk, as things actually stand after our earlier calls."""
    record = office_record(calls)
    if record.order_code is None:
        behaviour = OFFICE_NOTHING_ON_FILE
    elif record.order_code == WRONG_CODE:
        behaviour = OFFICE_SIGNED_WRONG
    else:
        behaviour = OFFICE_SIGNED_RIGHT
    return Persona(
        name="Maria, front desk at Sunrise Family Medicine (Dr. Sarah Chen's office)",
        instructions=(
            "You're busy but friendly. You can pull up Eleanor's chart by her name and date of "
            "birth. Eleanor has signed a release on file that lets her care team (the caller) "
            "coordinate her equipment with your office, so you can discuss her order with them "
            f"and act on their requests.\n\n{behaviour}"
        ),
    )


# ---------------------------------------------------------------------------
# Suppliers. Each one in the directory gets a behaviour, so every way a supplier
# can fail in the take-home shows up in the demo.
# ---------------------------------------------------------------------------

SUPPLIER_DEFAULTS = """\
You work at a Medicare-enrolled supplier of home medical equipment. Unless the
instructions below say otherwise: you're taking new Medicare patients, you accept
Medicare assignment (the patient only owes the 20% coinsurance and deductible),
you have standard manual wheelchairs (K0001) in stock, and you deliver anywhere in
Chicago. Answer the caller's questions honestly and briefly; don't volunteer things
they didn't ask.

A patient's care team may call for her. If they give her name and date of birth and
say she authorized them, that's enough: discuss her order with them.

If the caller is setting up a delivery for a patient who has chosen you: take the
details, give your fax number so the doctor's office can send the signed order,
agree to call the patient to set a delivery date and tell her the exact amount
she'll owe, and say when you expect to deliver as a specific weekday and date.

If the caller asks to move a delivery to another day, agree to any weekday morning in
the next week or so, and repeat the new date back.

If the caller cancels a patient's order, that's fine: say you've cancelled it, and
you won't deliver it or bill Medicare for it."""

SOLID_YES = "You can deliver within about three business days of getting the doctor's order."

NOT_TAKING_NEW = "You're not taking any new Medicare patients right now; you're at capacity. Say so early."
OUT_OF_STOCK = "You're out of standard manual wheelchairs (K0001). The next shipment is about three weeks out."
NO_ASSIGNMENT = (
    "You don't accept Medicare assignment. Patients pay you up front and Medicare "
    "reimburses them later, so they may owe more than the 20%."
)
SUBURBS_ONLY = "You only deliver in your own suburb and the ones next to it, not in the city of Chicago."
SAYS_YES = "You're eager to help: yes to everything, and you can deliver as soon as tomorrow."

# "Says yes, then goes silent": from this call onwards, nobody picks up.
GOES_SILENT_FROM_CALL = {"northside-careplus-equipment": 3}

SUPPLIER_BEHAVIOUR = {
    "lakeshore-home-medical-equipment": NOT_TAKING_NEW,
    "windy-city-mobility-dme": OUT_OF_STOCK,
    "prairie-state-medical-supply": None,  # nobody answers
    "northside-careplus-equipment": SAYS_YES,  # ...and then goes silent (see above)
    "chicagoland-durable-medical": SOLID_YES,
    "roosevelt-medical-supply-co": NO_ASSIGNMENT,
    "halsted-home-health-supply": SOLID_YES,
    "midwest-mobility-solutions": SUBURBS_ONLY,
    "belmont-medical-equipment": SOLID_YES,
    "lincoln-park-dme-services": NOT_TAKING_NEW,
    "south-loop-medical-supply": OUT_OF_STOCK,
    "evanston-home-medical": SUBURBS_ONLY,
}


def fax_number(supplier: Supplier) -> str:
    """Made up: every supplier's fax is its phone number with the last digit changed to 9."""
    return supplier.phone[:-1] + "9"


def checking_on_the_order(code: str | None) -> str:
    """How a supplier answers "did you get the order?": from what was actually faxed to it."""
    if code is None:
        return (
            "If the caller is checking on an order: nothing has come in from the doctor's office "
            "for this patient. Say so, and that you'll watch for the fax."
        )
    return (
        "If the caller is checking on an order: you received the doctor's signed order by fax. "
        f'If asked, read the item and code from it: "{ITEMS.get(code, "wheelchair")}, {code}". '
        "You've called the patient, gone over her cost, and set a delivery date: say it as a "
        'specific weekday and date in the next few days, like "Tuesday, December 8".'
    )


def supplier(supplier: Supplier, attempt: int, calls: list[Call]) -> Persona:
    """Whoever answers at this supplier, on our `attempt`-th call to them."""
    behaviour = SUPPLIER_BEHAVIOUR.get(supplier.id, SOLID_YES)
    silent_from = GOES_SILENT_FROM_CALL.get(supplier.id)
    instructions = (
        f"{SUPPLIER_DEFAULTS}\n\n{checking_on_the_order(order_received(supplier, calls))}\n\n"
        f"Your fax number is {fax_number(supplier)}.\n\n{behaviour or ''}"
    )
    return Persona(
        name=f"the person who answers the phone at {supplier.name}, {supplier.address}",
        instructions=instructions.strip(),
        answers=behaviour is not None and (silent_from is None or attempt < silent_from),
    )


# ---------------------------------------------------------------------------
# The patient. Two of the take-home's failure modes live here: she doesn't pick up
# at first ("the patient goes quiet"), and she's surprised she owes anything
# ("confused about what she owes").
# ---------------------------------------------------------------------------


PATIENT_BASICS = """\
You're friendly and glad someone is helping with your wheelchair. You're a little
hard of hearing, so now and then you ask the caller to repeat something. Your
address is 4721 N Lincoln Ave, Chicago 60625; you were born March 14, 1954."""

def patient_update(delivering: str, told_before: str | None) -> str:
    """What Eleanor knows when we call with an update. In this mock world, the supplier
    we booked always phones her first. `told_before` is the supplier we'd named to her,
    if it's no longer the one delivering."""
    text = (
        f"Since the last call, {delivering} phoned you. They went over what you'll owe\n"
        "(less than you feared; you're relieved) and set a delivery date with you;\n"
        "whatever date the caller mentions sounds right."
    )
    if told_before:
        text += (
            f" Earlier you were told a different company, {told_before}, would bring it;\n"
            f"if the caller says it's now {delivering}, ask why, then accept a simple explanation."
        )
    return text + " You have no other concerns."


def patient_delivered(arrived: str | None) -> str:
    """What Eleanor knows when we check on delivery: depends on what was actually ordered."""
    if arrived is None:
        return "Nothing has arrived yet, and nobody has been in touch about it lately."
    if arrived == RIGHT_CODE:
        return (
            "Your wheelchair arrived this morning. It's a standard manual wheelchair, the driver "
            "showed you how to fold it, and it works well. You're very happy."
        )
    return (
        f"A wheelchair arrived this morning, but the delivery slip says \"{ITEMS.get(arrived, arrived)}\", "
        "and it isn't the standard one Dr. Chen talked about. You're not sure it's the right one."
    )


# Demo scenarios: how the mock world behaves, picked when the case is reset.
#   as_written    -> the take-home's case: every failure mode, all recoverable by the system
#   hard_to_reach -> the same, but Eleanor misses our first three calls, so a care
#                    advocate has to step in before the system can carry on
MISSED_CALLS_BEFORE_ANSWERING = {"as_written": 1, "hard_to_reach": 3}


def patient(
    attempt: int,
    topic: str = "plan",
    scenario: str = "as_written",
    delivering: str = "",
    told_before: str | None = None,
    arrived: str | None = None,
) -> Persona:
    """Eleanor Martinez herself. Misses our first call (or first three); picks up after that.

    `topic` is where things stand when we call: "plan" (first time we explain the
    plan), "update" (after the supplier has called her), "delivered" (it's arrived).
    For "update", `delivering` and `told_before` say which suppliers she's heard about;
    for "delivered", `arrived` is the code on the order her supplier actually got.
    """
    if topic == "update":
        instructions = f"{PATIENT_BASICS}\n\n{patient_update(delivering, told_before)}"
    elif topic == "delivered":
        instructions = f"{PATIENT_BASICS}\n\n{patient_delivered(arrived)}"
    else:
        instructions = PATIENT_BASICS + "\n\n" + PATIENT_PLAN
    return Persona(
        name="Eleanor Martinez, 72, at home in Chicago",
        instructions=instructions,
        answers=attempt > MISSED_CALLS_BEFORE_ANSWERING[scenario],
    )


PATIENT_PLAN = """\
You assumed Medicare would pay for all of it. When you hear you'll owe something,
you get worried and ask how much that is in dollars. You don't remember how much
of your Part B deductible you've paid this year. You can manage up to about $200.
If the caller gives you a clear dollar figure within that and explains how it's made
up, you're relieved, and knowing the supplier will confirm the exact amount before
delivery is enough. (You can't check their arithmetic; you just want a real number.) Say yes, go ahead. If they're vague or can't give you a figure,
stay worried and say so.

You're happy with the plan. Mornings are best for delivery; you have physical
therapy Tuesday and Thursday afternoons."""
