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
from decimal import Decimal

import checks
import llm
import phone
import world
from case import Case, CostEstimate, Supplier, Task, TaskKind, Turn
from phone import Persona
from readers import (
    READ_BOOKING_CALL,
    READ_CANCELLATION_CALL,
    READ_DELIVERY_CHECK_CALL,
    READ_PATIENT_UPDATE_CALL,
    READ_RESCHEDULE_CALL,
    READ_ORDER_CALL,
    READ_PATIENT_CALL,
    READ_SEND_ORDER_CALL,
    READ_SUPPLIER_CALL,
    READ_SUPPLIER_CHECK_CALL,
    SUPPLIER_REQUIREMENTS,
    BookingCallOutcome,
    CancellationCallOutcome,
    DeliveryCheckCallOutcome,
    PatientUpdateCallOutcome,
    RescheduleCallOutcome,
    OrderCallOutcome,
    PatientCallOutcome,
    SendOrderCallOutcome,
    SupplierCallOutcome,
    SupplierCheckCallOutcome,
)

# How long to wait for the PCP's office before following up on the order.
ORDER_FOLLOW_UP_AFTER = timedelta(days=2)
# If the call got nowhere (no request taken), try again sooner.
ORDER_RETRY_AFTER = timedelta(days=1)
# After this many calls to the office without a usable signed order, a person takes over.
ORDER_MAX_CALLS = 5

# Our care team's phone line, for people to call us back. (A made-up number.)
OUR_CALLBACK_NUMBER = "(312) 555-0100"

# ASSUMED at intake, like her address and Medicare number: she signed a release letting
# us act for her. Offices and suppliers rightly ask before discussing her care.
CONSENT_FACT = (
    "- She signed a release at intake authorizing her care team (us) to coordinate her\n"
    "  equipment with her doctor's office and her supplier\n"
)

# Keep calling suppliers until this many can serve her. One is not enough:
# suppliers sometimes say yes and then go silent, so we want a backup.
SUPPLIERS_WANTED = 2
# Suppliers are called one at a time, with a gap between calls.
BETWEEN_SUPPLIER_CALLS = timedelta(minutes=30)

# If the whole list is used up and nobody can serve her, call back the suppliers
# who didn't answer or weren't clear, once, the next day.
SUPPLIER_CALLBACK_AFTER = timedelta(days=1)

# If the patient doesn't pick up, try again later the same day, up to a limit.
PATIENT_RETRY_AFTER = timedelta(hours=3)
PATIENT_MAX_ATTEMPTS = 3

# Handoff: a day after the order is faxed, check the supplier has it and has reached her.
SUPPLIER_CHECK_AFTER = timedelta(days=1)
# A supplier who agreed and then misses this many calls has "gone silent": move on.
SUPPLIER_SILENT_AFTER_MISSED = 2
SUPPLIER_RETRY_AFTER = timedelta(hours=4)
# If the supplier still hasn't received the order after this many faxes, a person steps in.
ORDER_MAX_FAXES = 2

# After the patient is updated, wait this long, then check the wheelchair arrived.
DELIVERY_CHECK_AFTER = timedelta(days=3)
# If the date doesn't suit her, we move it for her, but only so many times.
MAX_RESCHEDULES = 2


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


