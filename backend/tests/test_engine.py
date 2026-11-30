"""
Tests for the decisions: what the system does with what it hears.

Claude and the phone are stubbed out. Each test scripts what a call "said" (as
the outcome Claude would have filled in) and checks what the engine decides.
That's the point of keeping decisions in plain code: they can be tested like
any other code, offline, for free, in milliseconds.
"""

from datetime import timedelta
from decimal import Decimal

import pytest

import engine
import llm
import phone
from case import Turn, eleanor_case
from readers import (
    BookingCallOutcome,
    DeliveryCheckCallOutcome,
    OrderCallOutcome,
    PatientCallOutcome,
    PatientUpdateCallOutcome,
    SupplierCallOutcome,
    SupplierCheckCallOutcome,
)


@pytest.fixture
def world(monkeypatch):
    """Stub out the outside world. Set `answers` and queue up `outcomes` per test."""

    class Script:
        answers = True  # does whoever we call pick up?
        outcomes: list = []  # what Claude "reads" from each answered call, in order
        said: str | None = None  # what they said on the call; by default, everything the next outcome reads
        we_said: str = ""  # what Mira said on the call

    script = Script()

    def call(**kw):
        if not script.answers:
            return []
        reads = script.outcomes[0].model_dump().values() if script.outcomes else []
        said = script.said if script.said is not None else " ".join(str(v) for v in reads if isinstance(v, str))
        return [Turn(speaker="them", text=said), Turn(speaker="us", text=script.we_said)]

    monkeypatch.setattr(phone, "call", call)

    def extract(schema, instructions, text):
        outcome = script.outcomes.pop(0)
        assert isinstance(outcome, schema), f"expected a {schema.__name__}, got {type(outcome).__name__}"
        return outcome

    monkeypatch.setattr(llm, "extract", extract)
    return script


@pytest.fixture
def case():
    """Eleanor's case, with nothing scheduled: each test sets up what it needs."""
    c = eleanor_case()
    c.tasks = []
    return c


def order_call(order, code=None):
    return OrderCallOutcome(summary="(stub)", order=order, order_code=code)


def supplier_call(new="yes", assignment="yes", stock="yes", delivers="yes"):
    return SupplierCallOutcome(
        summary="(stub)",
        taking_new_medicare_patients=new,
        accepts_assignment=assignment,
        has_equipment_in_stock=stock,
        delivers_to_patient=delivers,
        earliest_delivery="Friday",
    )


def ready_for_handoff(case):
    """Order signed, two suppliers able to serve, and Eleanor on board."""
    case.order_status, case.order_code = "signed", "K0001"
    case.suppliers[0].status = case.suppliers[1].status = "can_serve"
    case.patient_status = "agreed"


# ---------------------------------------------------------------------------
# The clock and the runner
# ---------------------------------------------------------------------------


def test_tasks_run_at_their_due_time_even_when_skipping_ahead(case, world):
    world.outcomes = [order_call("waiting_for_signature"), order_call("signed", "K0001")]
    case.schedule("request_order")
    engine.run_until(case, case.now + timedelta(days=7))

    call_times = [call.at for call in case.calls]
    assert call_times[1] - call_times[0] == engine.ORDER_FOLLOW_UP_AFTER


def test_step_returns_false_when_nothing_is_left(case):
    assert engine.step(case) is False


# ---------------------------------------------------------------------------
# The written order
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("heard", ["K0001", "k 0001", "K-0001", " k0001 "])
def test_billing_code_is_compared_after_tidying(heard):
    assert engine.normalize_code(heard) == "K0001"


def test_wrong_billing_code_on_the_order_is_caught_and_corrected(case, world):
    world.outcomes = [order_call("signed", "K0003"), order_call("signed", "K0001")]

    engine.request_order(case)
    assert case.order_status == "needs_correction"
    assert case.order_code == "K0003"
    assert [t.kind for t in case.tasks] == ["request_order"]

    case.tasks = []
    engine.request_order(case)
    assert case.order_status == "signed"
    assert case.order_code == "K0001"


def test_wrong_code_is_caught_even_if_claude_reads_the_order_as_unsigned(case, world):
    world.outcomes = [order_call("waiting_for_signature", "K0003")]
    engine.request_order(case)
    assert case.order_status == "needs_correction"


def test_signed_without_a_code_read_back_is_not_trusted(case, world):
    world.outcomes = [order_call("signed", None)]
    engine.request_order(case)
    assert case.order_status != "signed"
    assert [t.kind for t in case.tasks] == ["request_order"]


