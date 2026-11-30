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

import phone
import world
from case import Case, Task

# How long to wait for the PCP's office before following up on the order.
ORDER_FOLLOW_UP_AFTER = timedelta(days=2)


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
            f"- This is call #{attempt} to the office about this order"
        ),
    )
    case.record_call("pcp", transcript, f"Called {case.pcp.practice} to request the written order.")
    case.schedule("check_order", after=ORDER_FOLLOW_UP_AFTER)


def check_order(case: Case) -> None:
    if case.order_status == "signed":
        return
    case.log(
        "system",
        f"Written order still not signed {ORDER_FOLLOW_UP_AFTER.days} days after asking. Following up.",
    )
    case.schedule("request_order")


HANDLERS = {
    "request_order": request_order,
    "check_order": check_order,
}
