"""
The Case: everything we know about one patient's equipment request.

This is the system's source of truth. Later pieces (timeline, phone calls,
the engine) all read and update a Case. It's saved as a JSON file so the
state survives restarts and is easy to inspect by hand.
"""

from pathlib import Path
from typing import Literal

from pydantic import BaseModel

CASES_DIR = Path(__file__).parent / "data" / "cases"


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


class Case(BaseModel):
    id: str
    patient: Patient
    equipment: Equipment
    pcp: Physician
    order_status: OrderStatus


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
    return Case(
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
    )
