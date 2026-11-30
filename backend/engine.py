"""
The engine: what makes a case move forward on its own.

A case holds a list of tasks, each due at some time. Moving time forward runs
every task that comes due, in time order. A task can log what it did and
schedule follow-up tasks; that's how one step triggers the next.

Every decision in this file is plain code. Claude will only be called from
inside a task, for the parts that are language (making a call, reading what
was said), never to decide what happens next.
"""

from datetime import datetime, timedelta
from typing import Literal

from pydantic import BaseModel

import llm
import phone
import world
from case import Case, Supplier, Task

# How long to wait for the PCP's office before following up on the order.
ORDER_FOLLOW_UP_AFTER = timedelta(days=2)
# If the call got nowhere (no request taken), try again sooner.
ORDER_RETRY_AFTER = timedelta(days=1)

# Our care team's phone line, for people to call us back. (A made-up number.)
OUR_CALLBACK_NUMBER = "(312) 555-0100"

# Keep calling suppliers until this many can serve her. One is not enough:
# suppliers sometimes say yes and then go silent, so we want a backup.
SUPPLIERS_WANTED = 2
# Suppliers are called one at a time, with a gap between calls.
BETWEEN_SUPPLIER_CALLS = timedelta(minutes=30)

# If the patient doesn't pick up, try again later the same day, up to a limit.
PATIENT_RETRY_AFTER = timedelta(hours=3)
PATIENT_MAX_ATTEMPTS = 3


# ---------------------------------------------------------------------------
# Running tasks
# ---------------------------------------------------------------------------


def run_until(case: Case, until: datetime) -> None:
    """Run every task due by `until`, oldest first, then set the clock to `until`.

    The clock jumps to each task's due time before running it, so the
    timeline shows when things actually happened, even if you skip a week.
    """
    while (task := next_due(case, until)) is not None:
        case.tasks.remove(task)
        if task.due > case.now:
            case.move_clock_to(task.due)
        HANDLERS[task.kind](case)
    case.move_clock_to(until)


def next_due(case: Case, until: datetime) -> Task | None:
    due = [task for task in case.tasks if task.due <= until]
    return min(due, key=lambda task: task.due, default=None)


# ---------------------------------------------------------------------------
# Task handlers: one function per kind of task
# ---------------------------------------------------------------------------


def request_order(case: Case) -> None:
    attempt = case.calls_to("pcp") + 1
    transcript = phone.call(
        persona=world.pcp_front_desk(attempt),
        goal=(
            f"Get {case.pcp.name}'s office to issue a signed written order for a "
            f"{case.equipment.description.lower()} ({case.equipment.hcpcs_code}), "
            "and find out when it will be ready."
        ),
        facts=(
            f"- Patient: {case.patient.name}, age {case.patient.age}, {case.patient.insurance}\n"
            f"- Equipment: {case.equipment.description}, billing code {case.equipment.hcpcs_code}\n"
            f"- {case.pcp.name} saw her recently and noted a verbal order in her chart\n"
            f"- Medicare needs the signed written order before it will pay\n"
            f"- This is call #{attempt} to the office about this order\n"
            f"- Our callback number, for them to reach us: {OUR_CALLBACK_NUMBER}"
        ),
    )
    case.record_call("pcp", transcript, f"Called {case.pcp.practice} about the written order (call #{attempt}).")

    # Claude reads the call. Code decides what to do about it.
    outcome = llm.extract(OrderCallOutcome, READ_ORDER_CALL, phone.as_text(transcript))
    case.log("ai", outcome.summary)

    if outcome.order == "signed":
        case.order_status = "signed"
        case.log("system", "Written order is signed.")
        call_patient_when_ready(case)
    elif outcome.order == "waiting_for_signature":
        case.order_status = "requested"
        case.log("system", f"Order is with the PCP for signature. Checking back in {ORDER_FOLLOW_UP_AFTER.days} days.")
        case.schedule("check_order", after=ORDER_FOLLOW_UP_AFTER)
    elif outcome.order == "nothing_on_file":
        case.log("system", f"No request on file and none taken. Calling again in {ORDER_RETRY_AFTER.days} day.")
        case.schedule("request_order", after=ORDER_RETRY_AFTER)
    else:  # refused or unclear: not something to retry blindly
        # TODO(escalation step): put this in the advocate's inbox instead of just logging it.
        case.log("system", f"Order call came back '{outcome.order}'. This needs a care advocate.")


