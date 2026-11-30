"""
The engine: what makes a case move forward on its own.

A case holds a list of tasks, each due at some time. Moving time forward runs
every task that comes due, in time order. A task can log what it did and
schedule follow-up tasks; that's how one step triggers the next.

Every decision in this file is plain code. Claude will only be called from
inside a task, for the parts that are language (making a call, reading what
was said), never to decide what happens next.
"""

import re
from datetime import datetime, timedelta

import llm
import phone
import world
from case import Case, Supplier, Task, TaskKind
from readers import (
    READ_ORDER_CALL,
    READ_PATIENT_CALL,
    READ_SUPPLIER_CALL,
    SUPPLIER_REQUIREMENTS,
    OrderCallOutcome,
    PatientCallOutcome,
    SupplierCallOutcome,
)

# How long to wait for the PCP's office before following up on the order.
ORDER_FOLLOW_UP_AFTER = timedelta(days=2)
# If the call got nowhere (no request taken), try again sooner.
ORDER_RETRY_AFTER = timedelta(days=1)
# After this many calls to the office without a usable signed order, a person takes over.
ORDER_MAX_CALLS = 5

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
    needed = f"{case.equipment.description.lower()} ({case.equipment.hcpcs_code})"
    if case.order_status == "needs_correction":
        goal = (
            f"The signed order we heard about has the wrong billing code ({case.order_code}); "
            f"it must be a {needed}, or Medicare will deny the claim. Ask whether {case.pcp.name} "
            "has corrected and re-signed it."
        )
    else:
        goal = f"Get {case.pcp.name}'s office to issue a signed written order for a {needed}, and find out when it will be ready."
    goal += " If they say it's signed, ask them to read you the item and billing code written on it, so we can check it."

    transcript = phone.call(
        persona=world.pcp_front_desk(attempt),
        goal=goal,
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

    # The billing code check is plain code, not Claude's judgement: a wrong code
    # means Medicare denies the claim, so it's caught here, before anything is sent.
    code = normalize_code(outcome.order_code)
    if code and code != case.equipment.hcpcs_code:
        case.order_status, case.order_code = "needs_correction", code
        follow_up_on_order(
            case,
            f"The order says {code}, but Eleanor needs {case.equipment.hcpcs_code}, so Medicare would deny the claim.",
            "request_order",
            ORDER_RETRY_AFTER,
        )
    elif outcome.order == "signed" and code is None:
        follow_up_on_order(case, "The office says it's signed but didn't read us the billing code.", "request_order", ORDER_RETRY_AFTER)
    elif outcome.order == "signed":
        case.order_status, case.order_code = "signed", code
        case.log("system", f"Written order is signed, and its billing code ({code}) matches what Eleanor needs.")
        call_patient_when_ready(case)
    elif outcome.order == "waiting_for_signature":
        case.order_status = "requested"
        follow_up_on_order(case, "The order is with the PCP for signature.", "check_order", ORDER_FOLLOW_UP_AFTER)
    elif outcome.order == "nothing_on_file":
        follow_up_on_order(case, "No request on file, and none taken.", "request_order", ORDER_RETRY_AFTER)
    else:  # refused or unclear: not something to retry blindly
        case.escalate(f"The call to {case.pcp.practice} about the order came back '{outcome.order}'.", resume="request_order")


def follow_up_on_order(case: Case, why: str, task: TaskKind, after: timedelta) -> None:
    """Schedule the next step on the order, unless we've already called too many times."""
    calls = case.calls_to("pcp")
    if calls >= ORDER_MAX_CALLS:
        case.escalate(f"Still no usable signed order after {calls} calls to {case.pcp.practice}. {why}", resume="request_order")
    else:
        case.log("system", f"{why} Following up in {after.days} day{'s' if after.days != 1 else ''}.")
        case.schedule(task, after=after)


def normalize_code(code: str | None) -> str | None:
    """'k 0001' or 'K-0001' -> 'K0001'."""
    if not code:
        return None
    return re.sub(r"[^A-Z0-9]", "", code.upper()) or None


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
        if able == 0:
            case.escalate("Every supplier in the directory has been called, and none can serve Eleanor.")
        else:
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
        # Not worth a person's time while other suppliers are left: move on to the next.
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
            case.escalate(f"Eleanor hasn't answered {attempt} calls. Someone should check on her.", resume="call_patient")
        return

    case.record_call("patient", transcript, f"Called Eleanor with the plan (call #{attempt}).")

    # Claude reads the call. Code decides what it means.
    outcome = llm.extract(PatientCallOutcome, READ_PATIENT_CALL, phone.as_text(transcript))
    case.log("ai", outcome.summary)
    case.delivery_preference = outcome.delivery_preference

    if outcome.agrees_to_plan == "no":
        case.patient_status = "declined"
        case.escalate(f"Eleanor doesn't want to go ahead. Her concerns: {outcome.concerns or 'not stated'}.")
    elif outcome.agrees_to_plan == "yes" and outcome.understands_cost == "yes":
        case.patient_status = "agreed"
        when = f" Delivery preference: {outcome.delivery_preference}." if outcome.delivery_preference else ""
        case.log("system", f"Eleanor agreed to the plan and understands what she'll owe.{when}")
    else:
        case.patient_status = "unclear"
        case.escalate(
            f"Eleanor isn't clearly on board (agrees: {outcome.agrees_to_plan}, understands cost: "
            f"{outcome.understands_cost}). Her concerns: {outcome.concerns or 'not stated'}.",
            resume="call_patient",
        )


HANDLERS = {
    "request_order": request_order,
    "check_order": check_order,
    "call_next_supplier": call_next_supplier,
    "call_patient": call_patient,
}
