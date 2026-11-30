"""
The Case: everything we know about one patient's equipment request.

This is the system's source of truth. Later pieces (timeline, phone calls,
the engine) all read and update a Case. It's saved as a JSON file so the
state survives restarts and is easy to inspect by hand.
"""

from datetime import datetime, timedelta
from pathlib import Path
from typing import Literal
from zoneinfo import ZoneInfo

from pydantic import BaseModel

CASES_DIR = Path(__file__).parent / "data" / "cases"

# Everyone involved (Eleanor, her PCP, the suppliers) is in Chicago.
CHICAGO = ZoneInfo("America/Chicago")


# ---------------------------------------------------------------------------
# What a case looks like
# ---------------------------------------------------------------------------


class Patient(BaseModel):
    name: str
    age: int
    insurance: str
    phone: str | None = None
    # Not captured at intake. We need it to know which suppliers are in range.
    address: str | None = None


class Equipment(BaseModel):
    description: str
    hcpcs_code: str  # the billing code; must match the order and the claim


class Physician(BaseModel):
    name: str
    practice: str
    phone: str


# Where the doctor's written order stands. Medicare won't pay without a signed one.
OrderStatus = Literal["verbal_only", "requested", "signed"]

# Who on our side did something on the case:
#   system   -> plain code (deciding what's next, checking Medicare's rules)
#   ai       -> Claude (making calls, reading what was said)
#   advocate -> a care advocate, the one person in the loop
# Keeping these separate makes it visible where AI is (and isn't) involved.
# Outside parties (Eleanor, the PCP's office, suppliers) never act directly;
# what they say reaches the case through a call made by one of these.
Actor = Literal["system", "ai", "advocate"]


class Event(BaseModel):
    """One entry on the case's timeline."""

    at: datetime
    actor: Actor
    text: str


class Case(BaseModel):
    id: str
    patient: Patient
    equipment: Equipment
    pcp: Physician
    order_status: OrderStatus
    timeline: list[Event] = []

    # Simulated time. Each case keeps its own clock, so a demo can skip ahead
    # days in seconds. In production this would simply be the real time.
    now: datetime

    def log(self, actor: Actor, text: str) -> None:
        """Record something that happened. The timeline is append-only."""
        self.timeline.append(Event(at=self.now, actor=actor, text=text))

    def advance_clock(self, by: timedelta) -> None:
        """Move this case's time forward. Time never goes backwards."""
        if by <= timedelta(0):
            raise ValueError("Can only move time forward")
        self.now += by


# ---------------------------------------------------------------------------
# Saving and loading
# ---------------------------------------------------------------------------


def save_case(case: Case) -> None:
    CASES_DIR.mkdir(parents=True, exist_ok=True)
    (CASES_DIR / f"{case.id}.json").write_text(case.model_dump_json(indent=2))


def load_case(case_id: str) -> Case | None:
    path = CASES_DIR / f"{case_id}.json"
    if not path.exists():
        return None
    return Case.model_validate_json(path.read_text())


# ---------------------------------------------------------------------------
# The starting case from the take-home (intake already done)
# ---------------------------------------------------------------------------


def eleanor_case() -> Case:
    case = Case(
        id="eleanor",
        patient=Patient(
            name="Eleanor Martinez",
            age=72,
            insurance="Original Medicare (Part B), no supplemental plan",
        ),
        equipment=Equipment(
            description="Standard manual wheelchair",
            hcpcs_code="K0001",
        ),
        pcp=Physician(
            name="Dr. Sarah Chen",
            practice="Sunrise Family Medicine, Chicago IL",
            phone="(312) 555-0198",
        ),
        order_status="verbal_only",
        # The case starts on a Monday morning, when offices are open.
        now=datetime(2026, 11, 30, 9, 0, tzinfo=CHICAGO),
    )
    case.log("system", "Case opened from intake. PCP noted a verbal order; written order not yet submitted.")
    return case