@pytest.mark.parametrize("order", ["refused", "unclear"])
def test_refused_or_unclear_order_goes_to_an_advocate(case, world, order):
    world.outcomes = [order_call(order)]
    engine.request_order(case)
    assert case.escalations[-1].resume == "request_order"
    assert case.tasks == []


def test_order_chase_stops_and_escalates_after_too_many_calls(case, world):
    world.outcomes = [order_call("waiting_for_signature")] * engine.ORDER_MAX_CALLS
    case.schedule("request_order")
    engine.run_until(case, case.now + timedelta(days=60))

    assert case.calls_to("pcp") == engine.ORDER_MAX_CALLS
    assert len(case.escalations) == 1
    assert case.tasks == []


# ---------------------------------------------------------------------------
# Suppliers
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "answers, expected",
    [
        ({}, "can_serve"),
        ({"stock": "no"}, "cannot_serve"),
        ({"assignment": "no"}, "cannot_serve"),
        ({"new": "no", "stock": "unclear"}, "cannot_serve"),  # any clear "no" wins
        ({"delivers": "unclear"}, "unclear"),
    ],
)
def test_a_supplier_needs_a_yes_to_all_four_questions(case, world, answers, expected):
    world.outcomes = [supplier_call(**answers)]
    supplier = case.suppliers[0]
    engine.call_supplier(case, supplier)
    assert supplier.status == expected


def test_supplier_calls_stop_once_two_can_serve(case, world):
    world.outcomes = [supplier_call(stock="no"), supplier_call(), supplier_call()]
    case.schedule("call_next_supplier")
    engine.run_until(case, case.now + timedelta(days=1))

    assert [s.status for s in case.suppliers[:4]] == ["cannot_serve", "can_serve", "can_serve", "not_called"]


def test_no_supplier_at_all_goes_to_an_advocate(case, world):
    world.outcomes = [supplier_call(stock="no")] * len(case.suppliers)
    case.schedule("call_next_supplier")
    engine.run_until(case, case.now + timedelta(days=2))
    assert "none can serve" in case.escalations[-1].reason


# ---------------------------------------------------------------------------
# The patient
# ---------------------------------------------------------------------------


def test_patient_is_called_only_once_order_and_supplier_are_both_ready(case):
    engine.call_patient_when_ready(case)
    assert case.tasks == []

    case.order_status = "signed"
    engine.call_patient_when_ready(case)
    assert case.tasks == []

    case.suppliers[0].status = "can_serve"
    engine.call_patient_when_ready(case)
    engine.call_patient_when_ready(case)  # asking twice doesn't double-book
    assert [t.kind for t in case.tasks] == ["call_patient"]


def test_patient_who_never_answers_is_escalated_with_a_retry(case, world):
    world.answers = False
    case.order_status, case.suppliers[0].status = "signed", "can_serve"
    case.schedule("call_patient")
    engine.run_until(case, case.now + timedelta(days=2))

    assert case.calls_to("patient") == engine.PATIENT_MAX_ATTEMPTS
    assert case.escalations[-1].resume == "call_patient"


def test_patient_confused_about_cost_goes_to_an_advocate_not_ahead(case, world):
    world.outcomes = [
        PatientCallOutcome(
            summary="(stub)", agrees_to_plan="yes", understands_cost="no", delivery_preference=None, concerns="cost"
        )
    ]
    case.order_status, case.suppliers[0].status = "signed", "can_serve"
    engine.call_patient(case)

    assert case.patient_status == "unclear"
    assert case.chosen_supplier is None  # no handoff until she's on board
    assert case.escalations[-1].resume == "call_patient"


# ---------------------------------------------------------------------------
# Handoff and delivery
# ---------------------------------------------------------------------------


def test_supplier_who_goes_silent_is_dropped_for_the_backup(case, world):
    ready_for_handoff(case)
    first, backup = case.suppliers[0], case.suppliers[1]
    case.chosen_supplier, case.delivery_status = first.id, "order_sent"

    world.answers = False
    engine.confirm_with_supplier(case)  # first missed call: try again later
    assert first.status == "can_serve"
    assert [t.kind for t in case.tasks] == ["confirm_with_supplier"]

    case.tasks = []
    engine.confirm_with_supplier(case)  # second missed call: they've gone silent

    assert first.status == "cannot_serve"
    assert case.chosen_supplier == backup.id
    assert [t.kind for t in case.tasks] == ["book_delivery"]