def step(case: Case) -> bool:
    """Jump to the next task's due time and run what's due. False if nothing is left to do.

    Nothing left can mean the case is complete, or that everything still open is
    waiting on a care advocate.
    """
    task = min(case.tasks, key=lambda task: task.due, default=None)
    if task is None:
        return False
    run_until(case, max(task.due, case.now))
    return True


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

    transcript = talk(
        case,
        party="pcp",
        note=f"Called {case.pcp.practice} about the written order (call #{attempt}).",
        persona=world.pcp_front_desk(case.calls),
        goal=goal,
        facts=(
            f"- Patient: {case.patient.name}, born {case.patient.date_of_birth}, {case.patient.insurance}\n"
            f"- Equipment: {case.equipment.description}, billing code {case.equipment.hcpcs_code}\n"
            f"- {case.pcp.name} saw her recently and noted a verbal order in her chart\n"
            f"- Medicare needs the signed written order before it will pay\n"
            + CONSENT_FACT
            + 
            f"- This is call #{attempt} to the office about this order\n"
            f"- Our callback number, for them to reach us: {OUR_CALLBACK_NUMBER}"
        ),
    )

    # Claude reads the call. Code decides what to do about it.
    outcome = llm.extract(OrderCallOutcome, READ_ORDER_CALL, phone.as_text(transcript))
    case.log("ai", outcome.summary)

    # The billing code check is plain code, not Claude's judgement: a wrong code
    # means Medicare denies the claim, so it's caught here, before anything is sent.
    # And the code must be one the office actually said, not one Claude filled in.
    code = normalize_code(outcome.order_code)
    code = checked(case, "billing code", code, checks.heard_code(code, transcript))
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
    supplier = next((s for s in case.suppliers if s.status in ("not_called", "call_back")), None)
    if supplier is None:
        able = sum(1 for s in case.suppliers if s.status == "can_serve")
        # Before giving up, call back anyone who didn't answer or wasn't clear, once.
        maybe = [s for s in case.suppliers if s.status in ("no_answer", "unclear") and case.calls_to(s.id) < 2]
        if able == 0 and maybe:
            for s in maybe:
                s.status = "call_back"
            names = ", ".join(s.name for s in maybe)
            case.log("system", f"No supplier can serve Eleanor yet. Calling back the ones we couldn't settle ({names}) tomorrow.")
            case.schedule("call_next_supplier", after=SUPPLIER_CALLBACK_AFTER)
        elif able == 0:
            case.escalate("Every supplier in the directory has been called (and called back), and none can serve Eleanor.")
        else:
            case.log("system", f"Every supplier in the directory has been called. {able} can serve Eleanor.")
            hand_off_when_ready(case)
        return

    call_supplier(case, supplier)

    able = [s.name for s in case.suppliers if s.status == "can_serve"]
    if len(able) >= SUPPLIERS_WANTED:
        case.log("system", f"Found {len(able)} suppliers who can serve Eleanor ({', '.join(able)}). Stopping calls.")
        call_patient_when_ready(case)
        hand_off_when_ready(case)
    else:
        case.schedule("call_next_supplier", after=BETWEEN_SUPPLIER_CALLS)