def check_order(case: Case) -> None:
    if case.order_status == "signed":
        return
    case.log(
        "system",
        f"Written order still not signed {ORDER_FOLLOW_UP_AFTER.days} days after asking. Following up.",
    )
    case.schedule("request_order")


def call_next_supplier(case: Case) -> None:
    supplier = next((s for s in case.suppliers if s.status == "not_called"), None)
    if supplier is None:
        able = sum(1 for s in case.suppliers if s.status == "can_serve")
        # TODO(escalation step): if that's not enough, this needs a care advocate.
        case.log("system", f"Every supplier in the directory has been called. {able} can serve Eleanor.")
        return

    call_supplier(case, supplier)

    able = [s.name for s in case.suppliers if s.status == "can_serve"]
    if len(able) >= SUPPLIERS_WANTED:
        case.log("system", f"Found {len(able)} suppliers who can serve Eleanor ({', '.join(able)}). Stopping calls.")
        call_patient_when_ready(case)
    else:
        case.schedule("call_next_supplier", after=BETWEEN_SUPPLIER_CALLS)


def call_supplier(case: Case, supplier: Supplier) -> None:
    transcript = phone.call(
        persona=world.supplier(supplier),
        goal=(
            f"Find out whether this supplier can provide a {case.equipment.description.lower()} "
            f"({case.equipment.hcpcs_code}) for the patient. Ask all four: are they taking new "
            "Medicare patients; do they accept Medicare assignment (so she only owes the 20% "
            f"coinsurance); do they have {case.equipment.hcpcs_code} in stock; do they deliver to "
            f"her ZIP code, {case.patient.zip_code}. Also ask how soon they could deliver. Don't set anything up yet: "
            "say we'll call back once the doctor's order is ready."
        ),
        facts=(
            f"- Patient: {case.patient.name}, age {case.patient.age}, {case.patient.insurance}\n"
            f"- Equipment: {case.equipment.description}, billing code {case.equipment.hcpcs_code}\n"
            f"- She lives in Chicago, ZIP {case.patient.zip_code}. Share only the ZIP on this call:\n"
            "  her full address and Medicare number aren't needed just to ask these questions.\n"
            f"- The doctor's signed written order is in progress (status: {case.order_status})\n"
            f"- Our callback number, for them to reach us: {OUR_CALLBACK_NUMBER}"
        ),
    )

    if not transcript:
        supplier.status, supplier.note = "no_answer", "No answer"
        case.record_call(supplier.id, transcript, f"Called {supplier.name}: no answer.")
        return

    case.record_call(supplier.id, transcript, f"Called {supplier.name} to see if they can serve Eleanor.")

    # Claude reads the call. Code decides what it means for this supplier.
    outcome = llm.extract(SupplierCallOutcome, READ_SUPPLIER_CALL, phone.as_text(transcript))
    case.log("ai", outcome.summary)

    answers = {field: getattr(outcome, field) for field in SUPPLIER_REQUIREMENTS}
    noes = [SUPPLIER_REQUIREMENTS[field] for field, answer in answers.items() if answer == "no"]
    unclear = [field.replace("_", " ") for field, answer in answers.items() if answer == "unclear"]

    if noes:
        supplier.status, supplier.note = "cannot_serve", "; ".join(noes)
    elif unclear:
        # TODO(escalation step): ask a care advocate, or call back and ask again.
        supplier.status, supplier.note = "unclear", f"Unclear: {', '.join(unclear)}"
    else:
        delivery = f" (delivery: {outcome.earliest_delivery})" if outcome.earliest_delivery else ""
        supplier.status, supplier.note = "can_serve", f"Yes to everything{delivery}"
    case.log("system", f"{supplier.name}: {supplier.note}.")