def test_patient_hears_from_the_supplier_we_actually_booked(case, world, monkeypatch):
    # The mock Eleanor must know what really happened, not what usually happens in the demo.
    ready_for_handoff(case)
    told, booked = case.suppliers[0], case.suppliers[2]
    case.supplier_told_to_patient, case.chosen_supplier = told.id, booked.id
    personas = []
    monkeypatch.setattr(phone, "call", lambda **kw: personas.append(kw["persona"]) or [Turn(speaker="them", text="(stub)")])
    world.outcomes = [
        PatientUpdateCallOutcome(
            summary="(stub)", knows_delivery_date="yes", date_works_for_her="yes",
            requested_date=None, supplier_explained_cost="yes", concerns=None,
        )
    ]
    engine.update_patient(case)
    assert f"{booked.name} phoned you" in personas[0].instructions
    assert f"told a different company, {told.name}" in personas[0].instructions


def test_booking_without_a_fax_number_goes_to_an_advocate(case, world):
    ready_for_handoff(case)
    engine.start_handoff(case)
    world.outcomes = [
        BookingCallOutcome(summary="(stub)", will_deliver="yes", fax_number=None, will_call_patient="yes", delivery_date=None)
    ]
    case.tasks = []
    engine.book_delivery(case)
    assert case.escalations[-1].resume == "book_delivery"


def test_supplier_copy_of_the_order_is_checked_for_the_right_code(case, world):
    ready_for_handoff(case)
    case.chosen_supplier, case.delivery_status = case.suppliers[0].id, "order_sent"
    world.outcomes = [
        SupplierCheckCallOutcome(
            summary="(stub)", received_order="yes", order_code="K0003", talked_to_patient="yes", delivery_date="Friday"
        )
    ]
    engine.confirm_with_supplier(case)
    assert case.delivery_status == "order_sent"
    assert "K0003" in case.escalations[-1].reason


def test_unclear_receipt_is_escalated_rather_than_re_faxed(case, world):
    ready_for_handoff(case)
    case.chosen_supplier, case.delivery_status = case.suppliers[0].id, "order_sent"
    world.outcomes = [
        SupplierCheckCallOutcome(
            summary="(stub)", received_order="unclear", order_code=None, talked_to_patient="no", delivery_date=None
        )
    ]
    engine.confirm_with_supplier(case)
    assert case.tasks == []
    assert case.escalations[-1].resume == "confirm_with_supplier"


def test_case_closes_only_when_delivered_without_a_problem(case, world):
    ready_for_handoff(case)
    case.chosen_supplier, case.delivery_status = case.suppliers[0].id, "confirmed"

    world.outcomes = [DeliveryCheckCallOutcome(summary="(stub)", delivered="yes", problem="It's the wrong chair")]
    engine.check_delivered(case)
    assert case.delivery_status == "confirmed"
    assert case.escalations

    world.outcomes = [DeliveryCheckCallOutcome(summary="(stub)", delivered="yes", problem=None)]
    engine.check_delivered(case)
    assert case.delivery_status == "delivered"


# ---------------------------------------------------------------------------
# The care advocate
# ---------------------------------------------------------------------------


def test_resolving_an_escalation_retries_the_stuck_step_once(case):
    case.escalate("Something needs a person", resume="call_patient")
    case.resolve_escalation(0, "Called her; she's fine")

    assert [t.kind for t in case.tasks] == ["call_patient"]
    assert case.timeline[-1].actor == "advocate"
    with pytest.raises(ValueError):
        case.resolve_escalation(0, "again")


def test_hard_to_reach_scenario_escalates_then_resumes_after_the_advocate(case, monkeypatch):
    """Uses the real mock world (world.py) for who answers; only Claude's reading is stubbed."""
    monkeypatch.setattr(phone, "call", lambda persona, **kw: [Turn(speaker="them", text="hi")] if persona.answers else [])
    monkeypatch.setattr(
        llm,
        "extract",
        lambda schema, *a: PatientCallOutcome(
            summary="(stub)", agrees_to_plan="yes", understands_cost="yes", delivery_preference="mornings", concerns=None
        ),
    )
    case.scenario = "hard_to_reach"
    case.order_status, case.suppliers[0].status = "signed", "can_serve"
    case.schedule("call_patient")
    engine.run_until(case, case.now + timedelta(days=1))
    assert case.patient_status == "no_answer"
    assert case.escalations[-1].resume == "call_patient"

    case.resolve_escalation(0, "Reached her through her daughter")
    assert [t.kind for t in case.tasks] == ["call_patient"]
    case.tasks = []
    engine.call_patient(case)  # the retry: by now she picks up
    assert case.patient_status == "agreed"


