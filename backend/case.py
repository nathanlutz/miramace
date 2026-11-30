"""
The Case: everything we know about one patient's equipment request.

This is the system's source of truth. Later pieces (timeline, phone calls,
the engine) all read and update a Case. It's saved as a JSON file so the
state survives restarts and is easy to inspect by hand.
"""

import csv
import re
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Literal
from zoneinfo import ZoneInfo

from pydantic import BaseModel

CASES_DIR = Path(__file__).parent / "data" / "cases"
# The Medicare supplier directory from the take-home: name, phone, address. Nothing else.
SUPPLIER_DIRECTORY = Path(__file__).parent / "supplier_directory.csv"

# Everyone involved (Eleanor, her PCP, the suppliers) is in Chicago.
CHICAGO = ZoneInfo("America/Chicago")


# ---------------------------------------------------------------------------
# What a case looks like
# ---------------------------------------------------------------------------


class Patient(BaseModel):
    name: str
    age: int
    insurance: str
    date_of_birth: str | None = None  # how offices and suppliers confirm they have the right patient
    phone: str | None = None
    address: str | None = None
    medicare_number: str | None = None  # the MBI on her Medicare card; suppliers bill with it

    @property
    def zip_code(self) -> str | None:
        return self.address.split()[-1] if self.address else None


class Equipment(BaseModel):
    description: str
    hcpcs_code: str  # the billing code; must match the order and the claim


class Physician(BaseModel):
    name: str
    practice: str
    phone: str


# Where the doctor's written order stands. Medicare won't pay without a signed one,
# and it denies the claim if the order's billing code doesn't match what's delivered.
OrderStatus = Literal["verbal_only", "requested", "needs_correction", "signed"]

# What we know about whether a supplier can serve this patient.
SupplierStatus = Literal[
    "not_called",  # haven't tried yet
    "no_answer",  # tried, nobody picked up
    "cannot_serve",  # a clear no on something we need (see `note`)
    "can_serve",  # yes to everything we need
    "unclear",  # we talked, but couldn't tell
    "call_back",  # no answer or unclear the first time: we'll call once more
    "dropped",  # we booked them, then stopped working with them: they still have her details
    "cancelled",  # told the order is off (by phone, or in writing)
]


class Supplier(BaseModel):
    """A supplier from the directory, and where they stand on this case."""

    id: str  # short name used to refer to them, e.g. "lakeshore-home-medical-equipment"
    name: str
    phone: str
    address: str
    status: SupplierStatus = "not_called"
    note: str | None = None  # one line: why they can or can't serve her
    fax: str | None = None  # where the doctor's office sends the order; they give it to us at booking
    order_faxes: int = 0  # how many times we've asked the doctor's office to fax them the order
    missed_calls: int = 0  # unanswered calls after they agreed to deliver


# Who on our side did something on the case:
#   system   -> plain code (deciding what's next, checking Medicare's rules)
#   ai       -> Claude (making calls, reading what was said)
#   advocate -> a care advocate, the one person in the loop
# Keeping these separate makes it visible where AI is (and isn't) involved.
# Outside parties (Eleanor, the PCP's office, suppliers) never act directly;
# what they say reaches the case through a call made by one of these.
Actor = Literal["system", "ai", "advocate"]


class Turn(BaseModel):
    """One thing said on a phone call."""

    speaker: Literal["us", "them"]
    text: str


class Call(BaseModel):
    """A phone call we made, with everything that was said."""

    at: datetime
    party: str  # who we called: "pcp" for now; later "patient" or a supplier
    transcript: list[Turn]


class Event(BaseModel):
    """One entry on the case's timeline."""

    at: datetime
    actor: Actor
    text: str
    call: int | None = None  # index into case.calls, if this event was a call


