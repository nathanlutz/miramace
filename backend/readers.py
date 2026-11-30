"""
Reading calls: what Claude fills in after each call.

Each call gets a schema (what we want to know) and instructions (how to judge
it). `llm.extract` fills the schema in from the transcript, and the API makes
sure the answer always fits it. These are the only places Claude *interprets*
anything; what to do about the answers is decided in engine.py, in plain code.

Every schema puts `summary` first on purpose: Claude writes out what was said,
then picks the labels, so the labels follow from the facts.
"""

from typing import Literal

from pydantic import BaseModel

class OrderCallOutcome(BaseModel):
    """What a call to the PCP's office told us about the written order."""

    summary: str
    order: Literal["signed", "waiting_for_signature", "nothing_on_file", "refused", "unclear"]
    order_code: str | None  # the billing code they read off the order, e.g. "K0001"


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

Then, `order_code`: if the office read us a billing code (HCPCS code, like "K0001")
from the order on this call, write it exactly as they said it, even if they then
promised to fix it. Otherwise null.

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
- agrees_to_plan: is she OK going ahead with this supplier and plan? "no" only if she
  says she doesn't want it. If she wants to check something before deciding, that's
  "unclear". A yes with a condition that's already part of the plan (like hearing
  the exact amount from the supplier first) is "yes".
- understands_cost: by the end of the call, does she understand how her share works
  (the deductible if not met, plus 20%, with the exact amount coming from the
  supplier)? Being a bit uneasy until she hears the exact figure is normal and
  still "yes". "no" only if she's still confused about how it works, or says she
  won't go ahead without a number from us.
- delivery_preference: when she'd like delivery, in her words, or null.
- concerns: anything she's still worried about, in a few words, or null. Put
  leftover unease (like wanting the exact dollar amount) here."""


class BookingCallOutcome(BaseModel):
    """What a call told us about setting up delivery with the chosen supplier."""

    summary: str
    will_deliver: YesNo
    fax_number: str | None  # where the doctor's office should send the order
    will_call_patient: YesNo  # to set a date and tell her the exact amount she owes
    delivery_date: str | None  # when they expect to deliver, in their words


READ_BOOKING_CALL = """\
You are reading the transcript of a call we made to a medical equipment supplier
to set up delivery of a wheelchair for a patient who has chosen them.

First, `summary`: one short, plain sentence (under 30 words) for the case timeline.

Then, judging only by what the supplier said:
- will_deliver: did they agree to take this on and deliver it?
- fax_number: the fax number they gave for the doctor's order, exactly as said, or null.
- will_call_patient: did they agree to call the patient to set a date and tell her
  the exact amount she'll owe?
- delivery_date: when they expect to deliver, as a short date or day like
  "Friday, December 4" or "early next week", or null."""


class SendOrderCallOutcome(BaseModel):
    """What a call told us about the doctor's office faxing the order to the supplier."""

    summary: str
    will_send: YesNo


READ_SEND_ORDER_CALL = """\
You are reading the transcript of a call we made to a doctor's office, asking them
to fax a patient's signed equipment order to a supplier.

First, `summary`: one short, plain sentence (under 30 words) for the case timeline.

Then `will_send`: did the office say they've sent it or will send it today, to the
fax number we gave? If they say they faxed it, that's "yes" even without a
confirmation page: we check with the supplier that it arrived. "unclear" only if
they hedged about *sending* it, or it never got settled."""


class SupplierCheckCallOutcome(BaseModel):
    """What a follow-up call told us about the supplier's progress."""

    summary: str
    received_order: YesNo
    order_code: str | None  # the billing code they read off the order they received
    talked_to_patient: YesNo
    delivery_date: str | None


READ_SUPPLIER_CHECK_CALL = """\
You are reading the transcript of a follow-up call we made to a medical equipment
supplier who agreed to deliver a wheelchair to a patient.

First, `summary`: one short, plain sentence (under 30 words) for the case timeline.

Then, judging only by what the supplier said:
- received_order: do they have the doctor's signed order?
- order_code: the billing code (like "K0001") they read off that order, exactly as
  said, or null if they didn't read one.
- talked_to_patient: have they spoken with the patient about delivery and her cost?
- delivery_date: the delivery date they gave, as a short date like "Monday, December 7",
  or null."""


class PatientUpdateCallOutcome(BaseModel):
    """What a call told us after the supplier confirmed: is the patient set for delivery?"""

    summary: str
    knows_delivery_date: YesNo
    date_works_for_her: YesNo
    requested_date: str | None  # if not, the day she asked for instead
    supplier_explained_cost: YesNo
    concerns: str | None


READ_PATIENT_UPDATE_CALL = """\
You are reading the transcript of a call we made to a patient to update her on her
wheelchair delivery.

First, `summary`: one short, plain sentence (under 30 words) for the case timeline.

Then, judging only by what she said:
- knows_delivery_date: by the end of the call, does she know when it's coming?
- date_works_for_her: is she OK with that date?
- requested_date: if she asked for a different day, that day as a short date like
  "Wednesday, December 9 (morning)", or null.
- supplier_explained_cost: has the supplier talked her through what she'll owe?
- concerns: anything she's still worried about, in a few words, or null."""


class DeliveryCheckCallOutcome(BaseModel):
    """What a call told us about whether the wheelchair actually arrived."""

    summary: str
    delivered: YesNo
    problem: str | None  # anything wrong: the wrong chair, damage, a missed delivery...


READ_DELIVERY_CHECK_CALL = """\
You are reading the transcript of a call we made to a patient to check that her
wheelchair was delivered.

First, `summary`: one short, plain sentence (under 30 words) for the case timeline.

Then, judging only by what she said:
- delivered: does she have the wheelchair?
- problem: anything wrong with it or the delivery, in a few words, or null if all is well."""


class CancellationCallOutcome(BaseModel):
    """What a call told us about cancelling an order with a supplier we dropped."""

    summary: str
    cancelled: YesNo  # did they confirm they won't deliver or bill for it?


READ_CANCELLATION_CALL = """\
You are reading the transcript of a call we made to a medical equipment supplier,
telling them a patient's order is cancelled because another supplier is providing it.

First, `summary`: one short, plain sentence (under 30 words) for the case timeline.

Then:
- cancelled: did they clearly confirm they've cancelled it, and won't deliver or bill
  for it? "yes" only if they said so; "unclear" if they were vague or deferred it."""


class RescheduleCallOutcome(BaseModel):
    """What a call told us about moving the delivery date."""

    summary: str
    agreed: YesNo
    new_date: str | None


READ_RESCHEDULE_CALL = """\
You are reading the transcript of a call we made to a medical equipment supplier,
asking them to move a patient's delivery to a day that suits her.

First, `summary`: one short, plain sentence (under 30 words) for the case timeline.

Then:
- agreed: did they agree to a new delivery date?
- new_date: the new date they agreed to, as a short date like "Wednesday, December 9
  (morning)", or null."""