def call_supplier(case: Case, supplier: Supplier) -> None:
    transcript = talk(
        case,
        party=supplier.id,
        note=f"Called {supplier.name} to see if they can serve Eleanor.",
        persona=world.supplier(supplier, case.calls_to(supplier.id) + 1, case.calls),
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
        earliest = checked(case, "delivery estimate", outcome.earliest_delivery, checks.heard_date(outcome.earliest_delivery, transcript))
        delivery = f" (delivery: {earliest})" if earliest else ""
        supplier.status, supplier.note = "can_serve", f"Yes to everything{delivery}"
    case.log("system", f"{supplier.name}: {supplier.note}.")


def call_patient_when_ready(case: Case) -> None:
    """Once there's a signed order and a supplier, it's time to tell Eleanor the plan."""
    has_supplier = any(s.status == "can_serve" for s in case.suppliers)
    already_on_it = case.patient_status != "not_contacted" or any(t.kind == "call_patient" for t in case.tasks)
    if case.order_status == "signed" and has_supplier and not already_on_it:
        case.log("system", "The order is signed and a supplier can deliver. Calling Eleanor with the plan.")
        case.schedule("call_patient")


def estimate_cost(approved: Decimal, deductible_remaining: Decimal) -> CostEstimate:
    """Her share under Part B with assignment and no supplemental plan. Plain arithmetic, no AI.

    She pays what's left of her deductible first (up to the full amount), then 20%
    of whatever remains.
    """
    toward_deductible = min(approved, deductible_remaining)
    share = toward_deductible + (approved - toward_deductible) * Decimal("0.20")
    return CostEstimate(
        approved_amount=approved,
        deductible_remaining=deductible_remaining,
        patient_share=share.quantize(Decimal("0.01")),
    )


def cost_facts(case: Case) -> str:
    """The cost lines for Mira's facts: our estimate, or a plain 'we don't know'."""
    if case.cost_estimate is None:
        return "- Her cost: we don't have an estimate; the supplier will confirm it\n"
    return f"- Her estimated share: {case.cost_estimate.as_sentence()}\n"


def call_patient(case: Case) -> None:
    supplier = next(s for s in case.suppliers if s.status == "can_serve")  # our first choice
    attempt = case.calls_to("patient") + 1
    approved = world.medicare_approved_amount(case.equipment.hcpcs_code)
    deductible_left = world.part_b_deductible_remaining(case.patient.medicare_number)
    if approved is not None and deductible_left is not None and case.cost_estimate is None:
        case.cost_estimate = estimate_cost(approved, deductible_left)
    transcript = talk(
        case,
        party="patient",
        note=f"Called Eleanor with the plan (call #{attempt}).",
        persona=world.patient(attempt, scenario=case.scenario),
        goal=(
            "Tell the patient the plan and make sure she's comfortable with it: "
            f"(1) {case.pcp.name} signed the order for her wheelchair. "
            f"(2) {supplier.name} will deliver it. "
            "(3) What she'll owe: Medicare Part B pays 80% of the approved amount after the yearly "
            "Part B deductible, and she has no supplemental plan. Give her our estimate from the facts "
            "and explain how it's made up, and that the supplier will confirm the exact amount before "
            "delivery. Use ONLY the figures in the facts: never work out, round or guess any other "
            "number. If she has questions only the supplier can answer, tell her the supplier will "
            "call her: never ask her to call them herself. "
            "(4) Confirm her delivery address and ask which days and times work for delivery. "
            "Don't promise a delivery date: the supplier will call her to confirm one. "
            "(5) Before ending, ask her plainly whether she's happy to go ahead with this plan."
        ),
        facts=(
            f"- Patient: {case.patient.name}, age {case.patient.age}, {case.patient.insurance}\n"
            f"- Address on file: {case.patient.address}\n"
            f"- Equipment: {case.equipment.description} ({case.equipment.hcpcs_code})\n"
            f"- Supplier: {supplier.name}, phone {supplier.phone}. What they told us: {supplier.note}\n"
            + cost_facts(case)
            + 
            f"- Our callback number, for her to reach us: {OUR_CALLBACK_NUMBER}"
        ),
    )

    if not transcript:
        case.patient_status = "no_answer"
        return patient_missed_call(case, retry="call_patient")
    case.patient_missed_calls = 0
    case.supplier_told_to_patient = supplier.id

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
        hand_off_when_ready(case)
    else:
        case.patient_status = "unclear"
        case.escalate(
            f"Eleanor isn't clearly on board (agrees: {outcome.agrees_to_plan}, understands cost: "
            f"{outcome.understands_cost}). Her concerns: {outcome.concerns or 'not stated'}.",
            resume="call_patient",
        )


# ---------------------------------------------------------------------------
# The handoff: connect the signed order with the chosen supplier
# ---------------------------------------------------------------------------


def hand_off_when_ready(case: Case) -> None:
    """Once Eleanor has agreed, hand the case to a supplier (if we're not already)."""
    if case.patient_status == "agreed" and case.chosen_supplier is None:
        start_handoff(case)


def start_handoff(case: Case) -> None:
    supplier = next((s for s in case.suppliers if s.status == "can_serve"), None)
    if supplier is None:
        case.log("system", "No supplier left who can serve Eleanor. Calling more suppliers.")
        if not any(t.kind == "call_next_supplier" for t in case.tasks):
            case.schedule("call_next_supplier")
        return
    case.chosen_supplier, case.delivery_status, case.delivery_date = supplier.id, "not_started", None
    case.log("system", f"Handing off to {supplier.name}: booking the delivery.")
    case.schedule("book_delivery")


def book_delivery(case: Case) -> None:
    supplier = case.supplier(case.chosen_supplier)
    transcript = talk(
        case,
        party=supplier.id,
        note=f"Called {supplier.name} to book the delivery.",
        persona=world.supplier(supplier, case.calls_to(supplier.id) + 1, case.calls),
        goal=(
            f"The patient has chosen you to deliver her {case.equipment.description.lower()} "
            f"({case.equipment.hcpcs_code}). Set up the delivery: give them her details and delivery "
            "preference, and confirm they'll bill Medicare with assignment. Ask for: (1) their fax number, "
            f"so {case.pcp.name}'s office can send them the signed order (read it back to them to check); (2) that they call her to set a "
            "delivery date and tell her the exact amount she'll owe before delivering (we told her they "
            "would); (3) roughly when they expect to deliver."
        ),
        facts=(
            f"- Patient: {case.patient.name}, born {case.patient.date_of_birth}, {case.patient.insurance}\n"
            f"- Address: {case.patient.address}; phone: {case.patient.phone}\n"
            f"- Medicare number (for billing): {case.patient.medicare_number}\n"
            "  (She has chosen this supplier, so they now need these to deliver, bill and identify her.)\n"
            + CONSENT_FACT
            + 
            f"- Her delivery preference: {case.delivery_preference or 'not stated'}\n"
            f"- Equipment: {case.equipment.description}, billing code {case.equipment.hcpcs_code}\n"
            f"- The signed order is with {case.pcp.practice}; they'll fax it once we give them a number\n"
            f"- Our callback number, for them to reach us: {OUR_CALLBACK_NUMBER}"
        ),
    )
    if not transcript:
        return supplier_missed_call(case, supplier, retry="book_delivery")

    outcome = llm.extract(BookingCallOutcome, READ_BOOKING_CALL, phone.as_text(transcript))
    case.log("ai", outcome.summary)

    # Her signed order (with her Medicare number) goes to this fax: it must be a real
    # number the supplier said, not one Claude misheard or made up.
    fax = checked(case, "fax number", outcome.fax_number, checks.heard_fax(outcome.fax_number, transcript))
    date = checked(case, "delivery date", outcome.delivery_date, checks.heard_date(outcome.delivery_date, transcript))
    if outcome.will_deliver != "yes":
        drop_supplier(case, supplier, "Wouldn't book the delivery")
    elif not fax:
        case.escalate(f"{supplier.name} agreed to deliver, but we didn't get a usable fax number for the order.", resume="book_delivery")
    else:
        supplier.fax = fax
        case.delivery_status, case.delivery_date = "booked", date
        when = f" ({date})" if date else ""
        case.log("system", f"{supplier.name} will deliver{when}. Asking {case.pcp.practice} to fax them the order.")
        case.schedule("send_order")


def send_order(case: Case) -> None:
    supplier = case.supplier(case.chosen_supplier)
    supplier.order_faxes += 1
    attempt = case.calls_to("pcp") + 1
    transcript = talk(
        case,
        party="pcp",
        note=f"Called {case.pcp.practice} to fax the order to {supplier.name}.",
        persona=world.pcp_front_desk(case.calls),
        goal=(
            f"Ask the office to fax {case.pcp.name}'s signed order for {case.patient.name}'s "
            f"{case.equipment.description.lower()} ({case.equipment.hcpcs_code}) to {supplier.name} "
            f"at {supplier.fax}, and to confirm they'll send it today."
        ),
        facts=(
            f"- Patient: {case.patient.name}, born {case.patient.date_of_birth}\n"
            f"- The order is signed, code {case.order_code}\n"
            f"- Supplier: {supplier.name}. She agreed to this supplier.\n"
            f"- Their fax number is {supplier.fax}: they gave it to us themselves when we booked the delivery\n"
            + CONSENT_FACT
            + f"- Our callback number, for them to reach us: {OUR_CALLBACK_NUMBER}"
        ),
    )

    outcome = llm.extract(SendOrderCallOutcome, READ_SEND_ORDER_CALL, phone.as_text(transcript))
    case.log("ai", outcome.summary)

    if outcome.will_send == "yes":
        case.delivery_status = "order_sent"
        case.log("system", f"Order is on its way to {supplier.name}. Checking with them in {SUPPLIER_CHECK_AFTER.days} day.")
        case.schedule("confirm_with_supplier", after=SUPPLIER_CHECK_AFTER)
    else:
        case.escalate(f"{case.pcp.practice} didn't clearly agree to fax the order to {supplier.name}.", resume="send_order")


def confirm_with_supplier(case: Case) -> None:
    supplier = case.supplier(case.chosen_supplier)
    transcript = talk(
        case,
        party=supplier.id,
        note=f"Called {supplier.name} to check on the delivery.",
        persona=world.supplier(supplier, case.calls_to(supplier.id) + 1, case.calls),
        goal=(
            f"Follow up on {case.patient.name}'s delivery. Ask: (1) did they receive {case.pcp.name}'s "
            "signed order, and can they read you the item and billing code on it; (2) have they called her "
            "to set a date and tell her what she'll owe; (3) what is the delivery date."
        ),
        facts=(
            f"- Patient: {case.patient.name}, born {case.patient.date_of_birth}\n"
            f"- Address: {case.patient.address}; phone: {case.patient.phone}\n"
            f"- Medicare number: {case.patient.medicare_number}\n"
            "  (They're her supplier now; share these if they need to verify who she is.)\n"
            + CONSENT_FACT
            + 
            f"- Equipment: {case.equipment.description}, billing code {case.equipment.hcpcs_code}\n"
            f"- {case.pcp.practice} said they'd fax the signed order to {supplier.fax}\n"
            f"- Our callback number, for them to reach us: {OUR_CALLBACK_NUMBER}"
        ),
    )
    if not transcript:
        return supplier_missed_call(case, supplier, retry="confirm_with_supplier")

    outcome = llm.extract(SupplierCheckCallOutcome, READ_SUPPLIER_CHECK_CALL, phone.as_text(transcript))
    case.log("ai", outcome.summary)

    code = normalize_code(outcome.order_code)
    code = checked(case, "billing code", code, checks.heard_code(code, transcript))
    date = checked(case, "delivery date", outcome.delivery_date, checks.heard_date(outcome.delivery_date, transcript))
    if outcome.received_order == "unclear":
        # We couldn't tell (e.g. they wouldn't discuss it). Re-faxing blindly won't help.
        case.escalate(f"Couldn't confirm with {supplier.name} whether they have the order.", resume="confirm_with_supplier")
    elif outcome.received_order == "no":
        if supplier.order_faxes >= ORDER_MAX_FAXES:
            case.escalate(f"{supplier.name} still hasn't received the order after {supplier.order_faxes} faxes.", resume="send_order")
        else:
            case.log("system", f"{supplier.name} hasn't received the order. Asking the office to fax it again.")
            case.schedule("send_order")
    elif code and code != case.equipment.hcpcs_code:
        # The claim is billed from this order: a mismatch here means a denied claim.
        case.escalate(f"{supplier.name}'s copy of the order says {code}, not {case.equipment.hcpcs_code}.")
    else:
        case.delivery_status = "confirmed"
        case.delivery_date = date or case.delivery_date
        readback = f"its code ({code}) matches" if code else "they didn't read the code back"
        case.log("system", f"{supplier.name} has the order ({readback}). Delivery: {case.delivery_date or 'date not given'}.")
        if outcome.talked_to_patient != "yes":
            case.log("system", f"{supplier.name} hasn't reached Eleanor yet. We'll confirm the date with her ourselves.")
        case.schedule("update_patient")


def update_patient(case: Case) -> None:
    """Tell Eleanor who's delivering and when, and make sure it works for her."""
    supplier = case.supplier(case.chosen_supplier)
    changed = case.supplier_told_to_patient not in (None, supplier.id)
    previous = case.supplier(case.supplier_told_to_patient).name if changed else None
    transcript = talk(
        case,
        party="patient",
        note="Called Eleanor to confirm her delivery.",
        persona=world.patient(
            case.calls_to("patient") + 1,
            topic="update",
            scenario=case.scenario,
            delivering=supplier.name,
            told_before=previous,
        ),
        goal=(
            "Update the patient on her wheelchair delivery: "
            + (
                f"(1) it will now come from {supplier.name}, not {previous}, because {previous} stopped "
                "responding after agreeing; "
                if changed
                else f"(1) {supplier.name} is delivering it; "
            )
            + f"(2) delivery is set for {case.delivery_date or 'a date the supplier will confirm'}: check "
            "that works for her. If it doesn't, ask which day would, and tell her WE will arrange it with "
            "the supplier and call her back. Never ask her to call the supplier herself. (3) Check the "
            "supplier has talked her through exactly what she'll owe. If money comes up, use only the "
            "estimate in the facts."
        ),
        facts=(
            f"- Patient: {case.patient.name}, {case.patient.address}\n"
            f"- Supplier: {supplier.name}, phone {supplier.phone}\n"
            + cost_facts(case)
            + 
            f"- Delivery date from the supplier: {case.delivery_date or 'not given'}\n"
            f"- Her delivery preference: {case.delivery_preference or 'not stated'}\n"
            f"- Our callback number, for her to reach us: {OUR_CALLBACK_NUMBER}"
        ),
    )
    if not transcript:
        return patient_missed_call(case, retry="update_patient")
    case.patient_missed_calls = 0
    case.supplier_told_to_patient = supplier.id

    outcome = llm.extract(PatientUpdateCallOutcome, READ_PATIENT_UPDATE_CALL, phone.as_text(transcript))
    case.log("ai", outcome.summary)
    outcome.requested_date = checked(case, "day she asked for", outcome.requested_date, checks.heard_date(outcome.requested_date, transcript))

    if outcome.date_works_for_her != "yes" and outcome.requested_date:
        # We move it for her: she shouldn't have to chase the supplier herself.
        if case.reschedules >= MAX_RESCHEDULES:
            case.escalate(f"Eleanor still can't do the delivery date after {case.reschedules} reschedules.", resume="update_patient")
        else:
            case.requested_delivery_date = outcome.requested_date
            case.log("system", f"The date doesn't suit Eleanor. Asking {supplier.name} to move it to {outcome.requested_date}.")
            case.schedule("reschedule_delivery")
        return
    if outcome.date_works_for_her == "no":
        case.escalate(
            f"The delivery date from {supplier.name} doesn't work for Eleanor, and she didn't name another day.",
            resume="update_patient",
        )
        return
    if outcome.supplier_explained_cost != "yes":
        case.log("system", f"{supplier.name} hasn't gone over her exact cost yet; she knows to expect that before delivery.")
    case.log("system", f"Eleanor is set for delivery. Checking in {DELIVERY_CHECK_AFTER.days} days that it arrived.")
    case.schedule("check_delivered", after=DELIVERY_CHECK_AFTER)


def reschedule_delivery(case: Case) -> None:
    """Ask the supplier to move the delivery to the day Eleanor asked for."""
    supplier = case.supplier(case.chosen_supplier)
    case.reschedules += 1
    transcript = talk(
        case,
        party=supplier.id,
        note=f"Called {supplier.name} to move the delivery date for Eleanor.",
        persona=world.supplier(supplier, case.calls_to(supplier.id) + 1, case.calls),
        goal=(
            f"{case.patient.name} can't do the current delivery date ({case.delivery_date}). Ask them to move "
            f"it to {case.requested_delivery_date}, or the closest morning they can do, and confirm the new date."
        ),
        facts=(
            f"- Patient: {case.patient.name}, born {case.patient.date_of_birth}\n"
            f"- Current delivery date: {case.delivery_date}\n"
            f"- The day she asked for: {case.requested_delivery_date}\n"
            f"- Her general preference: {case.delivery_preference or 'not stated'}\n"
            + CONSENT_FACT
            + f"- Our callback number, for them to reach us: {OUR_CALLBACK_NUMBER}"
        ),
    )
    if not transcript:
        return supplier_missed_call(case, supplier, retry="reschedule_delivery")

    outcome = llm.extract(RescheduleCallOutcome, READ_RESCHEDULE_CALL, phone.as_text(transcript))
    case.log("ai", outcome.summary)
    outcome.new_date = checked(case, "new delivery date", outcome.new_date, checks.heard_date(outcome.new_date, transcript))

    if outcome.agreed == "yes" and outcome.new_date:
        case.delivery_date = outcome.new_date
        case.log("system", f"Delivery moved to {outcome.new_date}. Letting Eleanor know.")
        case.schedule("update_patient")
    else:
        case.escalate(f"{supplier.name} wouldn't move the delivery to {case.requested_delivery_date} for Eleanor.", resume="reschedule_delivery")


def check_delivered(case: Case) -> None:
    """The last step: ask Eleanor whether the wheelchair arrived and is right."""
    supplier = case.supplier(case.chosen_supplier)
    transcript = talk(
        case,
        party="patient",
        note="Called Eleanor to check her wheelchair arrived.",
        persona=world.patient(
            case.calls_to("patient") + 1,
            topic="delivered",
            scenario=case.scenario,
            arrived=world.order_received(supplier, case.calls),
        ),
        goal=(
            f"Check that her {case.equipment.description.lower()} from {supplier.name} arrived, that it's the "
            "right chair, and that everything is OK. If it all went well, thank her and let her know the "
            "case is complete and she can call us anytime."
        ),
        facts=(
            f"- Patient: {case.patient.name}\n"
            f"- Equipment: {case.equipment.description}\n"
            f"- Supplier: {supplier.name}, expected {case.delivery_date or 'recently'}\n"
            f"- Our callback number, for her to reach us: {OUR_CALLBACK_NUMBER}"
        ),
    )
    if not transcript:
        return patient_missed_call(case, retry="check_delivered")
    case.patient_missed_calls = 0

    outcome = llm.extract(DeliveryCheckCallOutcome, READ_DELIVERY_CHECK_CALL, phone.as_text(transcript))
    case.log("ai", outcome.summary)

    if outcome.delivered == "yes" and not outcome.problem:
        case.delivery_status = "delivered"
        case.log("system", f"Case complete: Eleanor has her wheelchair from {supplier.name}.")
    elif outcome.delivered == "yes":
        case.escalate(f"Eleanor got the wheelchair, but there's a problem: {outcome.problem}.")
    else:
        case.escalate(
            f"Eleanor's wheelchair hasn't arrived (expected {case.delivery_date or 'by now'}). {outcome.problem or ''}".strip(),
            resume="confirm_with_supplier",
        )


def patient_missed_call(case: Case, retry: TaskKind) -> None:
    """Eleanor didn't pick up: try again later, and after a few tries, a person checks on her."""
    case.patient_missed_calls += 1
    case.record_call("patient", [], "Called Eleanor: no answer.")
    if case.patient_missed_calls < PATIENT_MAX_ATTEMPTS:
        case.log("system", f"Trying Eleanor again in {PATIENT_RETRY_AFTER.seconds // 3600} hours.")
        case.schedule(retry, after=PATIENT_RETRY_AFTER)
    else:
        case.patient_missed_calls = 0
        case.escalate(f"Eleanor hasn't answered {PATIENT_MAX_ATTEMPTS} calls in a row. Someone should check on her.", resume=retry)


def supplier_missed_call(case: Case, supplier: Supplier, retry: TaskKind) -> None:
    """A supplier we're handing off to didn't pick up."""
    supplier.missed_calls += 1
    case.record_call(supplier.id, [], f"Called {supplier.name}: no answer.")
    if supplier.missed_calls >= SUPPLIER_SILENT_AFTER_MISSED:
        drop_supplier(case, supplier, f"Agreed to deliver, then stopped answering ({supplier.missed_calls} missed calls)")
    else:
        case.log("system", f"No answer from {supplier.name}. Trying again in {SUPPLIER_RETRY_AFTER.seconds // 3600} hours.")
        case.schedule(retry, after=SUPPLIER_RETRY_AFTER)


def drop_supplier(case: Case, supplier: Supplier, why: str) -> None:
    """Stop working with this supplier and move on to the backup."""
    supplier.status, supplier.note = "cannot_serve", why
    case.chosen_supplier, case.delivery_status, case.delivery_date = None, "not_started", None
    case.log("system", f"Dropping {supplier.name}: {why.lower()}. Moving on to the backup.")
    if supplier.fax:
        # They were booked, so they have her details and maybe her order. If we don't
        # tell them it's off, she could get two chairs and Medicare two claims.
        supplier.status = "dropped"
        case.schedule("cancel_with_supplier")
    start_handoff(case)


def cancel_with_supplier(case: Case) -> None:
    """Tell each supplier we dropped that Eleanor's order is off: don't deliver, don't bill."""
    for supplier in [s for s in case.suppliers if s.status == "dropped"]:
        transcript = talk(
            case,
            party=supplier.id,
            note=f"Called {supplier.name} to cancel Eleanor's order.",
            persona=world.supplier(supplier, case.calls_to(supplier.id) + 1, case.calls),
            goal=(
                f"Tell them {case.patient.name}'s order for a {case.equipment.description.lower()} "
                f"({case.equipment.hcpcs_code}) is cancelled: another supplier is providing it. Ask them not "
                "to deliver it or bill Medicare for it, and to confirm they've cancelled it."
            ),
            facts=(
                f"- Patient: {case.patient.name}, born {case.patient.date_of_birth}\n"
                f"- We booked the delivery with them earlier; {case.pcp.practice} may have faxed them the order\n"
                f"- Why it's off: {supplier.note}\n"
                + CONSENT_FACT
                + f"- Our callback number, for them to reach us: {OUR_CALLBACK_NUMBER}"
            ),
        )
        if transcript:
            outcome = llm.extract(CancellationCallOutcome, READ_CANCELLATION_CALL, phone.as_text(transcript))
            case.log("ai", outcome.summary)
            if outcome.cancelled == "yes":
                supplier.status, supplier.note = "cancelled", "Order cancelled (confirmed by phone)"
                case.log("system", f"{supplier.name} confirmed they've cancelled Eleanor's order.")
                continue
        else:
            case.record_call(supplier.id, [], f"Called {supplier.name}: no answer.")
        # No clear yes by phone: put it in writing, to the fax number they gave us.
        phone.send_fax(
            supplier.fax,
            f"CANCELLATION: {case.patient.name} (DOB {case.patient.date_of_birth}), "
            f"{case.equipment.description} {case.equipment.hcpcs_code}. Do not deliver. Do not bill Medicare. "
            f"Questions: {OUR_CALLBACK_NUMBER}.",
        )
        supplier.status, supplier.note = "cancelled", "Order cancelled in writing (fax)"
        case.log("system", f"Couldn't confirm by phone, so faxed {supplier.name} a written cancellation at {supplier.fax}: do not deliver, do not bill Medicare.")


def talk(case: Case, party: str, note: str, persona: Persona, goal: str, facts: str) -> list[Turn]:
    """Place a call: Mira talks to whoever answers (see phone.py).

    If someone picks up, the call goes on the timeline, and we check that every
    dollar figure Mira said is one we gave her. Telling Eleanor a wrong amount is
    exactly how "confused about what she owes" starts, so a made-up figure goes to
    a person to set straight.
    """
    transcript = phone.call(persona=persona, goal=goal, facts=facts, today=today(case))
    if transcript:
        case.record_call(party, transcript, note)
        if invented := checks.money_not_given(transcript, facts):
            case.escalate(
                f"Mira said {', '.join(invented)} on this call, but that isn't a figure we gave her. "
                "Someone should check what she said and set it straight."
            )
    return transcript


def checked(case: Case, what: str, read: str | None, kept: str | None) -> str | None:
    """Keep what Claude read only if the check kept it; say so on the timeline if not."""
    if read and not kept:
        case.log("system", f'Claude read the {what} as "{read}", but we couldn\'t find that on the call. Treating it as not given.')
    return kept


def today(case: Case) -> str:
    """The case's current date, as people say it: "Wednesday, December 2, 2026"."""
    return f"{case.now:%A, %B} {case.now.day}, {case.now.year}"


HANDLERS = {
    "request_order": request_order,
    "check_order": check_order,
    "call_next_supplier": call_next_supplier,
    "call_patient": call_patient,
    "book_delivery": book_delivery,
    "send_order": send_order,
    "confirm_with_supplier": confirm_with_supplier,
    "update_patient": update_patient,
    "reschedule_delivery": reschedule_delivery,
    "check_delivered": check_delivered,
    "cancel_with_supplier": cancel_with_supplier,
}