# The kinds of work the engine knows how to do. Each one has a handler in engine.py.
TaskKind = Literal[
    "request_order",
    "check_order",
    "call_next_supplier",
    "call_patient",
    "book_delivery",
    "send_order",
    "confirm_with_supplier",
    "update_patient",
    "reschedule_delivery",
    "check_delivered",
    "cancel_with_supplier",
]

# Which version of the (mock) outside world this case runs against. See world.py.
Scenario = Literal["as_written", "hard_to_reach"]

# Where things stand with the patient herself.
PatientStatus = Literal[
    "not_contacted",  # we haven't called her about the plan yet
    "no_answer",  # we tried; she didn't pick up
    "agreed",  # she's OK with the plan and understands what she'll owe
    "declined",  # she doesn't want to go ahead
    "unclear",  # we talked, but she's unsure or confused (e.g. about cost)
]


# The handoff to the chosen supplier, step by step.
DeliveryStatus = Literal[
    "not_started",  # no supplier booked yet
    "booked",  # the supplier agreed to deliver and gave us a fax number
    "order_sent",  # the doctor's office says it faxed them the signed order
    "confirmed",  # the supplier has the order (right code) and a delivery date
    "delivered",  # Eleanor has her wheelchair: the case is complete
]


class CostEstimate(BaseModel):
    """What the patient will owe, worked out in code from Medicare's numbers."""

    approved_amount: Decimal  # what Medicare allows for the item
    deductible_remaining: Decimal  # how much of this year's Part B deductible she still has to pay
    patient_share: Decimal  # what she owes: the rest of her deductible, then 20% of what's left

    def as_sentence(self) -> str:
        """Every figure needed to explain it, so nobody has to do arithmetic on a call."""
        deductible_part = min(self.approved_amount, self.deductible_remaining)
        rest = self.approved_amount - deductible_part
        coinsurance = self.patient_share - deductible_part
        return (
            f"about ${self.patient_share:,.2f} in total: ${deductible_part:,.2f} to finish this year's "
            f"Part B deductible, plus ${coinsurance:,.2f} (20% of the remaining ${rest:,.2f} of the "
            f"${self.approved_amount:,.2f} Medicare-approved amount). Where these come from: Medicare's "
            f"records show ${self.deductible_remaining:,.2f} of her Part B deductible is still unpaid this "
            f"year, and ${self.approved_amount:,.2f} is Medicare's set price for this wheelchair"
        )


class Task(BaseModel):
    """A piece of work the engine will do once the case's clock reaches `due`."""

    due: datetime
    kind: TaskKind


class Escalation(BaseModel):
    """Something the system shouldn't handle alone, waiting for a care advocate."""

    at: datetime
    reason: str
    # What the system retries once an advocate has dealt with it (None: nothing to retry).
    resume: TaskKind | None = None
    resolved_at: datetime | None = None
    resolution: str | None = None  # the advocate's note