def call_patient_when_ready(case: Case) -> None:
    """Once there's a signed order and a supplier, it's time to tell Eleanor the plan."""
    has_supplier = any(s.status == "can_serve" for s in case.suppliers)
    already_on_it = case.patient_status != "not_contacted" or any(t.kind == "call_patient" for t in case.tasks)
    if case.order_status == "signed" and has_supplier and not already_on_it:
        case.log("system", "The order is signed and a supplier can deliver. Calling Eleanor with the plan.")
        case.schedule("call_patient")


def call_patient(case: Case) -> None:
    supplier = next(s for s in case.suppliers if s.status == "can_serve")  # our first choice
    attempt = case.calls_to("patient") + 1
    transcript = phone.call(
        persona=world.patient(attempt),
        goal=(
            "Tell the patient the plan and make sure she's comfortable with it: "
            f"(1) {case.pcp.name} signed the order for her wheelchair. "
            f"(2) {supplier.name} will deliver it. "
            "(3) What she'll owe: Medicare Part B pays 80% after the yearly Part B deductible. "
            "She has no supplemental plan, so she owes the deductible (if not met yet) plus 20% "
            "of the Medicare-approved amount. The supplier will confirm the exact amount before "
            "delivery. NEVER guess a dollar figure, range or ballpark. "
            "(4) Confirm her delivery address and ask which days and times work for delivery. "
            "Don't promise a delivery date: the supplier will call her to confirm one."
        ),
        facts=(
            f"- Patient: {case.patient.name}, age {case.patient.age}, {case.patient.insurance}\n"
            f"- Address on file: {case.patient.address}\n"
            f"- Equipment: {case.equipment.description} ({case.equipment.hcpcs_code})\n"
            f"- Supplier: {supplier.name}, phone {supplier.phone}. What they told us: {supplier.note}\n"
            f"- Our callback number, for her to reach us: {OUR_CALLBACK_NUMBER}"
        ),
    )

    if not transcript:
        case.patient_status = "no_answer"
        case.record_call("patient", transcript, f"Called Eleanor (call #{attempt}): no answer.")
        if attempt < PATIENT_MAX_ATTEMPTS:
            case.log("system", f"Trying Eleanor again in {PATIENT_RETRY_AFTER.seconds // 3600} hours.")
            case.schedule("call_patient", after=PATIENT_RETRY_AFTER)
        else:
            # TODO(escalation step): a care advocate should check on her.
            case.log("system", f"Eleanor hasn't answered {attempt} calls. This needs a care advocate.")
        return

    case.record_call("patient", transcript, f"Called Eleanor with the plan (call #{attempt}).")

    # Claude reads the call. Code decides what it means.
    outcome = llm.extract(PatientCallOutcome, READ_PATIENT_CALL, phone.as_text(transcript))
    case.log("ai", outcome.summary)
    case.delivery_preference = outcome.delivery_preference

    if outcome.agrees_to_plan == "no":
        case.patient_status = "declined"
        # TODO(escalation step): a care advocate should talk with her.
        case.log("system", "Eleanor doesn't want to go ahead. This needs a care advocate.")
    elif outcome.agrees_to_plan == "yes" and outcome.understands_cost == "yes":
        case.patient_status = "agreed"
        when = f" Delivery preference: {outcome.delivery_preference}." if outcome.delivery_preference else ""
        case.log("system", f"Eleanor agreed to the plan and understands what she'll owe.{when}")
    else:
        case.patient_status = "unclear"
        # TODO(escalation step): a care advocate should call her back.
        case.log(
            "system",
            f"Eleanor isn't clearly on board (agrees: {outcome.agrees_to_plan}, "
            f"understands cost: {outcome.understands_cost}). This needs a care advocate.",
        )


# ---------------------------------------------------------------------------
# Reading calls: what Claude fills in after each call
# ---------------------------------------------------------------------------