# ---------------------------------------------------------------------------
# What she'll owe: worked out in code, never by Claude
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "approved, deductible_left, share",
    [
        ("400.00", "57.00", "125.60"),  # the rest of the deductible, then 20% of what's left
        ("400.00", "0.00", "80.00"),  # deductible already met: just the 20%
        ("400.00", "257.00", "285.60"),  # none of the deductible paid yet
        ("200.00", "257.00", "200.00"),  # deductible bigger than the item: she pays it all
    ],
)
def test_cost_estimate(approved, deductible_left, share):
    estimate = engine.estimate_cost(Decimal(approved), Decimal(deductible_left))
    assert estimate.patient_share == Decimal(share)


def test_patient_call_works_out_her_cost_before_calling(case, world):
    world.outcomes = [
        PatientCallOutcome(
            summary="(stub)", agrees_to_plan="yes", understands_cost="yes", delivery_preference=None, concerns=None
        )
    ]
    case.order_status, case.suppliers[0].status = "signed", "can_serve"
    engine.call_patient(case)
    assert case.cost_estimate is not None
    assert case.cost_estimate.patient_share == Decimal("125.60")


# ---------------------------------------------------------------------------
# Checks on Claude: what it read must have been said; what Mira said must be ours
# ---------------------------------------------------------------------------


def test_a_code_nobody_said_is_not_trusted(case, world):
    world.said = "Yes, Dr. Chen signed it."  # Claude "reads" K0001, but the office never said a code
    world.outcomes = [order_call("signed", "K0001")]
    engine.request_order(case)
    assert case.order_status != "signed"
    assert [t.kind for t in case.tasks] == ["request_order"]  # call back to get the code read to us
    assert any("couldn't find that on the call" in e.text for e in case.timeline)


def test_a_misheard_fax_number_is_not_used(case, world):
    ready_for_handoff(case)
    engine.start_handoff(case)
    case.tasks = []
    world.said = "Yes, we'll deliver. Our fax is (312) 555-0149."
    world.outcomes = [
        BookingCallOutcome(summary="(stub)", will_deliver="yes", fax_number="(312) 555-0148", will_call_patient="yes", delivery_date=None)
    ]
    engine.book_delivery(case)
    assert case.supplier(case.chosen_supplier).fax is None
    assert case.escalations[-1].resume == "book_delivery"


def test_a_dollar_figure_mira_made_up_goes_to_an_advocate(case, world):
    case.order_status, case.suppliers[0].status = "signed", "can_serve"
    world.we_said = "It'll be roughly $150 to $200."
    world.outcomes = [
        PatientCallOutcome(
            summary="(stub)", agrees_to_plan="yes", understands_cost="yes", delivery_preference=None, concerns=None
        )
    ]
    engine.call_patient(case)
    assert "$150, $200" in case.escalations[-1].reason


# ---------------------------------------------------------------------------
# Callbacks and cancellations
# ---------------------------------------------------------------------------


def test_no_answers_and_unclear_suppliers_get_one_callback_before_escalating(case, world):
    for s in case.suppliers:
        s.status = "cannot_serve"
    no_answer, unclear = case.suppliers[2], case.suppliers[5]
    no_answer.status, unclear.status = "no_answer", "unclear"
    case.record_call(no_answer.id, [], "no answer")
    case.record_call(unclear.id, [Turn(speaker="them", text="hmm")], "unclear")

    engine.call_next_supplier(case)  # the list is used up: call those two back tomorrow
    assert (no_answer.status, unclear.status) == ("call_back", "call_back")
    assert [t.kind for t in case.tasks] == ["call_next_supplier"] and not case.escalations

    world.answers = False
    case.tasks = []
    engine.call_next_supplier(case)  # first callback: no answer again
    engine.call_next_supplier(case)  # second callback: no answer again
    case.tasks = []
    engine.call_next_supplier(case)  # nobody left to try: now it's a person's job
    assert "called back" in case.escalations[-1].reason


def test_a_dropped_supplier_that_was_booked_is_told_the_order_is_off(case, world):
    ready_for_handoff(case)
    first = case.suppliers[0]
    first.fax = "(312) 555-0149"  # booked: they have her details
    case.chosen_supplier, case.delivery_status = first.id, "order_sent"
    first.missed_calls = 1
    world.answers = False
    engine.confirm_with_supplier(case)  # second missed call: dropped
    assert first.status == "dropped"
    assert "cancel_with_supplier" in [t.kind for t in case.tasks]

    engine.cancel_with_supplier(case)  # they don't answer: it goes in writing
    assert first.status == "cancelled"
    assert "written cancellation" in case.timeline[-1].text
