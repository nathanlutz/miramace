"""Tests for the mock world's memory: it reacts to what was said on calls, not to our engine."""

from datetime import datetime

from case import Call, Turn, eleanor_case
import world

AT = datetime(2026, 12, 1)


def pcp_call(*turns: tuple[str, str]) -> Call:
    return Call(at=AT, party="pcp", transcript=[Turn(speaker=s, text=t) for s, t in turns])


def test_the_order_is_signed_with_the_wrong_code_after_our_first_call():
    assert world.office_record([]).order_code is None
    assert world.office_record([pcp_call(("them", "Nothing on file."))]).order_code == "K0003"


def test_the_office_corrects_the_code_only_if_we_point_it_out():
    first = pcp_call(("them", "Nothing on file, I'll take it."))
    missed = pcp_call(("us", "Following up on the K0001 order."), ("them", "Signed: lightweight wheelchair, K0003."), ("us", "Thanks!"))
    caught = pcp_call(("them", "Signed: lightweight wheelchair, K0003."), ("us", "That should be K0001."))
    assert world.office_record([first, missed]).order_code == "K0003"
    assert world.office_record([first, caught]).order_code == "K0001"


def test_a_supplier_gets_whatever_order_the_office_actually_faxed():
    supplier = eleanor_case().suppliers[4]
    fax = world.fax_number(supplier)
    first = pcp_call(("them", "Nothing on file."))
    send = pcp_call(("us", f"Please fax it to {supplier.name} at {fax}."), ("them", "Sent."))
    assert world.order_received(supplier, [first]) is None
    assert world.order_received(supplier, [first, send]) == "K0003"  # nobody caught the wrong code
    assert "nothing has come in" in world.supplier(supplier, 3, [first]).instructions
    assert "K0003" in world.supplier(supplier, 3, [first, send]).instructions