class OrderCallOutcome(BaseModel):
    """What a call to the PCP's office told us about the written order."""

    # The summary comes first on purpose: Claude writes out what was said,
    # then picks the label, so the label follows from the facts.
    summary: str
    order: Literal["signed", "waiting_for_signature", "nothing_on_file", "refused", "unclear"]


READ_ORDER_CALL = """\
You are reading the transcript of a call we made to a doctor's office about a
patient's signed written order for medical equipment.

First, `summary`: one short, plain sentence (under 30 words) for the case timeline
saying what the office told us, and what (if anything) they did about it on this call.

Then, `order`: where the order stands *at the end of the call*:

- signed: the office says the doctor has signed the written order
- waiting_for_signature: the request is now with the doctor to sign. This includes
  when the office had nothing on file but took the request down on this call.
- nothing_on_file: at the end of the call the office still has no request: they
  didn't find one and didn't take one
- refused: the office or doctor won't issue the order
- unclear: the call doesn't say, or the office contradicted itself

Judge only by what the office said, not by what we hoped. The label must agree
with your summary."""


YesNo = Literal["yes", "no", "unclear"]


class SupplierCallOutcome(BaseModel):
    """What a call told us about whether a supplier can serve the patient."""

    summary: str
    taking_new_medicare_patients: YesNo
    accepts_assignment: YesNo
    has_equipment_in_stock: YesNo
    delivers_to_patient: YesNo
    earliest_delivery: str | None  # in their words, e.g. "Thursday" or "in 3 business days"


# Everything a supplier must say yes to, and how to describe a "no" to each.
SUPPLIER_REQUIREMENTS = {
    "taking_new_medicare_patients": "Not taking new Medicare patients",
    "accepts_assignment": "Won't accept Medicare assignment",
    "has_equipment_in_stock": "Out of stock",
    "delivers_to_patient": "Doesn't deliver to her area",
}

READ_SUPPLIER_CALL = """\
You are reading the transcript of a call we made to a medical equipment supplier
to see whether they can provide a wheelchair for a patient.

First, `summary`: one short, plain sentence (under 30 words) for the case
timeline saying what the supplier told us.

Then answer each question with yes, no or unclear, judging only by what the
supplier said:
- taking_new_medicare_patients: will they take her on as a new Medicare patient?
- accepts_assignment: do they accept Medicare assignment for her claim?
- has_equipment_in_stock: do they have the wheelchair in stock now?
- delivers_to_patient: will they deliver to where she lives (her ZIP code)?

Use "unclear" if it wasn't asked, wasn't answered, or the answer was vague. If they
refused one thing early and the rest never came up, those are "unclear", not "no".
`earliest_delivery`: how soon they said they could deliver, in their words, or null."""


class PatientCallOutcome(BaseModel):
    """What a call told us about whether the patient is on board."""

    summary: str
    agrees_to_plan: YesNo
    understands_cost: YesNo
    delivery_preference: str | None  # when she'd like delivery, in her words
    concerns: str | None  # anything she's still worried about


READ_PATIENT_CALL = """\
You are reading the transcript of a call we made to a patient to explain the plan
for her wheelchair: which supplier will deliver it, and what she'll owe.

First, `summary`: one short, plain sentence (under 30 words) for the case timeline.

Then, judging only by what she said:
- agrees_to_plan: is she OK going ahead with this supplier and plan?
- understands_cost: by the end of the call, does she understand how her share works
  (the deductible if not met, plus 20%, with the exact amount coming from the
  supplier)? Being a bit uneasy until she hears the exact figure is normal and
  still "yes". "no" only if she's still confused about how it works, or says she
  won't go ahead without a number from us.
- delivery_preference: when she'd like delivery, in her words, or null.
- concerns: anything she's still worried about, in a few words, or null. Put
  leftover unease (like wanting the exact dollar amount) here."""


HANDLERS = {
    "request_order": request_order,
    "check_order": check_order,
    "call_next_supplier": call_next_supplier,
    "call_patient": call_patient,
}