class Case(BaseModel):
    id: str
    scenario: Scenario = "as_written"
    patient: Patient
    equipment: Equipment
    pcp: Physician
    order_status: OrderStatus
    order_code: str | None = None  # the billing code written on the signed order, as read back to us
    timeline: list[Event] = []
    tasks: list[Task] = []  # work still to do, in no particular order
    calls: list[Call] = []  # every phone call made on this case
    suppliers: list[Supplier] = []  # everyone in the directory, in directory order
    patient_status: PatientStatus = "not_contacted"
    patient_missed_calls: int = 0  # unanswered calls in a row; reset when she picks up
    supplier_told_to_patient: str | None = None  # the supplier we last told her about
    delivery_preference: str | None = None  # when she'd like it delivered, in her words
    cost_estimate: CostEstimate | None = None  # what she'll owe; worked out before we call her
    escalations: list[Escalation] = []  # the care advocate's inbox for this case
    chosen_supplier: str | None = None  # id of the supplier we're handing off to
    delivery_status: DeliveryStatus = "not_started"
    delivery_date: str | None = None  # as the supplier said it, e.g. "Friday morning, Dec 4"
    requested_delivery_date: str | None = None  # a different day Eleanor asked for
    reschedules: int = 0  # times we've asked the supplier to move the date for her

    # Simulated time. Each case keeps its own clock, so a demo can skip ahead
    # days in seconds. In production this would simply be the real time.
    now: datetime

    def log(self, actor: Actor, text: str) -> None:
        """Record something that happened. The timeline is append-only."""
        self.timeline.append(Event(at=self.now, actor=actor, text=text))

    def record_call(self, party: str, transcript: list[Turn], text: str) -> None:
        """Keep a call (an empty transcript means nobody answered) and put it on the timeline.

        The actor is "ai" because Mira, our Claude caller, placed the call.
        """
        self.calls.append(Call(at=self.now, party=party, transcript=transcript))
        self.timeline.append(Event(at=self.now, actor="ai", text=text, call=len(self.calls) - 1))

    def escalate(self, reason: str, resume: TaskKind | None = None) -> None:
        """Hand something to a care advocate. The rest of the case keeps moving."""
        self.escalations.append(Escalation(at=self.now, reason=reason, resume=resume))
        self.log("system", f"Needs a care advocate: {reason}")

    def resolve_escalation(self, index: int, note: str) -> None:
        """A care advocate has dealt with it. If there's something to retry, retry it now."""
        escalation = self.escalations[index]
        if escalation.resolved_at is not None:
            raise ValueError("Already resolved")
        escalation.resolved_at, escalation.resolution = self.now, note
        self.log("advocate", f"Resolved \"{escalation.reason}\" Note: {note}")
        if escalation.resume:
            self.schedule(escalation.resume)

    def supplier(self, supplier_id: str) -> Supplier:
        return next(s for s in self.suppliers if s.id == supplier_id)

    def calls_to(self, party: str) -> int:
        return sum(1 for call in self.calls if call.party == party)

    def schedule(self, kind: TaskKind, after: timedelta = timedelta(0)) -> None:
        """Queue up work for later (or for right now, if `after` is zero)."""
        self.tasks.append(Task(due=self.now + after, kind=kind))

    def move_clock_to(self, time: datetime) -> None:
        """Set this case's time. Time never goes backwards."""
        if time < self.now:
            raise ValueError("Time can't go backwards")
        self.now = time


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


def load_supplier_directory() -> list[Supplier]:
    with SUPPLIER_DIRECTORY.open() as file:
        return [
            Supplier(
                id=re.sub(r"[^a-z0-9]+", "-", row["supplier_name"].lower()).strip("-"),
                name=row["supplier_name"],
                phone=row["phone"],
                address=row["address"],
            )
            for row in csv.DictReader(file)
        ]


def eleanor_case(scenario: Scenario = "as_written") -> Case:
    case = Case(
        id="eleanor",
        scenario=scenario,
        patient=Patient(
            name="Eleanor Martinez",
            age=72,
            insurance="Original Medicare (Part B), no supplemental plan",
            # ASSUMED: the take-home's intake summary doesn't list these, but any
            # real intake call would capture them. The values are made up; the
            # Medicare number is the example MBI that CMS publishes.
            date_of_birth="March 14, 1954",
            phone="(773) 555-0164",
            address="4721 N Lincoln Ave, Chicago, IL 60625",
            medicare_number="1EG4-TE5-MK73",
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
        suppliers=load_supplier_directory(),
        # The case starts on a Monday morning, when offices are open.
        now=datetime(2026, 11, 30, 9, 0, tzinfo=CHICAGO),
    )
    case.log("system", "Case opened from intake. PCP noted a verbal order; written order not yet submitted.")
    # Two things have to line up, and neither waits on the other, so start both:
    # the signed order (nothing gets paid without it) and a supplier who can deliver.
    case.schedule("request_order")
    case.schedule("call_next_supplier")
    return case
