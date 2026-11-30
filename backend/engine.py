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
from case import Case, Task

# How long to wait for the PCP's office before following up on the order.
ORDER_FOLLOW_UP_AFTER = timedelta(days=2)
# If the call got nowhere (no request taken), try again sooner.
ORDER_RETRY_AFTER = timedelta(days=1)

# Our care team's phone line, for people to call us back. (A made-up number.)
OUR_CALLBACK_NUMBER = "(312) 555-0100"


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
            f"- Our callback number: {OUR_CALLBACK_NUMBER}"
        ),
    )
    case.record_call("pcp", transcript, f"Called {case.pcp.practice} about the written order (call #{attempt}).")

    # Claude reads the call. Code decides what to do about it.
    outcome = llm.extract(OrderCallOutcome, READ_ORDER_CALL, phone.as_text(transcript))
    case.log("ai", outcome.summary)

    if outcome.order == "signed":
        case.order_status = "signed"
        case.log("system", "Written order is signed.")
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

First, `summary`: one plain sentence for the case timeline saying what the office
told us, and what (if anything) they did about the order on this call.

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


HANDLERS = {
    "request_order": request_order,
    "check_order": check_order,
}
